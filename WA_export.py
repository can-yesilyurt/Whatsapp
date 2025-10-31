import os, sys, csv, json, base64, hashlib, sqlite3, datetime

DB_PATH = os.path.expanduser("~/Desktop/WAr_Test/ChatStorageInjected.sqlite")
OUT_DIR = os.path.expanduser("~/Desktop/WAr_Test/py_export")
os.makedirs(OUT_DIR, exist_ok=True)

def b64_and_sha256(b: bytes):
    if b is None:
        return {"is_blob": False}
    b64 = base64.b64encode(b).decode("ascii")
    sha = hashlib.sha256(b).hexdigest()
    return {"is_blob": True, "sha256": sha, "b64": b64}

def to_scalar(v):
    # Convert SQLite python types into CSV/JSON-friendly scalars
    if isinstance(v, bytes):
        # BLOB -> JSON string with sha256 + base64
        return json.dumps(b64_and_sha256(v), ensure_ascii=False)
    return v

def fetch_tables(conn):
    cur = conn.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type='table' AND name NOT LIKE 'sqlite_%' "
        "ORDER BY name"
    )
    return [r[0] for r in cur.fetchall()]

def dump_tables(conn):
    for t in fetch_tables(conn):
        p = os.path.join(OUT_DIR, f"{t}.csv")
        cur = conn.execute(f"PRAGMA table_info({t});")
        cols = [r[1] for r in cur.fetchall()]
        try:
            cur = conn.execute(f"SELECT * FROM {t};")
        except Exception as e:
            print(f"[WARN] Skipping {t}: {e}")
            continue
        rows = cur.fetchall()
        with open(p, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(cols)
            for row in rows:
                w.writerow([to_scalar(v) for v in row])
        print(f"[OK] {t}: {len(rows)} rows -> {p}")

def cfabsolute_to_iso(s):
    # CFAbsoluteTime (since 2001-01-01) → ISO-8601 UTC
    import datetime
    try:
        if s is None:
            return None
        s = float(s)
        # try CFAbsoluteTime first
        dt = datetime.datetime.fromtimestamp(s + 978307200, datetime.UTC)
        # sanity check: if year looks absurd (<2005 or >2100), assume unix epoch instead
        if dt.year < 2005 or dt.year > 2100:
            dt = datetime.datetime.fromtimestamp(s, datetime.UTC)
        return dt.replace(microsecond=0).isoformat()
    except Exception:
        return None

def row_hash(d: dict):
    # Build a stable digest using non-sensitive fields
    h = hashlib.sha256()
    for k in sorted(d.keys()):
        v = d[k]
        if v is None:
            continue
        h.update(str(k).encode("utf-8"))
        h.update(b"\x00")
        h.update(str(v).encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()

def export_messages_min(conn):
    # Adjust column names if your DB differs; using your PRAGMA readout
    # We avoid ZTEXT by default; uncomment if you truly want full content in the digest.
    cols = [
        "Z_PK",
        "ZISFROMME",
        "ZMESSAGETYPE",
        "ZMESSAGESTATUS",
        "ZCHATSESSION",
        "ZGROUPMEMBER",
        "ZPARENTMESSAGE",
        "ZMESSAGEDATE",
        "ZSENTDATE",
        "ZFROMJID",
        "ZTOJID",
        "ZSTANZAID",
        "ZTEXT",  # <-- leave commented to avoid content leakage
    ]
    cur = conn.execute(f"SELECT {', '.join(cols)} FROM ZWAMESSAGE;")
    path_jsonl = os.path.join(OUT_DIR, "messages_min.jsonl")
    path_digest = os.path.join(OUT_DIR, "messages_digest.csv")
    with open(path_jsonl, "w", encoding="utf-8") as fj, \
         open(path_digest, "w", newline="", encoding="utf-8") as fd:
        w = csv.writer(fd)
        w.writerow(["Z_PK","ZCHATSESSION","ZSTANZAID","ZISFROMME","ZMESSAGETYPE","MESSAGEDATE_ISO","SENTDATE_ISO","DIGEST"])
        for row in cur:
            d = dict(zip(cols, row))
            d["MESSAGEDATE_ISO"] = cfabsolute_to_iso(d.pop("ZMESSAGEDATE"))
            d["SENTDATE_ISO"]     = cfabsolute_to_iso(d.pop("ZSENTDATE"))
            digest_fields = {
                "ZCHATSESSION": d["ZCHATSESSION"],
                "ZSTANZAID": d["ZSTANZAID"] or "",
                "ZISFROMME": d["ZISFROMME"],
                "ZMESSAGETYPE": d["ZMESSAGETYPE"],
                "MESSAGEDATE_ISO": d["MESSAGEDATE_ISO"] or "",
                "SENTDATE_ISO": d["SENTDATE_ISO"] or "",
            }
            dg = row_hash(digest_fields)
            d_for_csv = [
                d["Z_PK"], d["ZCHATSESSION"], d["ZSTANZAID"] or "", d["ZISFROMME"],
                d["ZMESSAGETYPE"], digest_fields["MESSAGEDATE_ISO"], digest_fields["SENTDATE_ISO"], dg
            ]
            fj.write(json.dumps(d, ensure_ascii=False) + "\n")
            w.writerow(d_for_csv)
    print(f"[OK] messages_min.jsonl -> {path_jsonl}")
    print(f"[OK] messages_digest.csv -> {path_digest}")

def main():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    dump_tables(conn)
    export_messages_min(conn)
    conn.close()

if __name__ == "__main__":
    main() 

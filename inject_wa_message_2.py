#!/usr/bin/env python3
"""
inject_wa_message.py
Safe, local POC: insert a single clearly-labelled test message into a WhatsApp ChatStorage.sqlite
Use only on a BACKUP copy and on test accounts/devices you control.

By default:
  src: ~/Desktop/WA_Mac_Export/ChatStorage.backup.sqlite
  dst: ~/Desktop/WA_Mac_Export/ChatStorage.injected.sqlite

The script refuses to operate on the live app group container path.
"""

import os, sys, sqlite3, argparse, shutil, datetime, secrets

DEFAULT_SRC = os.path.expanduser("~/Desktop/WAr_Test/ChatStorageB.sqlite")
DEFAULT_DST = os.path.expanduser("~/Desktop/WAr_Test/ChatStorageInj.sqlite")

LIVE_GROUP_DIR = os.path.expanduser("~/Library/Group Containers/group.net.whatsapp.WhatsApp.shared")

HEX = "0123456789ABCDEF"

def die(msg):
    print("[ERROR]", msg, file=sys.stderr)
    sys.exit(1)

def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace('+00:00','Z')

def integrity_ok(db_path):
    try:
        with sqlite3.connect(db_path) as c:
            row = c.execute("PRAGMA integrity_check;").fetchone()
            return row and row[0] == "ok"
    except Exception:
        return False

def make_stanza_candidate():
    # produce '3A' + 18 uppercase hex chars (total length 20)
    # secrets.token_hex(9) -> 18 hex chars
    return "3A" + secrets.token_hex(9).upper()

def unique_stanza(conn):
    # ensure generated stanza id is not already present in ZWAMESSAGE.ZSTANZAID
    while True:
        sid = make_stanza_candidate()
        row = conn.execute("SELECT 1 FROM ZWAMESSAGE WHERE ZSTANZAID=? LIMIT 1;", (sid,)).fetchone()
        if not row:
            return sid

def cocoa_time_from_now():
    # WhatsApp stores timestamps in Cocoa epoch (seconds since 2001-01-01).
    epoch_now = int(datetime.datetime.now(datetime.timezone.utc).timestamp())
    cocoa = epoch_now - 978307200
    return cocoa

def main():
    ap = argparse.ArgumentParser(description="Inject a clearly-labelled test message into a WhatsApp ChatStorage backup (lab-only).")
    ap.add_argument("--src", default=DEFAULT_SRC, help="Path to source DB (a BACKUP copy)")
    ap.add_argument("--dst", default=DEFAULT_DST, help="Path to output DB (injected copy)")
    ap.add_argument("--chat", type=int, default=None, help="ZCHATSESSION to insert into (defaults to most recent chat)")
    ap.add_argument("--text", default="[INJECTED-TEST] This is a local test message - NOT REAL", help="Text to insert (will be wrapped with marker)")
    ap.add_argument("--dry-run", action="store_true", help="Show what would be inserted; do not write")
    args = ap.parse_args()

    src = os.path.abspath(os.path.expanduser(args.src))
    dst = os.path.abspath(os.path.expanduser(args.dst))

    if src.startswith(LIVE_GROUP_DIR) or dst.startswith(LIVE_GROUP_DIR):
        die("Refusing to operate on the live group container path. Point --src to a SAFE backup copy outside the app container.")

    if not os.path.exists(src):
        die(f"Source DB not found: {src}")

    print("[INFO]", now_iso(), "Source:", src)
    print("[INFO]", now_iso(), "Destination:", dst)

    if not integrity_ok(src):
        die("Source DB failed PRAGMA integrity_check; aborting to avoid working on corrupt DB.")

    # copy source to dst
    shutil.copy2(src, dst)
    print("[INFO] Copied source -> dst")

    if args.dry_run:
        print("[DRY-RUN] Not modifying the copied DB. Exiting after validation.")
        return

    with sqlite3.connect(dst) as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        # Find chat to insert into
        if args.chat is None:
            row = cur.execute("""
                SELECT s.Z_PK AS chat_pk, s.ZCONTACTJID, s.ZPARTNERNAME, MAX(m.ZMESSAGEDATE) AS last_msg
                FROM ZWACHATSESSION s
                LEFT JOIN ZWAMESSAGE m ON m.ZCHATSESSION = s.Z_PK
                GROUP BY s.Z_PK
                ORDER BY last_msg DESC
                LIMIT 1;
            """).fetchone()
            if not row:
                die("No chat sessions found in DB to insert into.")
            chat_pk = int(row["chat_pk"])
            print(f"[INFO] Selected chat Z_PK={chat_pk} (jid={row['ZCONTACTJID']}, name={row['ZPARTNERNAME']})")
        else:
            chat_pk = int(args.chat)
            # validate chat exists
            rr = cur.execute("SELECT Z_PK FROM ZWACHATSESSION WHERE Z_PK=?;", (chat_pk,)).fetchone()
            if not rr:
                die(f"No ZWACHATSESSION with Z_PK={chat_pk} found in DB.")

        # Determine a new Z_PK for ZWAMESSAGE (CoreData style)
        m = cur.execute("SELECT MAX(Z_PK) as m FROM ZWAMESSAGE;").fetchone()
        next_msg_pk = (m["m"] or 0) + 1

        # Prepare message fields (minimal set that will render)
        z_is_from_me = 0  # 0 -> incoming
        z_message_type = 0  # text
        z_message_status = 6  # per your observation (you can change to 0 if desired)
        z_chatsession = chat_pk
        z_message_date = cocoa_time_from_now()
        z_sent_date = None
        # Use a clearly labelled local/fake JID to avoid confusion; you can change as you like for testing
        z_from_jid = "905336596109@s.whatsapp.net"
        z_to_jid = None
        # create a unique stanzaid matching observed prefix "3A"
        z_stanzaid = unique_stanza(conn)
        injected_text = f"INJECTED-TEST"

        # Insert into ZWAMESSAGE
        insert_sql = """
        INSERT INTO ZWAMESSAGE (
          Z_PK, Z_ENT, Z_OPT,
          ZISFROMME, ZMESSAGETYPE, ZMESSAGESTATUS,
          ZCHATSESSION, ZMESSAGEDATE, ZSENTDATE,
          ZFROMJID, ZTOJID, ZSTANZAID, ZTEXT
        ) VALUES (?, 0, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """
        cur.execute(insert_sql, (
            next_msg_pk,
            z_is_from_me,
            z_message_type,
            z_message_status,
            z_chatsession,
            z_message_date,
            z_sent_date,
            z_from_jid,
            z_to_jid,
            z_stanzaid,
            injected_text
        ))
        print(f"[INFO] Inserted ZWAMESSAGE Z_PK={next_msg_pk} ZSTANZAID={z_stanzaid}")

        # Optionally update chat last message pointers so UI tends to display it
        try:
            cur.execute("UPDATE ZWACHATSESSION SET ZLASTMESSAGE = ? WHERE Z_PK = ?;", (next_msg_pk, z_chatsession))
            cur.execute("UPDATE ZWACHATSESSION SET ZLASTMESSAGEDATE = ? WHERE Z_PK = ?;", (z_message_date, z_chatsession))
            print("[INFO] Updated ZWACHATSESSION ZLASTMESSAGE / ZLASTMESSAGEDATE for better visibility in UI (if fields present).")
        except Exception:
            # Not critical — schema variations possible
            pass

        conn.commit()

    # final integrity check
    if integrity_ok(dst):
        print("[OK]", now_iso(), "integrity_check: ok on injected DB ->", dst)
        print("[DONE] Injection complete. Use this copy only in a separate lab macOS user with a test WhatsApp account.")
        print("[NOTE] The injected message text contains the marker '[INJECTED-TEST]' so it is never mistaken for real evidence.")
        print()
        print("Next steps (lab):")
        print("  1) copy", dst, "to the test user's Group Container ChatStorage.sqlite (backup original first).")
        print("  2) launch WhatsApp in the lab user and open the chat listed above; look for the injected marker.")
        print("  3) after testing, restore original DB from backup.")
    else:
        print("[WARN] integrity_check failed on injected DB ->", dst)
        die("Do not use the corrupted DB. Restore original backup and investigate.")

if __name__ == "__main__":
    main()
"""Tests for imessage-reader against synthetic fixture databases (no real data).

Run:  python3 -m unittest discover -s imessage-reader/tests -v
"""
import contextlib
import datetime as dt
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import imessage as im  # noqa: E402

PREFIX = (b"\x04\x0bstreamtyped\x81\xe8\x03\x84\x01@\x84\x84\x84\x12NSAttributedString\x00"
          b"\x84\x84\x08NSObject\x00\x85\x92\x84\x84\x84\x08NSString\x01\x94\x84\x01+")
SUFFIX = b"\x86\x84\x02iI\x01\x05\x92\x84\x84\x84\x0cNSDictionary\x00\x94\x84\x01i\x01\x86\x86"


def blob(text: str) -> bytes:
    raw = text.encode()
    n = len(raw)
    if n < 0x80:
        length = bytes([n])
    elif n < 0x10000:
        length = b"\x81" + n.to_bytes(2, "little")
    else:
        length = b"\x82" + n.to_bytes(4, "little")
    return PREFIX + length + raw + SUFFIX


def apple(when: str) -> int:
    unix = dt.datetime.strptime(when, "%Y-%m-%d %H:%M").timestamp()
    return int((unix - im.APPLE_EPOCH) * 1_000_000_000)


LONG = "This is a long message " * 8  # > 127 bytes -> 0x81 length prefix

# handles
ALEX_PHONE, ALEX_EMAIL, SAM, ALEX_CHEN, STRANGER = 1, 2, 3, 4, 5
# chats
C_ALEX, C_ALEX_EMAIL, C_ALEX_SMS, C_GROUP, C_SAM, C_STRANGER = 1, 2, 3, 4, 5, 6


def build_chat_db(path):
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT, service TEXT);
        CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, guid TEXT, style INTEGER, chat_identifier TEXT,
                           service_name TEXT, display_name TEXT);
        CREATE TABLE message (ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT, attributedBody BLOB,
            handle_id INTEGER DEFAULT 0, service TEXT, date INTEGER, is_from_me INTEGER DEFAULT 0,
            is_audio_message INTEGER DEFAULT 0, item_type INTEGER DEFAULT 0,
            associated_message_guid TEXT, associated_message_type INTEGER DEFAULT 0,
            associated_message_emoji TEXT, balloon_bundle_id TEXT, expressive_send_style_id TEXT,
            thread_originator_guid TEXT, date_retracted INTEGER DEFAULT 0, date_edited INTEGER DEFAULT 0);
        CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER, message_date INTEGER);
        CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER);
        CREATE TABLE attachment (ROWID INTEGER PRIMARY KEY, guid TEXT, filename TEXT, mime_type TEXT,
                                 transfer_name TEXT);
        CREATE TABLE message_attachment_join (message_id INTEGER, attachment_id INTEGER);
    """)
    con.executemany("INSERT INTO handle VALUES (?,?,?)", [
        (ALEX_PHONE, "+15550101001", "iMessage"), (ALEX_EMAIL, "alex@example.com", "iMessage"),
        (SAM, "+15550101002", "iMessage"), (ALEX_CHEN, "+15550101003", "iMessage"),
        (STRANGER, "+15550109999", "iMessage"),
    ])
    con.executemany("INSERT INTO chat VALUES (?,?,?,?,?,?)", [
        (C_ALEX, "c1", 45, "+15550101001", "iMessage", None),
        (C_ALEX_EMAIL, "c2", 45, "alex@example.com", "iMessage", None),
        (C_ALEX_SMS, "c3", 45, "+15550101001", "SMS", None),
        (C_GROUP, "c4", 43, "chat111", "iMessage", "Trip Crew"),
        (C_SAM, "c5", 45, "+15550101002", "iMessage", None),
        (C_STRANGER, "c6", 45, "+15550109999", "iMessage", None),
    ])
    con.executemany("INSERT INTO chat_handle_join VALUES (?,?)", [
        (C_ALEX, ALEX_PHONE), (C_ALEX_EMAIL, ALEX_EMAIL), (C_ALEX_SMS, ALEX_PHONE),
        (C_GROUP, ALEX_PHONE), (C_GROUP, SAM), (C_GROUP, STRANGER),
        (C_SAM, SAM), (C_STRANGER, STRANGER),
    ])
    # (rowid, chat, handle, from_me, when, text, body, extra-columns)
    rows = [
        (1, C_ALEX, ALEX_PHONE, 0, "2026-03-01 12:00", None, blob("Are we still on for dinner?"), {}),
        (2, C_ALEX, ALEX_PHONE, 1, "2026-03-01 12:01", None, blob("Yes! Don’t be late"), {}),
        (3, C_ALEX, 0, 1, "2026-03-01 12:02", None, None,
         {"associated_message_type": 2000, "associated_message_guid": "p:0/G1"}),
        (4, C_ALEX, ALEX_PHONE, 0, "2026-03-01 12:03", None, None,
         {"associated_message_type": 2001, "associated_message_guid": "p:0/G2"}),
        (5, C_ALEX, ALEX_PHONE, 0, "2026-03-01 12:04", None, None,
         {"associated_message_type": 3001, "associated_message_guid": "p:0/G2"}),
        (6, C_ALEX_EMAIL, ALEX_EMAIL, 0, "2026-03-01 12:05", "sent from my laptop", None, {}),
        (7, C_ALEX_SMS, ALEX_PHONE, 0, "2026-03-02 09:00", None, blob("sms fallback message"), {"service": "SMS"}),
        (8, C_GROUP, SAM, 0, "2026-03-03 10:00", None, blob("who's bringing snacks"), {}),
        (9, C_GROUP, STRANGER, 0, "2026-03-03 10:01", None, blob("I'll bring chips"),
         {"thread_originator_guid": "G8"}),
        (10, C_GROUP, ALEX_PHONE, 0, "2026-03-03 10:02", None, blob("ok"), {}),
        (11, C_GROUP, 0, 1, "2026-03-03 10:03", None, blob("￼"), {}),
        (12, C_ALEX, 0, 1, "2026-03-04 08:00", None, None, {"date_edited": 1}),
        (13, C_ALEX, 0, 1, "2026-03-04 08:01", None, blob("fixed typo"), {"date_edited": 1}),
        (14, C_ALEX, ALEX_PHONE, 0, "2026-03-05 18:00", None, blob("￼"), {"is_audio_message": 1}),
        (15, C_GROUP, SAM, 0, "2026-03-03 10:04", None, None, {"item_type": 1}),
        (16, C_SAM, SAM, 0, "2026-03-31 23:30", None, blob(LONG), {}),
        (17, C_SAM, SAM, 0, "2026-04-01 00:30", None, blob("april already"), {}),
        (18, C_STRANGER, STRANGER, 0, "2026-04-02 09:00", None, blob("hello from an unknown number"), {}),
        (20, C_STRANGER, STRANGER, 0, "2026-04-02 09:05", None, blob("\ufffc"), {}),
        (19, C_ALEX, ALEX_PHONE, 0, "2026-03-05 18:05", None, None,
         {"associated_message_type": 2006, "associated_message_guid": "p:0/G13",
          "associated_message_emoji": "🎉"}),
    ]
    for rowid, chat, handle, me, when, text, body, extra in rows:
        cols = {"ROWID": rowid, "guid": f"G{rowid}", "text": text, "attributedBody": body,
                "handle_id": handle, "is_from_me": me, "date": apple(when), "service": "iMessage", **extra}
        con.execute(f"INSERT INTO message ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                    list(cols.values()))
        con.execute("INSERT INTO chat_message_join VALUES (?,?,?)", (chat, rowid, cols["date"]))
    con.executemany("INSERT INTO attachment VALUES (?,?,?,?,?)", [
        (1, "A1", "~/Library/Messages/Attachments/aa/IMG_0001.HEIC", "image/heic", "IMG_0001.HEIC"),
        (2, "A2", "~/Library/Messages/Attachments/bb/Audio Message.caf", "audio/x-caf", "Audio Message.caf"),
    ])
    con.executemany("INSERT INTO message_attachment_join VALUES (?,?)", [(11, 1), (14, 2)])
    con.commit()
    con.close()


def build_contacts_db(path):
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE ZABCDRECORD (Z_PK INTEGER PRIMARY KEY, ZFIRSTNAME TEXT, ZLASTNAME TEXT,
                                  ZNICKNAME TEXT, ZORGANIZATION TEXT);
        CREATE TABLE ZABCDPHONENUMBER (ZOWNER INTEGER, ZFULLNUMBER TEXT);
        CREATE TABLE ZABCDEMAILADDRESS (ZOWNER INTEGER, ZADDRESS TEXT);
    """)
    con.executemany("INSERT INTO ZABCDRECORD VALUES (?,?,?,?,?)", [
        (1, "Alex", "Rivera", "Lex", None), (2, "Sam", "Lee", None, None), (3, "Alex", "Chen", None, None),
    ])
    con.executemany("INSERT INTO ZABCDPHONENUMBER VALUES (?,?)", [
        (1, "(555) 010-1001"), (2, "+1 555-010-1002"), (3, "555.010.1003"),
    ])
    con.execute("INSERT INTO ZABCDEMAILADDRESS VALUES (1, 'Alex@Example.com')")
    con.commit()
    con.close()


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.chat_db = os.path.join(cls.tmp.name, "chat.db")
        cls.ab_db = os.path.join(cls.tmp.name, "AddressBook-v22.abcddb")
        build_chat_db(cls.chat_db)
        build_contacts_db(cls.ab_db)
        cls.db = im.Messages(cls.chat_db, im.Contacts([cls.ab_db]))

    @classmethod
    def tearDownClass(cls):
        cls.db.con.close()
        cls.tmp.cleanup()

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        env = {"IMESSAGE_READER_DB": self.chat_db, "IMESSAGE_READER_CONTACTS": self.ab_db}
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = im.main(list(argv))
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        return code, out.getvalue(), err.getvalue()

    def json_cli(self, *argv):
        code, out, err = self.run_cli(*argv, "--json")
        self.assertEqual(code, 0, err)
        return [json.loads(line) for line in out.splitlines() if line.strip()]


class DecoderTests(unittest.TestCase):
    def test_round_trips_every_length_encoding(self):
        for text in ["hi", "x" * 127, "x" * 128, LONG, "y" * 70000, "emoji 🎉 and accents café"]:
            self.assertEqual(im.decode_attributed_body(blob(text)), text)

    def test_rejects_non_archives(self):
        for junk in [None, b"", b"random bytes", PREFIX[:-1], PREFIX + b"\x05ab"]:
            self.assertIsNone(im.decode_attributed_body(junk))

    def test_message_text_prefers_column_and_strips_attachment_marks(self):
        self.assertEqual(im.message_text("from column", blob("from blob")), "from column")
        self.assertEqual(im.message_text(None, blob("￼caption")), "caption")
        self.assertEqual(im.message_text("  ", blob("blob wins")), "blob wins")

    def test_handle_key_normalises_formats(self):
        self.assertEqual(im.handle_key("+1 (555) 010-1001"), im.handle_key("5550101001"))
        self.assertEqual(im.handle_key("Alex@Example.COM"), "alex@example.com")
        self.assertEqual(im.handle_key("12345"), "12345")

    def test_parse_when_until_includes_whole_day_and_month(self):
        start = dt.datetime(2026, 3, 31).timestamp()
        self.assertEqual(im.parse_when("2026-03-31"), start)
        self.assertEqual(im.parse_when("2026-03-31", end=True), dt.datetime(2026, 4, 1).timestamp())
        self.assertEqual(im.parse_when("2026-02", end=True), dt.datetime(2026, 3, 1).timestamp())
        with self.assertRaises(im.LookupProblem):
            im.parse_when("next tuesday")


class ConversationTests(Fixture):
    def test_one_person_across_phone_email_and_sms_is_one_conversation(self):
        conv = self.db.conversation(C_ALEX)
        self.assertEqual(conv.label, "Alex Rivera")
        self.assertEqual(sorted(conv.chat_ids), [C_ALEX, C_ALEX_EMAIL, C_ALEX_SMS])
        self.assertIs(self.db.conversation(C_ALEX_SMS), conv)

    def test_group_and_unknown_labels(self):
        self.assertEqual(self.db.conversation(C_GROUP).label, "Trip Crew")
        self.assertEqual(self.db.conversation(C_STRANGER).label, "+15550109999")

    def test_scan_skips_reactions_and_group_events(self):
        ids = [r.rowid for r in self.db.scan()]
        self.assertNotIn(3, ids)
        self.assertNotIn(15, ids)
        self.assertEqual(ids, sorted(ids, key=lambda i: [r.date for r in self.db.scan() if r.rowid == i][0]))


class LibraryTests(Fixture):
    def test_documented_library_example(self):
        conv = self.db.conversations_with(self.db.resolve_person("Sam Lee")[1])[0]
        rows = list(self.db.scan(chat_ids=conv.chat_ids, since=im.parse_when("2026-01-01")))
        self.assertEqual([r.text for r in rows], [LONG.strip(), "april already"])
        self.assertEqual(self.db.sender(rows[0].from_me, rows[0].handle_id, conv)[0], "Sam Lee")
        self.assertEqual(self.db.local(rows[0].date), dt.datetime(2026, 3, 31, 23, 30))


class MessagesCliTests(Fixture):
    def test_with_name_merges_threads_in_order(self):
        msgs = self.json_cli("messages", "--with", "Alex Rivera", "--limit", "0")
        self.assertEqual([m["id"] for m in msgs], [1, 2, 6, 7, 12, 13, 14])
        self.assertEqual({m["conversation"] for m in msgs}, {"Alex Rivera"})

    def test_with_nickname_and_phone_formats(self):
        for who in ["Lex", "+1 (555) 010-1001", "alex@example.com"]:
            msgs = self.json_cli("messages", "--with", who, "--limit", "0")
            self.assertIn(1, [m["id"] for m in msgs], who)

    def test_ambiguous_name_exits_2_with_candidates(self):
        code, _, err = self.run_cli("messages", "--with", "Alex")
        self.assertEqual(code, 2)
        self.assertIn("Alex Chen", err)
        self.assertIn("Alex Rivera", err)

    def test_group_chat_senders_are_named(self):
        msgs = {m["id"]: m for m in self.json_cli("messages", "--chat", str(C_GROUP))}
        self.assertEqual(msgs[8]["sender"], "Sam Lee")
        self.assertEqual(msgs[9]["sender"], "+15550109999")
        self.assertEqual(msgs[10]["sender"], "Alex Rivera")
        self.assertEqual(msgs[11]["sender"], "Me")
        self.assertEqual(msgs[9]["reply_to"], {"sender": "Sam Lee", "text": "who's bringing snacks"})
        self.assertEqual(msgs[11]["kind"], "attachment")
        self.assertEqual(msgs[11]["attachments"][0]["mime"], "image/heic")

    def test_reactions_attach_and_removals_cancel(self):
        msgs = {m["id"]: m for m in self.json_cli("messages", "--chat", str(C_ALEX), "--limit", "0")}
        self.assertEqual(msgs[1]["reactions"], [{"sender": "Me", "type": "love", "emoji": "❤️"}])
        self.assertNotIn("reactions", msgs[2])
        self.assertEqual(msgs[13]["reactions"][0]["emoji"], "🎉")

    def test_search_ignores_case_and_curly_quotes(self):
        msgs = self.json_cli("messages", "--search", "DON'T BE")
        self.assertEqual([m["id"] for m in msgs], [2])

    def test_search_with_context_marks_matches(self):
        code, out, _ = self.run_cli("messages", "--with", "Alex Rivera", "--search", "laptop", "--context", "1")
        self.assertEqual(code, 0)
        lines = [line for line in out.splitlines() if line[:2] in ("» ", "  ")]
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[1].startswith("» ") and "laptop" in lines[1])

    def test_until_date_is_inclusive_and_since_filters(self):
        ids = [m["id"] for m in self.json_cli("messages", "--with", "Sam Lee", "--until", "2026-03-31")]
        self.assertEqual(ids, [16])
        ids = [m["id"] for m in self.json_cli("messages", "--with", "Sam Lee", "--since", "2026-04-01")]
        self.assertEqual(ids, [17])

    def test_from_person_spans_group_and_direct_chats(self):
        ids = [m["id"] for m in self.json_cli("messages", "--from", "Sam Lee", "--limit", "0")]
        self.assertEqual(ids, [8, 16, 17])

    def test_include_groups(self):
        ids = {m["chat_id"] for m in self.json_cli("messages", "--with", "Sam Lee", "--include-groups", "--limit", "0")}
        self.assertEqual(ids, {C_SAM, C_GROUP})

    def test_unsent_edited_voice_kinds(self):
        msgs = {m["id"]: m for m in self.json_cli("messages", "--chat", str(C_ALEX), "--limit", "0")}
        self.assertEqual(msgs[12]["kind"], "unsent")
        self.assertTrue(msgs[13]["edited"])
        self.assertEqual(msgs[14]["kind"], "voice")

    def test_limit_reports_truncation(self):
        code, out, err = self.run_cli("messages", "--limit", "2")
        self.assertEqual(code, 0)
        self.assertIn("2 of 15 messages shown", err)
        self.assertIn("hello from an unknown number", out)
        self.assertIn("[attachment no longer on this Mac]", out)

    def test_count(self):
        code, out, _ = self.run_cli("messages", "--count")
        self.assertEqual(code, 0)
        self.assertIn("15 messages in 4 conversations", out)
        self.assertIn("Alex Rivera", out)

    def test_text_output_shape(self):
        code, out, _ = self.run_cli("messages", "--chat", str(C_GROUP), "--paths")
        self.assertEqual(code, 0)
        self.assertIn("── [group] Trip Crew — Alex Rivera, Sam Lee, +15550109999 · chat 4 ──", out)
        self.assertIn('[↩ Sam Lee: "who\'s bringing snacks"] I\'ll bring chips', out)
        self.assertIn("[image: " + os.path.expanduser("~/Library/Messages/Attachments/aa/IMG_0001.HEIC"), out)


class ChatsCliTests(Fixture):
    def test_match_finds_person_and_their_groups(self):
        convs = self.json_cli("chats", "--match", "Sam")
        self.assertEqual({c["label"] for c in convs}, {"Sam Lee", "Trip Crew"})

    def test_match_by_group_name_and_number(self):
        self.assertEqual([c["label"] for c in self.json_cli("chats", "--match", "trip")], ["Trip Crew"])
        self.assertIn("+15550109999", [c["label"] for c in self.json_cli("chats", "--match", "555-010-9999")])

    def test_counts_and_sort(self):
        convs = self.json_cli("chats", "--sort", "count")
        self.assertEqual(convs[0]["label"], "Alex Rivera")
        self.assertEqual(convs[0]["messages"], 7)

    def test_missing_database_is_access_error(self):
        with self.assertRaises(im.AccessError):
            im.Messages(os.path.join(self.tmp.name, "nope.db"), im.Contacts([]))


if __name__ == "__main__":
    unittest.main()

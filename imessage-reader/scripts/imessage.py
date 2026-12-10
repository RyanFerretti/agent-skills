#!/usr/bin/env python3
"""imessage-reader: read-only CLI and library for the macOS Messages database.

CLI:
    imessage.py chats    [--match TEXT] [--since WHEN] [--sort recent|count] [--limit N] [--json]
    imessage.py messages [--chat ID ...] [--with WHO ...] [--include-groups] [--from WHO]
                         [--search TEXT ...] [--regex RE] [--context N]
                         [--since WHEN] [--until WHEN] [--limit N] [--count] [--paths] [--json]

Library (custom analysis):
    import sys; sys.path.insert(0, "<skill-dir>/scripts"); import imessage as im
    db = im.Messages()                         # chat.db + Contacts, both read-only
    for row in db.scan(since=im.parse_when("30d")):  # Row(rowid, chat_id, date, from_me, handle_id, text)
        conv = db.conversation(row.chat_id)    # .label, .is_group, .handles, .id
        who, handle = db.sender(row.from_me, row.handle_id, conv)
    db.load([rowid, ...])                      # full message dicts (attachments, replies, reactions)
    im.decode_attributed_body(blob)            # plain text from message.attributedBody

Standard library only. Databases are opened with mode=ro; nothing is ever written to them.
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import re
import sqlite3
import sys
from collections import Counter, defaultdict, namedtuple
from dataclasses import dataclass, field
from urllib.parse import quote

APPLE_EPOCH = 978307200  # seconds between 1970-01-01 and 2001-01-01 (UTC)
CHAT_DB = os.path.expanduser("~/Library/Messages/chat.db")
AB_GLOBS = (
    "~/Library/Application Support/AddressBook/AddressBook-v22.abcddb",
    "~/Library/Application Support/AddressBook/Sources/*/AddressBook-v22.abcddb",
)
GROUP_STYLE = 43  # chat.style: 43 = group, 45 = one-to-one

# associated_message_type: 2000-2007 add a reaction, 3000-3007 remove it.
REACTIONS = {
    2000: ("love", "❤️"), 2001: ("like", "👍"), 2002: ("dislike", "👎"), 2003: ("laugh", "😂"),
    2004: ("emphasize", "‼️"), 2005: ("question", "❓"), 2006: ("emoji", None), 2007: ("sticker", "[sticker]"),
}
# iOS "smart punctuation" turns ' and " into curly quotes; normalise both sides before matching.
SMART_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})

Row = namedtuple("Row", "rowid chat_id date from_me handle_id text")


class AccessError(RuntimeError):
    pass


class LookupProblem(RuntimeError):
    """A name/handle/chat could not be resolved to exactly one thing."""


# --------------------------------------------------------------------------- decoding

def decode_attributed_body(blob: bytes | None) -> str | None:
    """Return the plain text stored in a message.attributedBody blob.

    The blob is an NSAttributedString archived in Apple's typedstream format. Its string
    payload follows the first "NSString" class name as: 4 bytes, b"+", a length, then UTF-8.
    The length is one byte (< 0x80), or 0x81 + uint16 LE, or 0x82 + uint32 LE.
    """
    if not blob:
        return None
    i = blob.find(b"NSString")
    if i < 0:
        return None
    j = blob.find(b"+", i + 8, i + 20)
    if j < 0 or j + 1 >= len(blob):
        return None
    p = j + 1
    n = blob[p]
    p += 1
    if n == 0x81:
        n = int.from_bytes(blob[p:p + 2], "little")
        p += 2
    elif n == 0x82:
        n = int.from_bytes(blob[p:p + 4], "little")
        p += 4
    elif n >= 0x80:
        return None
    raw = blob[p:p + n]
    if len(raw) != n:
        return None
    return raw.decode("utf-8", errors="replace")


def message_text(text: str | None, blob: bytes | None) -> str:
    """Text column if populated, else the decoded attributedBody; inline-attachment marks removed."""
    body = text if text and text.strip() else decode_attributed_body(blob) or ""
    return body.replace("￼", "").strip()


# --------------------------------------------------------------------------- helpers

def handle_key(handle: str | None) -> str:
    """Normalise a phone number or email so the same person matches across formats."""
    h = (handle or "").strip()
    if "@" in h:
        return h.lower()
    digits = re.sub(r"\D", "", h)
    if len(digits) >= 10:
        return digits[-10:]
    return digits or h.lower()


def looks_like_handle(q: str) -> bool:
    return "@" in q or (len(re.sub(r"\D", "", q)) >= 5 and not re.search(r"[^\d\s()+.\-]", q))


def parse_when(value: str | None, end: bool = False) -> float | None:
    """Parse a time bound into a Unix timestamp.

    Accepts: now, today, yesterday, 12h, 7d, 3w, YYYY-MM, YYYY-MM-DD, "YYYY-MM-DD HH:MM[:SS]".
    With end=True a bare day or month means the END of that day/month (inclusive --until).
    """
    if value is None:
        return None
    s = value.strip().lower()
    now = dt.datetime.now()
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    one_day = dt.timedelta(days=1)
    if s == "now":
        return now.timestamp()
    if s in ("today", "yesterday"):
        d = midnight if s == "today" else midnight - one_day
        return (d + one_day if end else d).timestamp()
    m = re.fullmatch(r"(\d+)\s*([hdw])", s)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        delta = {"h": dt.timedelta(hours=n), "d": dt.timedelta(days=n), "w": dt.timedelta(weeks=n)}[unit]
        return (now - delta).timestamp()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return dt.datetime.strptime(value.strip(), fmt).timestamp()
        except ValueError:
            pass
    try:
        d = dt.datetime.strptime(s, "%Y-%m-%d")
        return (d + one_day if end else d).timestamp()
    except ValueError:
        pass
    try:
        d = dt.datetime.strptime(s, "%Y-%m")
        if end:
            d = (d.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        return d.timestamp()
    except ValueError:
        pass
    raise LookupProblem(f"Unrecognised time {value!r}. Use today, yesterday, 7d, 12h, 2w, YYYY-MM, YYYY-MM-DD or 'YYYY-MM-DD HH:MM'.")


def _connect_ro(path: str) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{quote(os.path.abspath(path))}?mode=ro", uri=True)


def _chunks(seq, n=500):
    seq = list(seq)
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def _short(text: str, n: int = 60) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


# --------------------------------------------------------------------------- contacts

class Contacts:
    """Name lookup built from the local macOS Contacts databases (read-only)."""

    def __init__(self, paths: list[str] | None = None):
        self.name_by_key: dict[str, str] = {}
        self.keys_by_name: dict[str, set[str]] = defaultdict(set)
        self.aliases: dict[str, set[str]] = defaultdict(set)
        self.sources_read = 0
        if paths is None:
            paths = [p for g in AB_GLOBS for p in sorted(glob.glob(os.path.expanduser(g)))]
        for path in paths:
            try:
                self._load(path)
                self.sources_read += 1
            except sqlite3.Error:
                continue

    def _load(self, path: str) -> None:
        con = _connect_ro(path)
        try:
            people = {}
            for pk, first, last, nick, org in con.execute(
                "SELECT Z_PK, ZFIRSTNAME, ZLASTNAME, ZNICKNAME, ZORGANIZATION FROM ZABCDRECORD"
            ):
                full = " ".join(x.strip() for x in (first, last) if x and x.strip())
                name = full or (nick or "").strip() or (org or "").strip()
                if name:
                    people[pk] = (name, [a.strip() for a in (full, nick, org) if a and a.strip()])

            def add(owner, handle):
                if owner in people and handle:
                    name, aliases = people[owner]
                    key = handle_key(handle)
                    self.name_by_key.setdefault(key, name)
                    self.keys_by_name[name].add(key)
                    self.aliases[name].update(a.casefold() for a in aliases)

            for owner, number in con.execute("SELECT ZOWNER, ZFULLNUMBER FROM ZABCDPHONENUMBER"):
                add(owner, number)
            for owner, address in con.execute("SELECT ZOWNER, ZADDRESS FROM ZABCDEMAILADDRESS"):
                add(owner, address)
        finally:
            con.close()

    def name(self, handle: str | None) -> str | None:
        return self.name_by_key.get(handle_key(handle)) if handle else None

    def find(self, query: str) -> dict[str, set[str]]:
        """Contacts whose name/nickname/company contains every word of query. Exact names win."""
        q = query.casefold().strip()
        words = q.split()
        hits = {}
        for name, aliases in self.aliases.items():
            hay = " ".join(aliases | {name.casefold()})
            if words and all(w in hay for w in words):
                hits[name] = set(self.keys_by_name[name])
        exact = {n: k for n, k in hits.items() if n.casefold() == q or q in self.aliases[n]}
        return exact or hits


# --------------------------------------------------------------------------- messages db

@dataclass
class Conversation:
    """One person (all their 1:1 chats across iMessage/SMS/RCS/email merged) or one group chat."""
    key: str
    id: int
    is_group: bool
    chat_ids: list = field(default_factory=list)
    handles: list = field(default_factory=list)
    display_name: str | None = None
    label: str = ""

    def header(self, contacts: Contacts) -> str:
        if self.is_group:
            names = [contacts.name(h) or h for h in self.handles]
            members = ", ".join(names[:6]) + (f" +{len(names) - 6}" if len(names) > 6 else "")
            return f"[group] {self.label}" + (f" — {members}" if self.display_name else "")
        return f"{self.label} ({', '.join(self.handles)})" if self.handles and self.label not in self.handles else self.label


class Messages:
    def __init__(self, db_path: str = CHAT_DB, contacts: Contacts | None = None):
        if not os.path.exists(db_path):
            raise AccessError(
                f"{db_path} not found or not visible. On macOS, grant Full Disk Access to the app running "
                "this terminal (System Settings > Privacy & Security > Full Disk Access), then restart it."
            )
        try:
            self.con = _connect_ro(db_path)
            self.cols = {r[1] for r in self.con.execute("PRAGMA table_info(message)")}
            top = self.con.execute("SELECT MAX(date) FROM message").fetchone()[0] or 0
        except sqlite3.Error as e:
            raise AccessError(
                f"Cannot read {db_path} ({e}). Grant Full Disk Access to the terminal app "
                "(System Settings > Privacy & Security > Full Disk Access), then restart it."
            ) from e
        self.scale = 1_000_000_000 if top > 10**12 else 1  # nanoseconds since 2001 (seconds before 10.13)
        self.contacts = contacts if contacts is not None else Contacts()
        self.handles = dict(self.con.execute("SELECT ROWID, id FROM handle"))
        self._load_conversations()

    # time conversion -------------------------------------------------------
    def unix(self, apple_date: int) -> float:
        return (apple_date or 0) / self.scale + APPLE_EPOCH

    def apple(self, unix_ts: float) -> int:
        return int((unix_ts - APPLE_EPOCH) * self.scale)

    def local(self, apple_date: int) -> dt.datetime:
        return dt.datetime.fromtimestamp(self.unix(apple_date))

    # conversations ---------------------------------------------------------
    def _load_conversations(self) -> None:
        chats = {}
        for cid, ident, disp, style in self.con.execute(
            "SELECT ROWID, chat_identifier, display_name, style FROM chat"
        ):
            chats[cid] = {"ident": ident, "disp": (disp or "").strip() or None, "style": style, "handles": []}
        for cid, hid in self.con.execute("SELECT chat_id, handle_id FROM chat_handle_join"):
            if cid in chats and hid in self.handles and self.handles[hid] not in chats[cid]["handles"]:
                chats[cid]["handles"].append(self.handles[hid])

        self.convs: dict[str, Conversation] = {}
        self.conv_of_chat: dict[int, str] = {}
        for cid in sorted(chats):
            c = chats[cid]
            is_group = c["style"] == GROUP_STYLE
            if is_group:
                key = f"chat:{cid}"
            else:
                handle = c["handles"][0] if c["handles"] else (c["ident"] or "")
                if not c["handles"] and handle:
                    c["handles"].append(handle)
                name = self.contacts.name(handle)
                key = f"contact:{name.casefold()}" if name else f"handle:{handle_key(handle)}"
            conv = self.convs.get(key)
            if conv is None:
                conv = self.convs[key] = Conversation(key=key, id=cid, is_group=is_group, display_name=c["disp"])
            conv.chat_ids.append(cid)
            conv.handles.extend(h for h in c["handles"] if h not in conv.handles)
            self.conv_of_chat[cid] = key

        for conv in self.convs.values():
            if conv.is_group:
                names = [self.contacts.name(h) or h for h in conv.handles]
                listed = ", ".join(names[:4]) + (f" +{len(names) - 4}" if len(names) > 4 else "")
                conv.label = conv.display_name or listed or f"group chat {conv.id}"
            else:
                conv.label = next((self.contacts.name(h) for h in conv.handles if self.contacts.name(h)), None) \
                    or (conv.handles[0] if conv.handles else f"chat {conv.id}")

    def conversation(self, chat_id: int) -> Conversation | None:
        key = self.conv_of_chat.get(chat_id)
        return self.convs.get(key) if key else None

    def sender(self, from_me, handle_id, conv: Conversation | None = None) -> tuple[str, str | None]:
        if from_me:
            return "Me", None
        handle = self.handles.get(handle_id)
        if not handle and conv is not None and not conv.is_group and conv.handles:
            handle = conv.handles[0]
        if not handle:
            return "Unknown", None
        return self.contacts.name(handle) or handle, handle

    # resolution ------------------------------------------------------------
    def resolve_person(self, query: str) -> tuple[str, set[str]]:
        """Map a name / phone / email to the handle keys of exactly one person."""
        if looks_like_handle(query):
            key = handle_key(query)
            return self.contacts.name_by_key.get(key, query), {key}
        found = self.contacts.find(query)
        if len(found) == 1:
            return next(iter(found.items()))
        if len(found) > 1:
            names = sorted(found)
            raise LookupProblem(
                f"{len(names)} contacts match {query!r}: " + "; ".join(names[:15])
                + (" …" if len(names) > 15 else "")
                + ". Use a fuller name, a phone number/email, or --chat ID (see: chats --match)."
            )
        q = query.casefold()
        keys = {handle_key(h) for h in self.handles.values() if q in h.casefold()}
        keys |= {handle_key(h) for conv in self.convs.values() if not conv.is_group and q in conv.label.casefold()
                 for h in conv.handles}
        if keys:
            return query, keys
        raise LookupProblem(f"No contact or handle matches {query!r}. Try: chats --match {query!r}")

    def conversations_with(self, keys: set[str], include_groups: bool = False) -> list[Conversation]:
        out = []
        for conv in self.convs.values():
            conv_keys = {handle_key(h) for h in conv.handles}
            if conv.is_group and not include_groups:
                continue
            if conv_keys & keys:
                out.append(conv)
        return out

    def conversation_for_id(self, chat_id: int) -> Conversation:
        conv = self.conversation(chat_id)
        if conv is None:
            raise LookupProblem(f"No chat with ID {chat_id}. List IDs with: chats --match NAME")
        return conv

    # scanning --------------------------------------------------------------
    def scan(self, chat_ids=None, since: float | None = None, until: float | None = None, decode: bool = True):
        """Yield Row tuples for real messages (no reactions / group events), oldest first."""
        where = ["m.associated_message_type = 0", "m.item_type = 0"]
        params: list = []
        if since is not None:
            where.append("m.date >= ?")
            params.append(self.apple(since))
        if until is not None:
            where.append("m.date < ?")
            params.append(self.apple(until))
        wanted = set(chat_ids) if chat_ids is not None else None
        if wanted is not None and len(wanted) <= 500:
            where.append(f"cmj.chat_id IN ({','.join('?' * len(wanted))})")
            params.extend(sorted(wanted))
        body = "m.text, m.attributedBody" if decode else "NULL, NULL"
        sql = (
            f"SELECT m.ROWID, cmj.chat_id, m.date, m.is_from_me, m.handle_id, {body} "
            "FROM message m JOIN chat_message_join cmj ON cmj.message_id = m.ROWID "
            f"WHERE {' AND '.join(where)} ORDER BY m.date, m.ROWID"
        )
        seen = set()
        for rowid, cid, date, me, hid, text, blob in self.con.execute(sql, params):
            if (wanted is not None and cid not in wanted) or rowid in seen:
                continue
            seen.add(rowid)
            yield Row(rowid, cid, date, bool(me), hid, message_text(text, blob) if decode else None)

    # full detail -----------------------------------------------------------
    def _col(self, name: str) -> str:
        return f"m.{name}" if name in self.cols else "NULL"

    def load(self, rowids) -> list[dict]:
        """Full message dicts (text, sender, attachments, reply context, reactions) in the given order."""
        order = list(dict.fromkeys(rowids))
        c = self._col
        select = (
            "m.ROWID, m.guid, cmj.chat_id, m.date, m.text, m.attributedBody, m.is_from_me, m.handle_id, "
            f"{c('service')}, {c('is_audio_message')}, {c('balloon_bundle_id')}, {c('thread_originator_guid')}, "
            f"{c('date_edited')}, {c('date_retracted')}, {c('expressive_send_style_id')}"
        )
        raw = {}
        attachments = defaultdict(list)
        for chunk in _chunks(order):
            marks = ",".join("?" * len(chunk))
            for r in self.con.execute(
                f"SELECT {select} FROM message m JOIN chat_message_join cmj ON cmj.message_id = m.ROWID "
                f"WHERE m.ROWID IN ({marks})", chunk
            ):
                raw.setdefault(r[0], r)
            for mid, name, path, mime in self.con.execute(
                "SELECT maj.message_id, a.transfer_name, a.filename, a.mime_type FROM message_attachment_join maj "
                f"JOIN attachment a ON a.ROWID = maj.attachment_id WHERE maj.message_id IN ({marks})", chunk
            ):
                attachments[mid].append({
                    "name": name or (os.path.basename(path) if path else None),
                    "mime": mime,
                    "path": os.path.expanduser(path) if path else None,
                })

        msgs = {}
        for rowid in order:
            if rowid not in raw:
                continue
            (_, guid, cid, date, text, blob, me, hid, service, audio, balloon,
             reply_guid, edited, retracted, effect) = raw[rowid]
            conv = self.conversation(cid)
            body = message_text(text, blob)
            atts = attachments.get(rowid, [])
            # U+FFFC with no attachment row = the file was deleted or offloaded from this Mac.
            placeholder_only = not body and not atts and "￼" in (text or decode_attributed_body(blob) or "")
            kind = "text"
            if (retracted or 0) > 0 or ((edited or 0) > 0 and not body and not atts):
                kind, body = "unsent", ""
            elif not body:
                kind = ("voice" if audio else "attachment" if atts or placeholder_only
                        else "app" if balloon else "empty")
            who, handle = self.sender(me, hid, conv)
            msg = {
                "id": rowid,
                "guid": guid,
                "chat_id": cid,
                "conversation_id": conv.id if conv else cid,
                "conversation": conv.label if conv else f"chat {cid}",
                "is_group": bool(conv and conv.is_group),
                "ts": self.local(date).astimezone().isoformat(timespec="seconds"),
                "date": date,
                "from_me": bool(me),
                "sender": who,
                "sender_handle": handle,
                "text": body,
                "kind": kind,
                "service": service,
                "edited": bool((edited or 0) > 0 and kind != "unsent"),
                "attachments": atts,
            }
            if kind == "app" and balloon:
                msg["app"] = balloon.split(":")[-1].split(".")[-1]
            if effect:
                msg["effect"] = effect.split(".")[-1]
            if reply_guid:
                msg["_reply_guid"] = reply_guid
            msgs[rowid] = msg

        self._attach_replies(msgs)
        self._attach_reactions(msgs)
        return [msgs[r] for r in order if r in msgs]

    def _attach_replies(self, msgs: dict) -> None:
        wanted = {m["_reply_guid"] for m in msgs.values() if "_reply_guid" in m}
        found = {}
        for chunk in _chunks(wanted):
            for guid, text, blob, me, hid, cid in self.con.execute(
                "SELECT m.guid, m.text, m.attributedBody, m.is_from_me, m.handle_id, cmj.chat_id FROM message m "
                "LEFT JOIN chat_message_join cmj ON cmj.message_id = m.ROWID "
                f"WHERE m.guid IN ({','.join('?' * len(chunk))})", chunk
            ):
                who, _ = self.sender(me, hid, self.conversation(cid))
                found[guid] = {"sender": who, "text": message_text(text, blob) or "[attachment]"}
        for m in msgs.values():
            guid = m.pop("_reply_guid", None)
            if guid and guid in found:
                m["reply_to"] = found[guid]

    def _attach_reactions(self, msgs: dict) -> None:
        by_guid = {m["guid"]: m for m in msgs.values()}
        if not by_guid:
            return
        since = min(m["date"] for m in msgs.values())
        emoji = self._col("associated_message_emoji")
        state = {}
        for target, kind, emo, me, hid in self.con.execute(
            f"SELECT m.associated_message_guid, m.associated_message_type, {emoji}, m.is_from_me, m.handle_id "
            "FROM message m WHERE m.associated_message_type BETWEEN 2000 AND 3007 AND m.date >= ? "
            "ORDER BY m.date, m.ROWID", (since,)
        ):
            target = (target or "").split("/")[-1].removeprefix("bp:")
            if target not in by_guid:
                continue
            who, _ = self.sender(me, hid, None)
            if kind in REACTIONS:
                state[(target, who)] = (kind, emo)
            elif kind - 1000 in REACTIONS and state.get((target, who), (None,))[0] == kind - 1000:
                del state[(target, who)]
        for (target, who), (kind, emo) in state.items():
            name, symbol = REACTIONS[kind]
            by_guid[target].setdefault("reactions", []).append(
                {"sender": who, "type": name, "emoji": emo or symbol or name}
            )


# --------------------------------------------------------------------------- CLI: chats

def cmd_chats(db: Messages, args) -> int:
    where = "m.associated_message_type = 0 AND m.item_type = 0"
    params = []
    if args.since:
        where += " AND m.date >= ?"
        params.append(db.apple(parse_when(args.since)))
    counts, last = Counter(), {}
    for cid, n, latest in db.con.execute(
        "SELECT cmj.chat_id, COUNT(*), MAX(m.date) FROM chat_message_join cmj "
        f"JOIN message m ON m.ROWID = cmj.message_id WHERE {where} GROUP BY cmj.chat_id", params
    ):
        key = db.conv_of_chat.get(cid)
        if key:
            counts[key] += n
            last[key] = max(last.get(key, 0), latest or 0)

    convs = [c for c in db.convs.values() if counts[c.key]]
    if args.match:
        q = args.match.casefold()
        words = q.split()
        keys = {handle_key(args.match)} if looks_like_handle(args.match) else set()
        for k in db.contacts.find(args.match).values():
            keys |= k

        def hit(conv):
            if keys & {handle_key(h) for h in conv.handles}:
                return True
            names = [db.contacts.name(h) or "" for h in conv.handles]
            hay = " ".join([conv.label, conv.display_name or "", *conv.handles, *names]).casefold()
            return all(w in hay for w in words)

        convs = [c for c in convs if hit(c)]

    sort_key = (lambda c: counts[c.key]) if args.sort == "count" else (lambda c: last.get(c.key, 0))
    convs.sort(key=sort_key, reverse=True)
    total = len(convs)
    if args.limit:
        convs = convs[: args.limit]

    if args.json:
        for c in convs:
            print(json.dumps({
                "id": c.id, "chat_ids": c.chat_ids, "label": c.label, "is_group": c.is_group,
                "display_name": c.display_name,
                "participants": [{"handle": h, "name": db.contacts.name(h)} for h in c.handles],
                "messages": counts[c.key],
                "last_ts": db.local(last[c.key]).astimezone().isoformat(timespec="seconds"),
            }, ensure_ascii=False))
    else:
        if convs:
            print(f"{'ID':>6}  {'LAST MESSAGE':16}  {'MSGS':>7}  CONVERSATION")
        for c in convs:
            print(f"{c.id:>6}  {db.local(last[c.key]):%Y-%m-%d %H:%M}  {counts[c.key]:>7,}  {c.header(db.contacts)}")
    sys.stdout.flush()
    if not convs:
        print("No conversations found." + (f" Nothing matches {args.match!r}." if args.match else ""), file=sys.stderr)
    elif total > len(convs):
        print(f"[{len(convs)} of {total} conversations shown; --limit 0 for all]", file=sys.stderr)
    if db.contacts.sources_read == 0:
        print("[Contacts unreadable: showing raw phone numbers/emails]", file=sys.stderr)
    return 0


# --------------------------------------------------------------------------- CLI: messages

def _make_matcher(terms, regex):
    if not terms and not regex:
        return None
    needles = [t.translate(SMART_QUOTES).casefold() for t in terms or []]
    rx = re.compile(regex, re.IGNORECASE) if regex else None

    def match(text: str) -> bool:
        if not text:
            return False
        norm = text.translate(SMART_QUOTES)
        if rx and (rx.search(text) or rx.search(norm)):
            return True
        folded = norm.casefold()
        return any(n in folded for n in needles)

    return match


def _attachment_label(msg: dict, att: dict) -> str:
    if msg["kind"] == "voice":
        return "voice message"
    mime = att.get("mime") or ""
    return next((k for k in ("image", "video", "audio") if mime.startswith(k + "/")), "file")


def format_message(msg: dict, show_paths: bool = False, marker: str = "") -> str:
    parts = []
    if "reply_to" in msg:
        parts.append(f"[↩ {msg['reply_to']['sender']}: \"{_short(msg['reply_to']['text'])}\"]")
    if msg["kind"] == "unsent":
        parts.append("[unsent]")
    if msg["text"]:
        parts.append(msg["text"])
    for att in msg["attachments"]:
        shown = att["path"] if show_paths and att["path"] else att["name"] or "unnamed"
        parts.append(f"[{_attachment_label(msg, att)}: {shown}]")
    if msg["kind"] == "voice" and not msg["attachments"]:
        parts.append("[voice message]")
    if msg["kind"] == "attachment" and not msg["attachments"]:
        parts.append("[attachment no longer on this Mac]")
    if msg["kind"] == "app":
        parts.append(f"[app: {msg.get('app', 'unknown')}]")
    if msg["kind"] == "empty":
        parts.append("[no text]")
    if msg["edited"]:
        parts.append("(edited)")
    if msg.get("reactions"):
        parts.append("{" + ", ".join(f"{r['emoji']} {r['sender']}" for r in msg["reactions"]) + "}")
    ts = dt.datetime.fromisoformat(msg["ts"]).strftime("%Y-%m-%d %H:%M")
    first, *rest = (f"{marker}{ts}  {msg['sender']}: " + " ".join(parts)).split("\n")
    indent = " " * (len(marker) + 18)
    return "\n".join([first] + [indent + ln if ln.strip() else "" for ln in rest])


def cmd_messages(db: Messages, args) -> int:
    since, until = parse_when(args.since), parse_when(args.until, end=True)

    selected: dict[str, Conversation] = {}
    for cid in args.chat or []:
        conv = db.conversation_for_id(cid)
        selected[conv.key] = conv
    for who in args.with_ or []:
        name, keys = db.resolve_person(who)
        found = db.conversations_with(keys, include_groups=args.include_groups)
        if not found:
            raise LookupProblem(f"No conversations with {name!r}" + ("" if args.include_groups else
                                " (1:1). Add --include-groups to include group chats."))
        for conv in found:
            selected[conv.key] = conv
    chat_ids = sorted({cid for conv in selected.values() for cid in conv.chat_ids}) if selected else None

    from_me = from_keys = None
    if args.from_:
        low = args.from_.casefold()
        if low in ("me", "i", "myself"):
            from_me = True
        elif low in ("them", "others", "not me"):
            from_me = False
        else:
            from_me, from_keys = False, db.resolve_person(args.from_)[1]

    matcher = _make_matcher(args.search, args.regex)
    by_conv: dict[str, list] = defaultdict(list)
    matches = []
    for row in db.scan(chat_ids, since, until, decode=matcher is not None):
        key = db.conv_of_chat.get(row.chat_id, f"chat:{row.chat_id}")
        rows = by_conv[key]
        rows.append((row.date, row.rowid))
        if from_me is not None and row.from_me != from_me:
            continue
        if from_keys is not None and handle_key(db.handles.get(row.handle_id)) not in from_keys:
            continue
        if matcher is not None and not matcher(row.text):
            continue
        matches.append((row.date, key, len(rows) - 1, row.chat_id))

    total = len(matches)
    filtered = matcher is not None or from_me is not None
    if args.count:
        return _print_counts(db, matches, by_conv)

    shown = matches[-args.limit:] if args.limit else matches
    context = args.context if matcher is not None or from_me is not None else 0
    picks: dict[str, set] = defaultdict(set)
    hit_ids = set()
    for _, key, idx, _cid in shown:
        rows = by_conv[key]
        hit_ids.add(rows[idx][1])
        for j in range(max(0, idx - context), min(len(rows), idx + context + 1)):
            picks[key].add(j)

    blocks = []
    for key, idxs in picks.items():
        rows, run = by_conv[key], []
        for j in sorted(idxs):
            if run and j != run[-1] + 1:
                blocks.append((rows[run[0]][0], key, [rows[k][1] for k in run]))
                run = []
            run.append(j)
        if run:
            blocks.append((rows[run[0]][0], key, [rows[k][1] for k in run]))
    blocks.sort()

    loaded = {m["id"]: m for m in db.load([rid for _, _, ids in blocks for rid in ids])}
    previous_key = None
    for n, (_, key, ids) in enumerate(blocks):
        conv = db.convs.get(key)
        if args.json:
            for rid in ids:
                if rid in loaded:
                    m = dict(loaded[rid])
                    m.pop("date", None)
                    m["block"] = n
                    if filtered:
                        m["match"] = rid in hit_ids
                    print(json.dumps(m, ensure_ascii=False))
            continue
        if key != previous_key:
            if previous_key is not None:
                print()
            title = conv.header(db.contacts) if conv else key
            print(f"── {title} · chat {conv.id if conv else '?'} ──")
        else:
            print("   ⋯")
        previous_key = key
        for rid in ids:
            if rid in loaded:
                marker = ("» " if rid in hit_ids else "  ") if context else ""
                print(format_message(loaded[rid], args.paths, marker))

    sys.stdout.flush()  # keep the summary after the results when stdout and stderr share a pipe
    noun = "matching messages" if filtered else "messages"
    if total == 0:
        print(f"[No {noun} found]", file=sys.stderr)
    elif len(shown) < total:
        print(f"[{len(shown)} of {total:,} {noun} shown, most recent; --limit 0 for all, or narrow with --since/--until]",
              file=sys.stderr)
    else:
        print(f"[{total:,} {noun}]", file=sys.stderr)
    if db.contacts.sources_read == 0:
        print("[Contacts unreadable: showing raw phone numbers/emails]", file=sys.stderr)
    return 0


def _print_counts(db: Messages, matches, by_conv) -> int:
    per_conv = Counter(key for _, key, _, _ in matches)
    print(f"{len(matches):,} messages in {len(per_conv):,} conversations")
    for key, n in per_conv.most_common(30):
        conv = db.convs.get(key)
        print(f"  {n:>7,}  {conv.label if conv else key}  (chat {conv.id if conv else '?'})")
    if len(per_conv) > 30:
        print(f"  … {len(per_conv) - 30} more conversations")
    senders = Counter()
    rowids = {by_conv[key][idx][1] for _, key, idx, _ in matches}
    for chunk in _chunks(rowids, 900):
        for me, hid, cid in db.con.execute(
            "SELECT m.is_from_me, m.handle_id, cmj.chat_id FROM message m JOIN chat_message_join cmj "
            f"ON cmj.message_id = m.ROWID WHERE m.ROWID IN ({','.join('?' * len(chunk))})", chunk
        ):
            senders[db.sender(me, hid, db.conversation(cid))[0]] += 1
    print("By sender:")
    for who, n in senders.most_common(15):
        print(f"  {n:>7,}  {who}")
    return 0


# --------------------------------------------------------------------------- entry point

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="imessage.py", description="Read-only access to macOS Messages (chat.db).")
    sub = p.add_subparsers(dest="command", required=True)

    c = sub.add_parser("chats", help="list or find conversations")
    c.add_argument("--match", help="name, phone, email or group name to look for")
    c.add_argument("--since", help="only count activity since WHEN (7d, 2026-01-01, ...)")
    c.add_argument("--sort", choices=["recent", "count"], default="recent")
    c.add_argument("--limit", type=int, default=25, help="max conversations (0 = all; default 25)")
    c.add_argument("--json", action="store_true", help="one JSON object per line")

    m = sub.add_parser("messages", help="read a conversation, search, or list recent messages")
    m.add_argument("--chat", type=int, action="append", help="conversation ID from `chats` (repeatable)")
    m.add_argument("--with", dest="with_", action="append", help="person: contact name, phone or email (repeatable)")
    m.add_argument("--include-groups", action="store_true", help="with --with, also include group chats they're in")
    m.add_argument("--from", dest="from_", help="only messages sent by: me | them | a name/phone/email")
    m.add_argument("--search", action="append", help="case-insensitive text to find (repeatable = any)")
    m.add_argument("--regex", help="regular expression to find (case-insensitive)")
    m.add_argument("--context", type=int, default=0, help="also show N messages around each match")
    m.add_argument("--since", help="from WHEN: today, yesterday, 12h, 7d, 3w, YYYY-MM, YYYY-MM-DD[ HH:MM]")
    m.add_argument("--until", help="through WHEN (a bare date includes that whole day)")
    m.add_argument("--limit", type=int, default=50, help="max messages/matches, most recent (0 = all; default 50)")
    m.add_argument("--count", action="store_true", help="print counts per conversation and sender instead")
    m.add_argument("--paths", action="store_true", help="show full attachment file paths")
    m.add_argument("--json", action="store_true", help="one JSON object per message (NDJSON)")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        # Overrides exist for tests and for reading a copied/backup database.
        db_path = os.environ.get("IMESSAGE_READER_DB", CHAT_DB)
        contact_paths = os.environ.get("IMESSAGE_READER_CONTACTS")
        contacts = Contacts([p for p in contact_paths.split(os.pathsep) if p]) if contact_paths is not None else None
        db = Messages(db_path, contacts)
        return cmd_chats(db, args) if args.command == "chats" else cmd_messages(db, args)
    except AccessError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except LookupProblem as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    sys.exit(main())

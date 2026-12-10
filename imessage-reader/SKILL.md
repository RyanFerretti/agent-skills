---
name: imessage-reader
description: 'Read and search the user''s own iMessage / SMS history on this Mac, read-only. Use when the user asks what someone texted or said, to find or quote a text, to catch up on or summarize a conversation or group chat, to check recent texts, to count or analyze messages ("how often", "who texts me most"), or to pull a photo someone sent. Triggers: iMessage, Messages app, texts, text messages, SMS, group chat, "what did <person> text me", chat.db.'
---

# iMessage Reader

Reads `~/Library/Messages/chat.db` and the local Contacts databases through a stdlib-only Python script. Both are opened read-only; nothing is ever written to them.

**Requires** macOS, `python3`, and Full Disk Access for the app running this terminal (System Settings > Privacy & Security > Full Disk Access, then restart that app). On an access error, tell the user exactly that; don't try workarounds.

```bash
im() { python3 "${CLAUDE_SKILL_DIR}/scripts/imessage.py" "$@"; }   # CLAUDE_SKILL_DIR = this skill's base directory
```

Shell state doesn't carry over between Bash calls, so put that function definition at the start of each call. Use a function, not `IM="python3 …"; $IM`: zsh doesn't split a variable into words, so that form fails there.

## Finding the conversation

```bash
im chats                          # most recent 25 conversations: ID, last message, count, name
im chats --match "sam"            # by contact name, nickname, number, email or group name
im chats --sort count --since 90d # most active lately
```

A conversation is one person (all their iMessage, SMS, RCS and email threads merged) or one group chat. The `ID` column is what `--chat` takes.

## Reading and searching

```bash
im messages --with "Sam Lee"                     # last 50 with a person (name, phone or email)
im messages --chat 42 --since 2026-11-01         # a group chat (or any conversation) by ID
im messages --since today                        # everything today, across all chats
im messages --search "flight" --context 3        # search all chats; show 3 messages around each hit
im messages --with "Sam Lee" --search dinner --search lunch   # repeated --search means any of them
im messages --regex '\b\d{3}-\d{4}\b' --chat 42
im messages --from "Sam Lee" --include-groups    # what Sam sent, in 1:1 and group chats
im messages --search "birthday" --count          # how many, per conversation and per sender
im messages --with "Sam Lee" --json --limit 0 > <scratch-dir>/sam.jsonl   # export for analysis
```

- `--since` / `--until` take `today`, `yesterday`, `12h`, `7d`, `3w`, `YYYY-MM`, `YYYY-MM-DD` or `"YYYY-MM-DD HH:MM"`. A bare date in `--until` includes that whole day.
- `--limit` (default 50) keeps the **most recent** N messages or matches. The line at the end (`[50 of 1,234 matching messages shown…]`) tells you when results were cut off. If the answer may be in older messages, narrow the dates or raise `--limit`. Don't assume what you see is everything.
- Output: `YYYY-MM-DD HH:MM  Sender: text`, with `[↩ Sender: "quoted"]` for replies, `{❤️ Name}` for reactions, `[image: name]` for attachments, and `(edited)` / `[unsent]` flags. `--paths` adds full attachment paths. `--json` returns one object per message with all of these fields.

## Gotchas

- **Never read `message.text` directly for content.** On current macOS almost every message has a NULL `text`; the words live in the `attributedBody` blob. The script decodes it. For custom SQL, see the library section below.
- **Ambiguous names exit with code 2** and list the candidates ("2 contacts match 'Alex': …"). Ask the user which one, or use a full name, number, email or `--chat ID`. Don't guess.
- **Numbers not in Contacts show up as raw handles** (`+15551234567`, short numeric codes for businesses). "Me" is the user.
- **Edits and unsends:** you see the final edited text, marked `(edited)`. Unsent messages show as `[unsent]`, and their content can't be recovered. Don't speculate about it.
- **"[attachment no longer on this Mac]"** means the file was deleted or offloaded to iCloud. To view a photo that is still on disk, use `--paths`. Images are often HEIC: convert one copy into scratch space with `sips -s format jpeg <path> --out <scratch>/x.jpg` before reading it. Never modify files under `~/Library/Messages`.
- **Reactions and group events (renames, joins) are not counted as messages.** Reactions are shown attached to the message they react to.
- **Time zone:** timestamps are in the Mac's local time zone.

## Privacy

This is the user's private correspondence, including other people's words. Show only what the question needs: quote the relevant lines and summarize the rest instead of dumping whole threads into the chat. Never send message content, names or numbers to external services, web tools or other people unless the user explicitly asks. Exports belong in scratch or temp space, not in a project or git repo.

## Library use (custom analysis)

When the CLI can't express the question (trends over time, response times, word counts), import the script instead of writing SQL against `chat.db` by hand:

```python
import sys; sys.path.insert(0, "<skill-dir>/scripts"); import imessage as im
db = im.Messages()
conv = db.conversations_with(db.resolve_person("Sam Lee")[1])[0]
for row in db.scan(chat_ids=conv.chat_ids, since=im.parse_when("2026-01-01")):
    # row: rowid, chat_id, date (Apple time; db.local(row.date) -> datetime), from_me, handle_id, text (decoded)
    who, _ = db.sender(row.from_me, row.handle_id, conv)
```

`db.load(rowids)` returns full message dicts with attachments, replies and reactions. For raw SQL, read [references/schema.md](references/schema.md) first.

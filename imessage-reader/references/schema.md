# chat.db schema notes (for custom SQL)

Read this only when `imessage.py` (CLI or library) can't answer the question. Always open the database read-only: `sqlite3 "file:$HOME/Library/Messages/chat.db?mode=ro"`, or `sqlite3.connect("file:...?mode=ro", uri=True)` in Python.

## Tables and joins

| Table | Key columns |
|---|---|
| `message` | `ROWID`, `guid`, `text` (usually NULL), `attributedBody` (blob holding the text), `date` (see Dates), `is_from_me`, `handle_id` (the sender for incoming messages; 0 for your own), `service` (iMessage/SMS/RCS), `associated_message_type`, `associated_message_guid`, `associated_message_emoji`, `item_type`, `thread_originator_guid` (inline reply → parent `guid`), `date_edited`, `date_retracted`, `is_audio_message`, `balloon_bundle_id` (app/link messages) |
| `chat` | `ROWID`, `chat_identifier` (phone/email for 1:1, `chat…` for groups), `display_name` (group name), `style` (43 = group, 45 = 1:1), `service_name` |
| `handle` | `ROWID`, `id` (phone in E.164 such as `+15551234567`, email, or short code) |
| `chat_message_join` | `chat_id` → `chat.ROWID`, `message_id` → `message.ROWID` |
| `chat_handle_join` | `chat_id`, `handle_id`: chat participants, not including you |
| `attachment` / `message_attachment_join` | `filename` (path starting with `~`), `mime_type`, `transfer_name` |

## Rules that are easy to get wrong

1. **Text:** use `COALESCE(NULLIF(text, ''), <decoded attributedBody>)`. SQL can't decode the blob, so fetch it and call `imessage.decode_attributed_body(blob)`. Remove U+FFFC (the placeholder for an inline attachment).
2. **Real messages only:** filter `associated_message_type = 0 AND item_type = 0`. Values 2000–2007 add a reaction (love, like, dislike, laugh, emphasize, question, emoji, sticker); 3000–3007 remove one. `associated_message_guid` looks like `p:0/<guid>` or `bp:<guid>`. A non-zero `item_type` is a group event (rename, member joined or left).
3. **Dates:** nanoseconds since 2001-01-01 UTC (plain seconds on databases older than macOS 10.13): `datetime(date/1000000000 + 978307200, 'unixepoch', 'localtime')`. To filter by date, compare against the raw `date` column, which is indexed and exact, rather than a formatted string.
4. **One person, several chats:** iMessage, SMS and email threads with the same person are separate `chat` rows, sometimes with the same `chat_identifier`. Join through `chat_handle_join`/`handle`, and normalize phone numbers to their last 10 digits (`imessage.handle_key`) to match contacts.
5. **Group senders:** for incoming messages, `message.handle_id` is the sender. Map it through `handle.id` and then Contacts (`imessage.Contacts().name(handle)`).
6. **Unsent:** `date_retracted > 0`, or `date_edited > 0` with no text and no attachment. The content is gone.
7. **Contacts:** `~/Library/Application Support/AddressBook/Sources/*/AddressBook-v22.abcddb` (plus the top-level one). Tables: `ZABCDRECORD` (`ZFIRSTNAME`, `ZLASTNAME`, `ZNICKNAME`, `ZORGANIZATION`), `ZABCDPHONENUMBER` (`ZOWNER`, `ZFULLNUMBER`), `ZABCDEMAILADDRESS` (`ZOWNER`, `ZADDRESS`).

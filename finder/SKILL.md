---
name: finder
description: Reveal the files created in the previous turn in Finder, selected together in one window per folder, ready to drag into an email or Slack. Run only when the user types /finder.
disable-model-invocation: true
allowed-tools: Bash
---

# Finder

Open Finder on the files you made in your previous turn, with them selected, so the user can drag them into an email or Slack.

## Which files

Your previous turn is everything you did in reply to the user's message just before `/finder`. Take the files you created or wrote there: new files from Write, and files produced by commands you ran (exports, renders, conversions, downloads, generated documents). Use absolute paths.

- Leave out throwaway helpers, such as a scratch script you wrote only to produce the real file. The user wants the things they would attach.
- If that turn created nothing but modified existing files, use those.
- If that turn touched no files, use the most recent earlier turn that did.
- If you can't tell which files are meant, ask instead of guessing.

## Reveal them

Pass every path to the script in a single call:

```bash
bash "${CLAUDE_SKILL_DIR}/scripts/reveal.sh" "/abs/path/one.pdf" "/abs/path/two.png"
```

It groups the files by folder, opens one Finder window per folder with that folder's files selected, brings Finder to the front, and prints the summary.

## Reply

Reply with the script's stdout exactly as printed and nothing else:

```
Opened:
- /full/path/of/folder
  - file-one.pdf
  - file-two.png
- /full/path/of/another/folder
  - file-three.csv
```

If the script reported a path on stderr as `Not found:`, add one line after the list naming it.

## Gotchas

- **Quote every path.** Generated file names often contain spaces.
- **`Not authorized to send Apple events to Finder` (-1743):** the terminal app lacks Automation permission for Finder. Tell the user to allow it in System Settings > Privacy & Security > Automation, then rerun `/finder`. Don't try workarounds.

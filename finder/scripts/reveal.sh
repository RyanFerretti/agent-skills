#!/bin/bash
# Reveal files in Finder: one window per folder, with that folder's files selected together.
# Usage: reveal.sh <file> [file ...]
# Prints the "Opened:" summary on stdout. Paths that don't exist are reported on stderr and skipped.

files=()
for f in "$@"; do
  if [ ! -e "$f" ]; then
    echo "Not found: $f" >&2
    continue
  fi
  abs=$(realpath "$f")
  dup=0
  for x in ${files[@]+"${files[@]}"}; do [ "$x" = "$abs" ] && dup=1 && break; done
  [ $dup -eq 0 ] && files+=("$abs")
done

if [ ${#files[@]} -eq 0 ]; then
  echo "No existing files to reveal." >&2
  exit 1
fi

# Parent folders in first-seen order.
dirs=()
for f in "${files[@]}"; do
  d=$(dirname "$f")
  seen=0
  for x in ${dirs[@]+"${dirs[@]}"}; do [ "$x" = "$d" ] && seen=1 && break; done
  [ $seen -eq 0 ] && dirs+=("$d")
done

out="Opened:"
status=0
for d in "${dirs[@]}"; do
  group=()
  for f in "${files[@]}"; do [ "$(dirname "$f")" = "$d" ] && group+=("$f"); done

  # Revealing the whole list at once opens one window for the folder with every item selected.
  if osascript - "${group[@]}" >/dev/null <<'APPLESCRIPT'
on run argv
  set theItems to {}
  repeat with p in argv
    set end of theItems to (POSIX file (contents of p)) as alias
  end repeat
  tell application "Finder"
    reveal theItems
    activate
  end tell
end run
APPLESCRIPT
  then
    out+=$'\n'"- $d"
    for f in "${group[@]}"; do out+=$'\n'"  - $(basename "$f")"; done
  else
    status=1
  fi
done

[ "$out" != "Opened:" ] && echo "$out"
exit $status

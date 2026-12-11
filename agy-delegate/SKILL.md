---
name: agy-delegate
description: Delegate a scoped coding, refactoring, codebase analysis, or second-opinion review task to Google Antigravity (`agy` CLI / Gemini 4 Neon) in headless mode. Trigger on "delegate to gemini", "hand off to agy", "have gemini implement", "gemini second opinion", "run in antigravity", or "/agy-delegate".
allowed-tools: Bash, Read, Edit, Write, Grep, Glob
color: cyan
---

# Antigravity Delegation (`agy -p`)

Delegate a well-scoped task from Claude Code to the **unmodified `agy` CLI** (Google Antigravity) using headless print mode (`agy -p`). Keep handoffs isolated, bounded, and verifiable.

## Terms-of-Service Boundaries (Non-Negotiable)

- **Always invoke the unmodified `agy` binary** (`agy -p ...` / `agy -r <id> -p ...`).
- **Never** read or extract OAuth tokens/credentials from `~/.gemini/`, **never** call Google/Antigravity endpoints directly, and **never** build a model proxy wrapper around `agy`.

## Prerequisites

Require a clear, self-contained task before invoking `agy`:
- What the worker owns (files, branch/worktree, or read-only analysis target)
- Hard constraints (files not to touch, forbidden commands, project conventions)
- Verification criteria (exact test/lint/typecheck commands that define "done")

## Model Selection

Pick from `agy models` based on task weight (default: `gemini-4-neon-high`):

| Task | Model |
| --- | --- |
| Mechanical sweeps, small fixes, typing/lint chores | `gemini-4-neon-medium` |
| Standard feature implementation, bug fixes, test writing, code review | `gemini-4-neon-high` |
| Whole-codebase audits, complex architecture/refactors, gnarly bugs | `gemini-4-neon-xhigh` |

## Workflow

### 1. Isolate Write Tasks in a Git Worktree

- **Read-only tasks** (analysis, planning, second-opinion review): run in the current repo with `--mode plan --sandbox`.
- **Write/implementation tasks:** always create a clean git worktree on a new branch from the target base (e.g., `origin/master`) so Claude Code and `agy` never edit the same working tree simultaneously:

```bash
git fetch origin
git worktree add -b <branch-name> ./tmp/worktrees/<task-slug> origin/master
```

### 2. Write a Crisp Brief & Run `agy -p`

Write temp prompt/output files under `./tmp/` (gitignored, never `/tmp/`). Pass **file paths, git commands, and verification commands** — do not paste large file contents (`agy` has full repo tools).

#### Pattern A: Implementation (Isolated Worktree)

```bash
WORKTREE="./tmp/worktrees/<task-slug>"
mkdir -p ./tmp
RUN_ID="agy-delegate-$(date +%s)-$$"
PROMPT_FILE="./tmp/${RUN_ID}-prompt.txt"
JSON_FILE="./tmp/${RUN_ID}-result.json"
ERR_FILE="./tmp/${RUN_ID}-stderr.log"

cat > "$PROMPT_FILE" << 'PROMPT_EOF'
## Goal
{{GOAL}}

## Scope & Files
{{FILE_POINTERS_AND_OWNERSHIP}}

## Hard Constraints
- Work only inside this worktree; do not touch other worktrees or the main checkout.
- {{PROJECT_SPECIFIC_CONSTRAINTS}}

## Verification (Definition of Done)
Run and confirm green before finishing:
{{VERIFICATION_COMMANDS}}

## Final Reply
Summarize changed files, exact verification results, and any blockers or open questions.
PROMPT_EOF

PROMPT_ABS="$(pwd)/$PROMPT_FILE"
(
  cd "$WORKTREE" && \
  agy -p "$(cat "$PROMPT_ABS")" \
    --model gemini-4-neon-high \
    --mode auto \
    --sandbox \
    --output-format json \
    --print-timeout 20m
) > "$JSON_FILE" 2> "$ERR_FILE"

CONVERSATION_ID=$(python3 -c "import json; print(json.load(open('$JSON_FILE')).get('conversation_id',''))")
STATUS=$(python3 -c "import json; print(json.load(open('$JSON_FILE')).get('status',''))")
RESPONSE=$(python3 -c "import json; print(json.load(open('$JSON_FILE')).get('response',''))")

echo "CONVERSATION_ID=$CONVERSATION_ID"
echo "STATUS=$STATUS"
echo "---RESPONSE---"
echo "$RESPONSE"
```

**Permission modes for write tasks:**
- Default to `--mode auto --sandbox` (autonomous edits + sandboxed shell).
- If the task needs local DB, git, or package-install commands that the OS sandbox blocks, use `--dangerously-skip-permissions` **only** inside a disposable worktree and only when the user approves unattended execution.
- For file-edits-only (Claude Code runs tests afterward), use `--mode accept-edits`.

#### Pattern B: Read-Only Analysis or Second-Opinion Review

```bash
mkdir -p ./tmp
RUN_ID="agy-review-$(date +%s)-$$"
PROMPT_FILE="./tmp/${RUN_ID}-prompt.txt"
JSON_FILE="./tmp/${RUN_ID}-result.json"
ERR_FILE="./tmp/${RUN_ID}-stderr.log"

cat > "$PROMPT_FILE" << 'PROMPT_EOF'
{{ANALYSIS_OR_REVIEW_BRIEF}}
PROMPT_EOF

agy -p "$(cat "$PROMPT_FILE")" \
  --model gemini-4-neon-high \
  --mode plan \
  --sandbox \
  --output-format json \
  --print-timeout 15m \
  > "$JSON_FILE" 2> "$ERR_FILE"
```

### 3. Inspect, Verify & Bounded Follow-Up (Max 1–2 Rounds)

Claude Code owns review and integration after `agy` exits:

1. Inspect `git -C "$WORKTREE" status` and `git -C "$WORKTREE" diff`, and verify tests/lint/typecheck.
2. If targeted fixes are needed, resume the **exact same `agy` session** by `CONVERSATION_ID`:

```bash
FOLLOWUP_JSON="./tmp/${RUN_ID}-round2.json"
FOLLOWUP_ERR="./tmp/${RUN_ID}-round2.stderr.log"

(
  cd "$WORKTREE" && \
  agy -r "$CONVERSATION_ID" \
    -p "{{CONCRETE_FIX_LIST}}" \
    --mode auto \
    --sandbox \
    --output-format json \
    --print-timeout 15m
) > "$FOLLOWUP_JSON" 2> "$FOLLOWUP_ERR"
```

3. Stop after at most **2 follow-up rounds**. If issues remain, fix directly in Claude Code or escalate to the user.
4. Land the work (commit/PR or merge) and remove the temporary worktree (`git worktree remove "$WORKTREE"`).

## Gotchas

- **`--disable-slash-commands` disables `--mode plan`:** `agy` warns and ignores `--mode plan` if `--disable-slash-commands` is also passed. Never combine them.
- **Always separate `stdout` and `stderr`:** `agy` emits warnings to `stderr` even with `--output-format json`. Always redirect `> "$JSON_FILE" 2> "$ERR_FILE"` so `json.load()` never chokes on a warning line; inspect `$ERR_FILE` if `STATUS != SUCCESS` or `$JSON_FILE` is empty.
- **Exact JSON keys:** `--output-format json` emits `conversation_id` (snake_case), `status`, `response`, `duration_seconds`, `num_turns`, and `usage`.
- **Resume explicitly by ID:** Always pass `agy -r "$CONVERSATION_ID"` — never `-c` / `--continue`, which can collide with an interactive `agy` session running in another terminal. Re-pass `--mode` and `--sandbox` on resume.
- **Resolve prompt path before `cd`:** Capture `PROMPT_ABS="$(pwd)/$PROMPT_FILE"` before entering the worktree subshell so relative paths do not break.
- **Never share a working copy:** Running `agy` in write mode inside the same directory Claude Code is editing causes race conditions and clobbered edits.

---
name: codex-review
description: Short, material code review loop with Codex CLI (1-2 rounds max). Sends changes to Codex for scoped review on money, data, security, and visible behavior; triages findings; verifies fixes in one bounded round. Use when user asks for a Codex review or an external AI review of their changes.
allowed-tools: Bash, Read, Edit, Write, Grep, Glob
color: yellow
---

# Codex Review — Lean 1-2 Round Loop

Orchestrate a focused code review with OpenAI Codex CLI. Keep reviews **short, material, and proportionate**: 1 round (2 at most), concrete failures only, builder triages.

## Prerequisites

Require a clear review target (PR number, branch, specific files, or spec/plan doc). If the user says only "review my code," ask what to review first.

## Step 0: Build the Review Brief

Before invoking Codex, map the change so Codex gets crisp navigation pointers (**pass file paths and git commands, never paste file contents** — Codex runs with `--sandbox read-only` and `--cd`):
1. Identify the diff (`git diff master...HEAD`, `gh pr diff <n>`, or target files).
2. List changed files with a one-line note on each, plus key callers/dependents and relevant tests.
3. Summarize the **Why** and constraints (motivation, scale/context, deliberate scope boundaries).

## Step 1: Round 1 — Scoped Review

Write temp files under `./tmp/` (never `/tmp/`), ensuring `tmp/` is in `.gitignore`, and capture `THREAD_ID` from the JSONL output.

```bash
mkdir -p ./tmp
if [ -f .gitignore ] && ! grep -qx 'tmp/' .gitignore; then
  echo 'tmp/' >> .gitignore
fi
RUN_ID="codex-review-$(date +%s)-$$"
JSON_FILE="./tmp/${RUN_ID}-events.jsonl"
PROMPT_FILE="./tmp/${RUN_ID}-prompt.txt"

cat > "$PROMPT_FILE" << 'PROMPT_EOF'
You are a senior engineer doing a concise, pragmatic code review. Keep feedback material and proportionate.

## Why This Change
{{WHY}}

## Requirements / Spec
{{SPEC_INSTRUCTIONS}}

## What to Review
{{GIT_COMMANDS}}

Changed files:
{{CHANGED_FILES_LIST}}

Related files for context:
{{RELATED_FILES_LIST}}

## Blocking Bar (at most ~5 blocking findings)
Flag ONLY issues that cause real, realistic problems in production:
- Money or accounting corruption (wrong totals, double posting, broken idempotency)
- Data loss, corruption, or broken migrations
- Tenant isolation, auth, or real security flaws
- Real crashes, logic bugs, or broken visible user outcomes on plausible inputs
- Over-engineering in this diff (speculative abstractions, disproportionate defenses, bloat)
- A doc/runbook/comment error ONLY if it would cause an operator or developer to take a wrong or dangerous action

Do NOT block on:
- Style, formatting, or naming unless actively misleading
- Missing comments/docs, or imprecise prose/overstatement that does not mislead an operator into a dangerous action
- Exotic or hypothetical failure chains (e.g., adversarial inputs on owner-only env vars, bespoke retry/rollback engines for rare failures)
- Extra test permutations when the core path is already covered
- Pre-existing issues outside this change (put under FOLLOW-UP)

If the change is solid, say APPROVED. Do not invent findings to justify the round.

## Response Format
VERDICT: [APPROVED | CHANGES_REQUESTED]

For each blocking issue (cap ~5):
ISSUE [number]:
FILE: [exact path]
LINE: [line or range]
PRIORITY: [P0 | P1 | P2]
FAILURE SCENARIO: [concrete realistic input/state -> bad outcome]
FIX SIZE: [trivial | small | architectural]
DESCRIPTION: [concise explanation]
SUGGESTION: [minimal fix]

FOLLOW-UP: [non-blocking notes, prose nits, pre-existing items — omit if none]

If APPROVED:
SUMMARY: [1-2 sentence confirmation]
PROMPT_EOF

codex exec \
  --json \
  --cd "$(pwd)" \
  --sandbox read-only \
  - < "$PROMPT_FILE" > "$JSON_FILE" 2>&1

THREAD_ID=$(head -1 "$JSON_FILE" | python3 -c "import sys,json; print(json.load(sys.stdin).get('thread_id',''))")
RESPONSE=$(python3 -c "
import json
for line in open('$JSON_FILE'):
    try:
        evt = json.loads(line)
        if evt.get('type') == 'item.completed' and evt.get('item',{}).get('type') == 'agent_message':
            print(evt['item']['text'])
    except Exception:
        pass
")

echo "THREAD_ID=$THREAD_ID"
echo "RUN_ID=$RUN_ID"
echo "---RESPONSE---"
echo "$RESPONSE"
```

## Step 2: Builder Triage

If `VERDICT: APPROVED`, go straight to **Step 4**.

If `VERDICT: CHANGES_REQUESTED`, inspect each cited file/line and triage every issue into one of three buckets:
1. **Fix now:** Genuinely meets the blocking bar and has a proportionate fix. Keep the fix minimal; check siblings only within the files/feature touched by this change (log out-of-scope pre-existing siblings as a one-line follow-up rather than expanding PR scope).
2. **Dismiss / defer (no stall):** Speculative edge cases, prose nits, or fixes disproportionate to the risk. Do **not** bolt on defensive bloat to appease a weak finding, and do **not** halt the session over minor disagreements. Record a one-line rationale for the follow-up brief and final summary to the user.
3. **Escalate to the user:** ONLY when you disagree on a genuine **P0/P1** issue (money, data integrity, tenant isolation, security) where the trade-off needs a human call.

If you dismissed every issue with clear rationale and made no code changes, stop here and report the triage summary to the user (no Round 2 needed).

## Step 3: Round 2 — Bounded Verification (Final Round)

If you made fixes in Step 2, resume the same Codex thread (`codex exec resume`, omitting `--cd` and `--sandbox` which are inherited) for **one bounded verification pass**:

```bash
PROMPT_FILE="./tmp/{{RUN_ID}}-round2.txt"

cat > "$PROMPT_FILE" << 'PROMPT_EOF'
I triaged your Round 1 findings:

Fixed:
{{FIXES_SUMMARY_BY_ISSUE_NUMBER}}

Dismissed / deferred (with rationale):
{{DISMISSED_SUMMARY_OR_NONE}}

Please verify ONLY that the fixes above resolve their cited issues and introduce no bugs in the lines changed by those fixes. Do not start a broad re-audit or reopen dismissed non-blocking items unless there is a concrete P0/P1 failure scenario.

Reply with VERDICT: APPROVED or VERDICT: CHANGES_REQUESTED (only remaining/new P0/P1 defects in the fix diff).
PROMPT_EOF

codex exec resume --json {{THREAD_ID}} \
  - < "$PROMPT_FILE" > "{{JSON_FILE}}" 2>&1
```

Extract `RESPONSE` the same way as Step 1.

**Hard stop after Round 2:**
- Do **not** run a third "final full re-review" pass.
- If Round 2 returns `VERDICT: APPROVED`, go to **Step 4**.
- If Round 2 still returns `CHANGES_REQUESTED`, **stop the autonomous loop** and present a concise summary of the remaining items + your recommendation to the user. Never grind past 2 rounds without explicit user instruction.

## Step 4: Report Result

```
## Codex Review: [APPROVED | STOPPED AFTER ROUND 2]
- **Rounds:** [1 or 2]
- **Fixed:** [brief bullet list, or "none"]
- **Dismissed / deferred:** [one-line rationale per item, or "none"]
- **Summary:** [Codex's 1-2 sentence confirmation or remaining items for user]
```

## Key Operational Rules
1. Always use `--json`, capture `thread_id` from line 1, and resume by explicit `THREAD_ID` (never `--last`).
2. Only pass `--cd "$(pwd)"` and `--sandbox read-only` on the initial `codex exec` call, not on `resume`.
3. Never pass `--model` unless the user explicitly asks for one.
4. Keep temp files in `./tmp/` with a unique `RUN_ID`.
5. Keep fixes minimal — never refactor surrounding code or expand PR blast radius mid-review.

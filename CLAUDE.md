# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Repo Is

A collection of custom Claude Code agent skills (slash commands). Each skill lives in its own directory with a `SKILL.md` file that defines the skill's behavior, triggers, and instructions.

## Repo Structure

- Each top-level directory (e.g., `get-date/`, `codex-review/`) is a standalone skill
- Skills are defined entirely by a `SKILL.md` file using YAML frontmatter + markdown instructions
- `.agents/skills/` and `.claude/skills/` are empty skill registration directories

## Skill File Format

A `SKILL.md` has this structure:

```markdown
---
name: <skill-name>
description: <when/how to trigger this skill>
allowed-tools: <comma-separated list of tools the skill can use> (optional)
color: <terminal color> (optional)
---

# Skill Title

Instructions for Claude when this skill is invoked.
```

## Commands

- **Create a new skill**: `npm skill init`
- **Register a skill**: `npx skills add [path to skill dir]`

## After Editing a Skill

Edits in this repo don't propagate to the installed copies automatically (`npx skills update` doesn't track local skills). After committing changes to a skill, copy the updated file to the installed location:

```bash
cp <skill-dir>/SKILL.md ~/.agents/skills/<skill-name>/SKILL.md
```

For example: `cp codex-review/SKILL.md ~/.agents/skills/codex-review/SKILL.md`

`~/.claude/skills/<skill-name>` symlinks to `~/.agents/skills/<skill-name>`, so the copy is all that's needed.

## Creating & Improving Skills

Before creating or significantly improving a skill, read `docs/lessons-from-building-cc-skills.md` for best practices on skill types, gotchas sections, progressive disclosure, description writing, and more.

## Current Skills

- **get-date**: Simple skill that runs `date` — good reference for minimal skill structure
- **codex-review**: Lean 1-2 round review loop with OpenAI Codex CLI (`codex exec --json`, resume via thread ID). Codex flags only material blocking issues; Claude triages (fix / dismiss with rationale / escalate P0-P1 disagreements) and hard-stops after round 2
- **imessage-reader**: Read-only iMessage/SMS reader. `scripts/imessage.py` is a stdlib-only CLI + library (decodes `attributedBody`, merges a person's chats, names group senders from Contacts). Tests use synthetic fixture DBs: `python3 -m unittest discover -s imessage-reader/tests`. Never commit real message data.
- **finder**: User-only `/finder` slash command (`disable-model-invocation: true`). `scripts/reveal.sh` groups paths by folder and runs one AppleScript `reveal` per folder, which opens one window with all of that folder's files selected, then prints the `Opened:` summary.
- **agy-delegate**: Delegates scoped implementation, refactoring, analysis, or second-opinion review tasks from Claude Code to the unmodified Google Antigravity CLI (`agy -p --output-format json`) with worktree isolation and `agy -r <conversation_id>` resume.

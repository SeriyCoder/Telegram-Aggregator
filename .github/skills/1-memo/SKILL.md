---
name: 1-memo
description: 'Step 1 of the working contour: write a design memo for one backlog item, no code. Use when the user runs /1-memo <ITEM-ID>.'
argument-hint: '<ITEM-ID>, e.g. M1-01'
disable-model-invocation: true
---

# Step 1 — Memo

Item: the argument given with the command (Backlog item ID, e.g. M1-01); if none is given, ask for it.

## Preconditions

1. Read [STATUS.md](../../../doc/work/STATUS.md). `stage` must be `idle`. Otherwise
   refuse: name the current item and stage and the step that must finish first.
2. Find the item in [backlog.md](../../../doc/backlog.md). If it does not exist or
   is already ticked, refuse.

## Do

1. Read the [specification](../../../doc/spec/telegram-knowledge-base.md) sections the item references,
   the [project brief](../../copilot-instructions.md) and any existing code the
   item touches.
2. Copy [memo.template.md](../../../doc/work/templates/memo.template.md) to
   `doc/work/active/<ITEM-ID>-memo.md` and fill every section. `status: draft`.
   Set `kind: research` only when the item produces documents alone (ADR,
   evaluation, spec notes, backlog) and changes no file under `src/` or
   `tests/`; otherwise `kind: behaviour`.
3. The **Privacy and Credential Safety** section is mandatory and specific to the item. "Not
   affected" needs a one-sentence reason.
4. List every file expected to change. Put at least two entries in *Out of
   scope*.
5. End the memo with numbered Open Questions, each with a recommended answer.
6. Update STATUS: `current_item`, `stage: memo`, `active_memo`, `updated`.

## Never

- Write code, pseudo-code blocks or tests. Prose, tables and paths only.
- Edit anything outside `doc/work/`.

Finish with the handoff block from
[workflow.instructions.md](../../instructions/workflow.instructions.md). Do not
continue into `/2-tests`.

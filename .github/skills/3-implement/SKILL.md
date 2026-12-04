---
name: 3-implement
description: 'Step 3 of the working contour: implement the approved memo until the suite is green. Use when the user runs /3-implement.'
disable-model-invocation: true
---

# Step 3 — Implement (GREEN)

## Preconditions

[STATUS.md](../../../doc/work/STATUS.md) `stage` must be `tests` and the active
test plan must be `state: red`, or `state: not-applicable` when the memo has
`kind: research`. Otherwise refuse and name the missing step.

For `kind: research`, produce only the documents the memo names. Changing any
file under `src/` or `tests/` is out of scope: stop, set `stage: blocked` and
ask for the memo to be reclassified. Step 2 (full suite, type check, linter)
still runs, and the Run Record keeps `state: not-applicable`.

## Do

1. Implement exactly what the memo describes, in the files it lists.
2. Run the default test suite (all active tests; paused-item tests explicitly
   marked `deferred` are excluded), then the type check and linter named in the
   stack instruction files under [.github/instructions/](../../instructions/).
   Fix until all active checks are green. Do not defer tests for the active
   item. When resuming a paused item, remove its tests' `deferred` markers first.
3. Record every departure from the memo in its Deviations table, with a reason.
4. File anything discovered outside the memo's scope as a new backlog item. Do
   not tick it and do not implement it.
5. Update the test plan Run Record, `state: green`.
6. Update STATUS: `stage: implement`, `updated`. If blocked, `stage: blocked`
   and state the blocker in the memo.

## Never

- Exceed the memo's scope.
- Weaken, skip, delete or rewrite a test's expectation to make it pass.
- Mark tests for the active item as `deferred` to make the suite pass.
- Break a hard rule in the Domain Risk section of
  [workflow.instructions.md](../../instructions/workflow.instructions.md).

Finish with the handoff block from
[workflow.instructions.md](../../instructions/workflow.instructions.md). Do not
continue into `/4-close`.

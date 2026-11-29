# Test Plan — <ITEM-ID> <Title>

| Field | Value |
| --- | --- |
| item | <ITEM-ID> |
| memo | `doc/work/active/<ITEM-ID>-memo.md` |
| created | <YYYY-MM-DD> |
| state | red |

<!-- state: red -> green for kind: behaviour. For kind: research use
     state: not-applicable, fill only "Why No New Tests" and the Run Record
     baseline, and delete the remaining sections. -->

## Why No New Tests (kind: research only)

The memo changes no file under `src/` or `tests/`; name the documents it
produces and why no behaviour can regress.

## Test Files

| Path | Runner | Covers |
| --- | --- | --- |

## Happy Path

-

## Privacy and Credential Safety (mandatory when tests.instructions.md requires it)

| Check | Test name |
| --- | --- |
| Unauthenticated clients cannot access private content | |
| Credentials/session material are absent from responses, exceptions and logs | |
| Session/configuration files are not web-served | |
| Simulated rate limits are respected without early retry or evasion | |
| Tests use no live network or real Telegram session | |

## Edge And Degenerate Cases

| Case | Test name |
| --- | --- |
| Empty input | |
| Single element | |
| All values equal | |
| Maximum realistic size | |
| No feasible solution | |

## Deliberately Not Tested

| What | Why |
| --- | --- |

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |

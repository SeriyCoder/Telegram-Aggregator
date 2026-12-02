# Test Plan — FUTURE-14 Неподдерживаемые типы сообщений и чатов

| Field | Value |
| --- | --- |
| item | FUTURE-14 |
| memo | `doc/work/active/FUTURE-14-memo.md` |
| created | 2026-12-02 |
| state | not-applicable |

## Why No New Tests (kind: research only)

Утверждённое memo `kind: research` предусматривает матрицу наблюдений и
рекомендаций в memo, этот план, при необходимости уточнение спецификации и
отдельное оформление согласованных расширений в бэклоге. Поведение продукта
и границы доступа не меняются; правок под `src/` и `tests/` нет. Вместо
новых тестов фиксируется результат существующего полного офлайн-набора.
Реальные экспорты и рабочая база для baseline не нужны.

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |
| 2026-12-02 | `.\.venv\Scripts\python.exe -B -m pytest -q` | Baseline: GREEN, 306 passed, 1 warning (52.71 s) | Полный существующий офлайн-набор; прежнее предупреждение Starlette о `httpx`. Реальные экспорты и рабочая база не использовались. |
| 2026-12-02 | Synthetic parser and persistence probe via `pylanceRunCodeSnippet`; temporary JSON and SQLite | GREEN | Existing fixtures: public/private channels accepted, linked discussion group accepted (2 posts, 4 skipped), ordinary group, personal chat and full-account export rejected. Synthetic message IDs `[1, 2, 5, 6]` saved and 3 skipped; entity text concatenation, caption-only persistence, omission of media/forward/reply fields and unsupported-type file rejection confirmed. In temporary SQLite, import counts `[1, 1, 0]`; changed text did not replace ID 50, later absence did not delete it, and new ID 51 persisted. First probe had a cleanup error due to an unclosed SQLite connection; rerun used `closing`, succeeded, and the exact leftover was removed. No user exports or working database were opened. |
| 2026-12-02 | Existing auth check in full suite: `test_every_content_route_requires_authentication` | GREEN | Unauthenticated requests to the feed and other content routes redirect to `/login` or `/setup`; no web behavior changed. |
| 2026-12-02 | Full research gate: `.\.venv\Scripts\python.exe -B -m pytest -q`; `.\.venv\Scripts\python.exe -B -m mypy src`; `.\.venv\Scripts\python.exe -B -m ruff check .`; `.\.venv\Scripts\python.exe -B -m ruff format --check .` | GREEN: 306 passed, 1 warning (32.29 s); mypy 36 files; Ruff clean; 113 files already formatted | Existing Starlette deprecation warning for `httpx`; bytecode generation disabled. |
| 2026-12-02 | Close gate: `.\.venv\Scripts\python.exe -B -m pytest -q`; `.\.venv\Scripts\python.exe -B -m mypy src`; `.\.venv\Scripts\python.exe -B -m ruff check .`; `.\.venv\Scripts\python.exe -B -m ruff format --check .` | GREEN: 306 passed, 1 warning (37.28 s); mypy 36 files; Ruff clean; 113 files already formatted | Полный повторный gate перед закрытием; единственное предупреждение — существующее Starlette deprecation warning для `httpx`. |

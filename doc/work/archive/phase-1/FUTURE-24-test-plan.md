# Test Plan — FUTURE-24 Фоновый импорт с достоверным индикатором прогресса

| Field | Value |
| --- | --- |
| item | FUTURE-24 |
| memo | `doc/work/archive/phase-1/FUTURE-24-memo.md` |
| created | 2026-12-02 |
| state | green |

## Why No New Tests (kind: research only)

Not applicable: FUTURE-24 changes application behavior, storage and protected web routes.

## Test Files

| Path | Runner | Covers |
| --- | --- | --- |
| `tests/unit/application/test_importing.py` | pytest | Byte-weighted progress, equal-sized files, cancellation between files, existing 50-file cap |
| `tests/integration/adapters/storage/test_database.py` | pytest | Migration from schema version 13 to 14 without losing posts |
| `tests/integration/adapters/storage/test_repository.py` | pytest | Aggregate job state survives repository recreation without storing file paths |
| `tests/integration/web/test_app.py` | pytest | Non-blocking start, prevention of overlapping jobs, safe status, empty inbox UI, restart recovery |
| `tests/integration/web/test_security.py` | pytest | Authentication for status and authentication/CSRF/Origin for cancellation |
| `tests/integration/test_entrypoint.py` | pytest | Existing local-only entrypoint and synchronous CLI import report contract |

## Happy Path

- Two candidate exports with significantly different sizes produce progress whose byte counts reflect each completed file, not equal file-count increments.
- Cancellation requested after the first completed file does not process the next file.
- A background start returns while its worker is still blocked; a second start does not create another worker.
- Aggregate job state round-trips through a new repository instance.
- A new app instance marks an unlocked running job interrupted but leaves it running while the import lock is held.
- A version-13 database migrates while preserving existing posts.
- The protected status response exposes aggregate state without paths or export text.
- The CLI `import-inbox` command continues to invoke the synchronous importer and print its concise report.

## Privacy and Credential Safety (mandatory when tests.instructions.md requires it)

| Check | Test name |
| --- | --- |
| Unauthenticated clients cannot access private content | `test_every_content_route_requires_authentication`, including `/sources/import-status`; `test_import_cancel_requires_authentication_csrf_and_loopback_origin` |
| Credentials/session material are absent from responses, exceptions and logs | `test_import_status_exposes_only_aggregate_data` and `test_import_worker_failure_hides_private_exception_details`; existing `test_failed_export_does_not_stop_later_files_or_leak_content` checks that private export text is not retained in the report |
| Session/configuration files are not web-served | `test_content_routes_do_not_serve_database_or_source_paths` |
| Simulated rate limits are respected without early retry or evasion | Not applicable: this item reads local exports and adds no Telegram request or retry behavior |
| Tests use no live network or real Telegram session | Existing network-denying test fixtures; all import inputs are synthetic local files |

## Edge And Degenerate Cases

| Case | Test name |
| --- | --- |
| Empty input | `test_sources_page_shows_fixed_inbox_and_import_action` verifies the empty-inbox message |
| Single element | `test_single_export_progress_reaches_total_bytes` |
| All values equal | `test_equal_size_exports_advance_byte_progress_evenly` |
| Maximum realistic size | Existing `test_import_inbox_processes_at_most_fifty_new_exports` |
| No feasible solution | `test_every_content_route_requires_authentication` and cancellation auth/CSRF/Origin rejection cases |

## Deliberately Not Tested

| What | Why |
| --- | --- |
| Progress estimates within one file | The approved design explicitly does not estimate it |
| Automatic resume after restart | The approved design requires an explicit user-triggered rescan |
| Live Telegram/API behavior | Out of scope; tests must remain offline |

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |
| 2026-12-02 | `.\.venv\Scripts\python.exe -m pytest -q tests/unit/application/test_importing.py tests/integration/adapters/storage/test_database.py tests/integration/adapters/storage/test_repository.py tests/integration/web/test_app.py tests/integration/web/test_security.py tests/integration/test_entrypoint.py` | 13 failed, 205 passed, 1 warning in 52.25s | All failures target missing FUTURE-24 behavior; no collection/syntax errors. Existing Starlette/httpx deprecation warning. |
| 2026-12-02 | `.\.venv\Scripts\python.exe -m pytest -q` | 413 passed, 1 warning in 102.85s | Полный suite зелёный; предупреждение Starlette/httpx прежнее. |
| 2026-12-02 | `.\.venv\Scripts\python.exe -m mypy src`; `.\.venv\Scripts\python.exe -m ruff check .`; `.\.venv\Scripts\python.exe -m ruff format --check .` | Все проверки зелёные | mypy: 41 файл; Ruff: без замечаний; форматирование: 133 файла. |
| 2026-12-02 | Браузерный smoke на `127.0.0.1:8765` | Не выполнен | Порт занят существующим процессом приложения; он оставлен без изменений, чтобы не использовать пользовательскую базу. |
| 2026-12-02 | Повторный gate `/4-close`: `pytest -q`, `mypy src`, `ruff check .`, `ruff format --check .` | Все проверки зелёные | 413 passed, 1 существующее предупреждение; mypy — 41 файл, Ruff — без замечаний, форматирование — 133 файла. |

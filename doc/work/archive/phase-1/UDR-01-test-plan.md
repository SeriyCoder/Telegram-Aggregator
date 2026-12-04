# Test Plan — UDR-01 Сворачиваемые напоминания об экспорте

| Field | Value |
| --- | --- |
| item | UDR-01 |
| memo | `doc/work/active/UDR-01-memo.md` |
| created | 2026-12-04 |
| state | green |

## Test Files

| Path | Runner | Covers |
| --- | --- | --- |
| `tests/integration/web/test_layout.py` | pytest | Напоминания закрыты изначально, заголовок и операции добавления/удаления доступны внутри disclosure, существующая запись и CSRF сохранены; импортные папки и импортированный источник остаются вне disclosure; сообщение об ошибке формы показывается в раскрытом блоке. |

## Happy Path

- Открыть аутентифицированную страницу источников: секция напоминаний свернута, заголовок доступен, формы и сохранённая запись остаются в DOM; папки импорта и источники вне секции.
- Для ошибки пустого названия проверить HTTP 400, раскрытие секции и видимость сообщения и CSRF защищённой формы.

## Privacy and Credential Safety (mandatory when tests.instructions.md requires it)

| Check | Test name |
| --- | --- |
| Unauthenticated clients cannot access private content | Existing `test_every_content_route_requires_authentication` covers `/sources`; no route or auth boundary changes. |
| Credentials/session material are absent from responses, exceptions and logs | Existing `test_login_setup_and_errors_do_not_echo_sentinel_secrets`; no credential/session values are added to the template. |
| Session/configuration files are not web-served | Existing `test_content_routes_do_not_serve_database_or_source_paths`; no static route or file path changes. |
| Simulated rate limits are respected without early retry or evasion | Inapplicable: this presentation-only change makes no Telegram request and does not change retry behavior. |
| Tests use no live network or real Telegram session | The page uses local test client and SQLite fixtures; no live network or Telegram session is used. |

## Edge And Degenerate Cases

| Case | Test name |
| --- | --- |
| Empty input | `test_export_reminder_validation_error_opens_the_reminder_section` submits an empty name and verifies actionable error state. |
| Single element | `test_export_reminders_are_preserved_inside_a_collapsed_accessible_section` verifies a single saved reminder. |
| All values equal | Inapplicable: no collection or comparison algorithm changes. |
| Maximum realistic size | Inapplicable: no list limit or processing capacity changes. |
| No feasible solution | Inapplicable: no new route or data-access outcome is introduced. |

## Deliberately Not Tested

| What | Why |
| --- | --- |
| Adding/deleting reminders through successful form submission | Routes and persistence are unchanged; existing `test_export_target_submission_rejects_empty_name` and `test_export_target_removal_preserves_imported_source_and_posts` cover route behavior. |
| Telegram API or scheduler behavior | Explicitly out of scope; no network or scheduler behavior changes. |

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |
| 2026-12-04 | `.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider tests/integration/web/test_layout.py -k export_reminder` | red | 2 failed, 22 deselected. Both failed as intended because the source template currently renders the reminder panel as `section`, with no native `details` disclosure or `open` error state; no syntax/tooling failures. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider tests/integration/web/test_layout.py -k export_reminder` | green | 2 passed, 22 deselected after implementation. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider` | green | 504 passed, 26 deselected. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -B -m mypy src`; `.\.venv\Scripts\python.exe -B -m ruff check --no-cache .`; `.\.venv\Scripts\python.exe -B -m ruff format --check --no-cache .` | green | Type check passed for 46 source files; Ruff checks passed; 157 files already formatted. |
| 2026-12-04 | Real browser, temporary synthetic database at 1280x900, 900x900 and 375x812 | green | Closed panel measured 1088x67, 853x67 and 336x67 px; no horizontal scrolling. Tab reaches summary; Enter opens and Space closes. A stale cached stylesheet required a cache-busting URL to measure the current CSS; follow-up UI-01 filed. |

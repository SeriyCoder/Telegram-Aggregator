# Test Plan — FUTURE-02 Локальное подключение и обновление выбранных каналов

| Field | Value |
| --- | --- |
| item | FUTURE-02 |
| memo | `doc/work/archive/phase-1/FUTURE-02-memo-deferred.md` |
| created | 2026-12-04 |
| state | red |

> Отложен 2026-12-04 решением пользователя. План сохраняет исходный RED
> результат и незакрытые FUTURE-02 контракты; он не является зелёным и не
> подтверждает готовность Telegram API.

## Why No New Tests (kind: research only)

Не применяется: memo имеет `kind: behaviour` и меняет Telegram-доступ,
хранение, планировщик, импорт и защищённый интерфейс.

## Test Files

| Path | Runner | Covers |
| --- | --- | --- |
| `tests/unit/adapters/telegram/test_client.py` | pytest | Вызовы через fake transport; только чтение и получение sponsored messages |
| `tests/unit/adapters/telegram/test_session.py` | pytest | Защищённое хранение session material, отсутствие plaintext-файлов и утечек |
| `tests/unit/application/test_sources.py` | pytest | Явный выбор только известных публичных включённых источников |
| `tests/unit/application/test_sync.py` | pytest | Лимит 500, курсоры, последовательность и точный FloodWait |
| `tests/unit/application/test_importing.py` | pytest | Совместимость с parser, JSON staging и повторный импорт без дубликатов |
| `tests/unit/application/test_jobs.py` | pytest | Telegram scheduler opt-in выключен по умолчанию |
| `tests/integration/adapters/storage/test_database.py` | pytest | Миграция 17 → 18 и сохранение данных |
| `tests/integration/adapters/storage/test_repository.py` | pytest | Отдельный список scheduler-источников и его сохранение |
| `tests/integration/test_entrypoint.py` | pytest | CLI не раскрывает секреты и остаётся fail-closed без opt-in |
| `tests/integration/web/test_security.py` | pytest | Аутентификация, CSRF, Origin и отсутствие секретов в ответах |
| `tests/integration/web/test_layout.py` | pytest | Доступные локальные controls на странице источников |

## Happy Path

- Fake transport выполняет login, resolve, fetch и чтение sponsored messages без сети.
- JSON, созданный для канала, читается существующим `parse_export`; импорт
  сохраняет публикации штатным путём и повторный запуск не создаёт дубликаты.
- При включённом opt-in обновляются только явно выбранные источники, строго
  последовательно; новые публикации проходят существующий импорт и цикл знаний.
- Sponsored messages не становятся сохранёнными публикациями или тегами.

## Privacy and Credential Safety (mandatory when tests.instructions.md requires it)

| Check | Test name |
| --- | --- |
| Unauthenticated clients cannot access private content | `test_telegram_refresh_requires_authentication_and_does_not_echo_credentials` |
| Credentials/session material are absent from responses, exceptions and logs | `test_backend_errors_never_expose_session_material`; `test_api_credential_backend_errors_never_expose_hash`; `test_telegram_refresh_requires_authentication_and_does_not_echo_credentials`; `test_telegram_commands_fail_closed_without_exposing_secrets` |
| Session/configuration files are not web-served | `test_session_uses_secure_backend_without_plaintext_files`; `test_content_routes_do_not_serve_database_or_source_paths` |
| Simulated rate limits are respected without early retry or evasion | `test_flood_wait_survives_restart_and_forbids_early_requests`; `test_failure_to_persist_flood_wait_does_not_retry`; `test_unavailable_cooldown_storage_prevents_network_requests` |
| Tests use no live network or real Telegram session | `prevent_network` autouse fixture in `tests/conftest.py`; Telegram adapter tests use fake transport |

## Edge And Degenerate Cases

| Case | Test name |
| --- | --- |
| Empty input | `test_empty_history_saves_no_posts`; empty selected-source list remains rejected by `test_empty_selection_is_refused_instead_of_processing_all` |
| Single element | `test_backfill_and_new_posts_both_progress_with_single_message_limit` |
| All values equal | Not applicable: this item does not rank or aggregate equal-valued inputs |
| Maximum realistic size | `test_initial_sync_respects_500_limit_and_starts_with_latest` and `test_overdelivering_history_adapter_cannot_exceed_run_limit` |
| No feasible solution | `test_private_channels_and_groups_are_rejected`; `test_telegram_refresh_requires_authentication_and_does_not_echo_credentials`; active FloodWait blocks requests |

## Deliberately Not Tested

| What | Why |
| --- | --- |
| Live Telegram login, API credentials, sponsored-message delivery or real FloodWait | Tests must be offline and cannot use a real session |
| Telegram legal interpretation or production API ID/title approval | These are human/platform decisions, not runtime behavior |
| Scheduler timing against Windows Task Scheduler | Unit and integration tests verify persisted opt-in and runner behavior without launching OS jobs |

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |
| 2026-12-04 | `.\.venv\Scripts\python.exe -m pytest tests/unit/adapters/telegram/test_client.py tests/unit/adapters/telegram/test_session.py tests/unit/application/test_sources.py tests/unit/application/test_sync.py tests/unit/application/test_importing.py tests/unit/application/test_jobs.py tests/integration/adapters/storage/test_database.py tests/integration/adapters/storage/test_repository.py tests/integration/test_entrypoint.py tests/integration/web/test_security.py tests/integration/web/test_layout.py` | RED: 26 failed, 226 passed, 1 warning | Все падения соответствуют отсутствующей FUTURE-02 функциональности: fake transport/API credential store/выбор источников/serializer, схема 18 и Telegram scheduler поля, refresh endpoint и UI. Один `StarletteDeprecationWarning` не связан с падениями. Системный Python не содержит pytest; использована существующая `.venv`. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -m ruff check <10 changed Python files>; .\.venv\Scripts\python.exe -m ruff format --check <10 changed Python files>` | passed | Проверены новые тесты и минимальная serializer-заглушка без поведения. |
| 2026-12-04 | — | BLOCKED | В начале `/3-implement` проверка установленного Telethon 1.45.0 показала отсутствие TL-определений для обязательных sponsored-message запросов и типов ответа. Реализация остановлена до изменения исходников, чтобы не снимать fail-closed защиту частично; RED-набор из `/2-tests` остаётся актуальным. |

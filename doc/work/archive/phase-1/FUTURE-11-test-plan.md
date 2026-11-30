# Test Plan — FUTURE-11 Хештеги как локальный источник назначений

| Field | Value |
| --- | --- |
| item | FUTURE-11 |
| memo | `doc/work/archive/phase-1/FUTURE-11-memo.md` |
| created | 2026-11-30 |
| state | green |

## Test Files

| Path | Runner | Covers |
| --- | --- | --- |
| `tests/unit/domain/test_tagging.py` | pytest | Unicode-хештеги, границы слова, длина 1–64, URL fragments и независимая причина `hashtag` |
| `tests/unit/adapters/tagging/test_local_engine.py` | pytest | Исключение `t.me/` link-only постов из предложений и контекстных назначений |
| `tests/unit/application/test_importing.py` | pytest | Назначение хештегов при обычном и пакетном импорте, текст поста остаётся исходным |
| `tests/unit/application/test_hashtag_backfill.py` | pytest | Backfill выбранных источников, независимость ошибок и отсутствие текста в результате |
| `tests/integration/adapters/storage/test_database.py` | pytest | Миграция схемы 8 → 9 с сохранением постов, старых причин, блокировок и ссылочной целостности |
| `tests/integration/adapters/storage/test_repository.py` | pytest | Разрешение alias, дедупликация, цвет, независимые причины, блокировка, атомарность и batch 500 |
| `tests/integration/test_entrypoint.py` | pytest | CLI import сохраняет хештеги, не выводя текст или названия хештегов |
| `tests/integration/web/test_app.py` | pytest | Явный backfill выбранного источника и слияние причин |
| `tests/integration/web/test_security.py` | pytest | Аутентификация, CSRF/Origin и отсутствие приватного текста в ответах |

## Happy Path

- Новые посты обычного и пакетного импорта получают `hashtag`-назначения; повторные вхождения и повторный импорт не создают дубликатов.
- Старый корпус обрабатывается только после явного выбора источника. Успешные источники и ошибки перечисляются раздельно со счётчиками новых тегов и назначений.
- Имя без `#` и его alias повторно используют существующий тег, не меняя имя, цвет или алиасы; несколько причин одного тега видны как один эффективный тег.
- Удаление и блокировка причины `hashtag` сохраняют другие причины; снятие блокировки восстанавливает назначение, если хештег остаётся в тексте.
- После миграции схемы сохраняются посты, FTS, назначения, блокировки и индексы.

## Privacy and Credential Safety (mandatory when tests.instructions.md requires it)

| Check | Test name |
| --- | --- |
| Unauthenticated clients cannot access private content | `test_every_content_route_requires_authentication`; `test_hashtag_backfill_requires_authentication` (backfill and block/unblock POSTs) |
| Credentials/session material are absent from responses, exceptions and logs | `test_import_commands_do_not_print_extracted_hashtags`; `test_backfill_reports_source_failure_without_stopping_other_sources`; `test_hashtag_backfill_requires_csrf_and_loopback_origin_without_echoing_content`; существующие redaction-тесты |
| Session/configuration files are not web-served | `test_content_routes_do_not_serve_database_or_source_paths` |
| Simulated rate limits are respected without early retry or evasion | Не применимо: FUTURE-11 не меняет Telegram-запросы, rate-limit или retry |
| Tests use no live network or real Telegram session | `prevent_network` в `tests/conftest.py`; импортные тесты используют локальные фикстуры |

## Edge And Degenerate Cases

| Case | Test name |
| --- | --- |
| Empty input | `test_hashtag_extraction_ignores_empty_and_invalid_tokens` |
| Single element | `test_channel_import_assigns_hashtags_without_changing_post_text` |
| All values equal | `test_import_reuses_alias_and_deduplicates_casefolded_hashtags` |
| Maximum realistic size | `test_import_processes_the_maximum_collection_batch_without_losing_posts` (500 синтетических постов) |
| No feasible solution | `test_t_me_link_only_posts_are_excluded_from_tagging`; `test_backfill_reports_source_failure_without_stopping_other_sources` |
| Atomic source failure | `test_backfill_rolls_back_all_changes_for_a_failed_source` |
| Deleted/recreated tag remains blocked | `test_hashtag_blocks_survive_tag_deletion_and_recreation` |

Дополнительно проверяются 64/65 символов, Unicode, недопустимые границы,
хештег внутри URL, сохранение существующего цвета, откат при ошибке
назначения, независимость ручной/правиловой/контекстной причин и блокировка
хештега с обратным восстановлением.

## Deliberately Not Tested

| What | Why |
| --- | --- |
| Telegram API, сеть и реальные экспортные учётные данные | Прямой доступ заблокирован; тесты используют синтетические локальные данные |
| Планировщик, фоновые задачи и новые типы импорта | Вне scope FUTURE-11 |
| Семантическое качество, AI или контекстная уверенность | Хештег — буквальный сигнал; эти механики не меняются |

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |
| 2026-11-30 | `.venv\Scripts\python.exe -m pytest -q --tb=no tests\unit\domain\test_tagging.py tests\unit\adapters\tagging\test_local_engine.py tests\unit\application\test_importing.py tests\unit\application\test_hashtag_backfill.py tests\integration\adapters\storage\test_database.py tests\integration\adapters\storage\test_repository.py tests\integration\test_entrypoint.py tests\integration\web\test_app.py tests\integration\web\test_security.py` | RED: 14 failed, 136 passed, 1 warning | Сборка прошла без collection/syntax errors. Новые падения относятся к отсутствующей реализации FUTURE-11: распознавание/origin, link-only, импорт/backfill, schema 9, alias/dedup/blocks/atomic batch и защищённый web action. Предупреждение — существующая deprecation Starlette о `httpx`. |
| 2026-11-30 | `.venv\Scripts\python.exe -m pytest -q tests\integration\adapters\storage\test_database.py::test_version_seven_database_migrates_import_journal_without_losing_posts tests\integration\adapters\storage\test_repository.py::test_context_apply_is_idempotent_and_block_preserves_manual_origin` | 2 passed | До реализации подтверждены существующее ожидание версии 8 и работа контекстной блокировки. Внимание: RED-прогон не выявил неверных предусловий в двух новых тестах и устаревших проверок версии; исправление требуется до GREEN. |
| 2026-11-30 | `.venv\Scripts\python.exe -m pytest -q --tb=short` | RED: 19 failed, 253 passed, 1 warning | Полный набор после исправления двух fixtures и пяти прежних проверок версии схемы. Все падения вызваны отсутствующими возможностями FUTURE-11 или схемой 8 вместо 9; сборочных ошибок нет. В fixture схемы 8 исходные назначения и блокировка отдельно проверены до миграции. |
| 2026-11-30 | `.venv\Scripts\python.exe -m ruff check tests\integration\adapters\storage\test_database.py tests\integration\adapters\storage\test_repository.py` | PASS | Исправленные тестовые файлы. |
| 2026-11-30 | `.venv\Scripts\python.exe -m ruff format --check tests\integration\adapters\storage\test_database.py tests\integration\adapters\storage\test_repository.py` | PASS | Исправленные тестовые файлы. |
| 2026-11-30 | `.venv\Scripts\python.exe -m ruff check tests\unit\domain\test_tagging.py tests\unit\adapters\tagging\test_local_engine.py tests\unit\application\test_importing.py tests\unit\application\test_hashtag_backfill.py tests\integration\adapters\storage\test_database.py tests\integration\adapters\storage\test_repository.py tests\integration\test_entrypoint.py tests\integration\web\test_app.py tests\integration\web\test_security.py` | PASS | Проверены только тестовые файлы FUTURE-11. |
| 2026-11-30 | `.venv\Scripts\python.exe -m ruff format --check tests\unit\domain\test_tagging.py tests\unit\adapters\tagging\test_local_engine.py tests\unit\application\test_importing.py tests\unit\application\test_hashtag_backfill.py tests\integration\adapters\storage\test_database.py tests\integration\adapters\storage\test_repository.py tests\integration\test_entrypoint.py tests\integration\web\test_app.py tests\integration\web\test_security.py` | PASS | Все тестовые файлы отформатированы. |
| 2026-11-30 | `.venv\Scripts\python.exe -m pytest -q tests\integration\adapters\storage\test_repository.py::test_backfill_rolls_back_all_changes_for_a_failed_source tests\integration\adapters\storage\test_repository.py::test_hashtag_blocks_survive_tag_deletion_and_recreation tests\integration\adapters\storage\test_repository.py::test_blocking_hashtag_preserves_other_origins_and_can_be_reversed tests\integration\web\test_app.py::test_selected_hashtag_backfill_adds_a_separate_assignment_reason tests\integration\web\test_security.py::test_hashtag_backfill_requires_authentication` | PASS: 5 passed, 1 warning | Проверены rollback на источнике, устойчивые блокировки, redirect-отчёт/выбор источника и auth новых действий. |
| 2026-11-30 | `.venv\Scripts\python.exe -m mypy src` | PASS | Проверены 36 source files. |
| 2026-11-30 | `.venv\Scripts\python.exe -m ruff check .` | PASS | Полная проверка lint. |
| 2026-11-30 | `.venv\Scripts\python.exe -m ruff format --check .` | PASS | Все 104 Python-файла отформатированы. |
| 2026-11-30 | `.venv\Scripts\python.exe -m pytest -q --tb=short` | PASS: 274 passed, 1 warning | Полный офлайн-набор; осталось существующее предупреждение Starlette/httpx. |
| 2026-11-30 | Локальный GUI smoke на disposable data: setup, импорт синтетического экспорта, backfill, блокировка и восстановление | PASS | Выбор источника сохранился; повторный backfill показал 0 новых тегов/назначений; хештег появился после снятия блокировки. На viewport 1280×900, 900×900 и 375×812 горизонтальной прокрутки не было; справка открывается Enter, её блок не переполнял ширину. |
| 2026-11-30 | `.venv\Scripts\python.exe -m pytest -q --tb=short` | PASS: 274 passed, 1 warning | Повторный полный close-gate; предупреждение Starlette/httpx остаётся прежним. |
| 2026-11-30 | `.venv\Scripts\mypy.exe src` | PASS | Повторный close-gate: 36 source files. |
| 2026-11-30 | `.venv\Scripts\ruff.exe check .` | PASS | Повторный полный lint close-gate. |
| 2026-11-30 | `.venv\Scripts\ruff.exe format --check .` | PASS | Повторный полный format close-gate: 104 файла. |

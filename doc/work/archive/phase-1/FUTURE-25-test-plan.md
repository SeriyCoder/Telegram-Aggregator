# Test Plan — FUTURE-25 Иерархический каталог тегов и локальная классификация

| Field | Value |
| --- | --- |
| item | FUTURE-25 |
| memo | `doc/work/archive/phase-1/FUTURE-25-memo.md` |
| created | 2026-12-02 |
| state | green |

## Why No New Tests (kind: research only)

Не применяется: memo имеет `kind: behaviour`; добавляются схема, хранилище,
локальная классификация и защищённые web-действия.

## Test Files

| Path | Runner | Covers |
| --- | --- | --- |
| `tests/unit/domain/test_tagging.py` | pytest | Взвешенные уникальные маркеры, границы слов и пустой результат |
| `tests/unit/application/test_tag_import.py` | pytest | Импорт утверждённых CSV, структура 9/26/64/897 и отказ при нарушении связей |
| `tests/integration/adapters/storage/test_database.py` | pytest | Миграции до версии 17 без потери данных и пустая до подтверждения таксономия |
| `tests/integration/adapters/storage/test_repository.py` | pytest | Повторное применение дерева и словаря без дубликатов/потери существующих provenance; блокировки preview/apply |
| `tests/integration/web/test_app.py` | pytest | Preview/apply, отсутствие назначений до подтверждения, выбор уровней в UI |
| `tests/integration/web/test_security.py` | pytest | Аутентификация, CSRF/Origin, отсутствие утечки содержимого и локальные файлы |
| `tests/integration/web/test_layout.py` | pytest | Доступные элементы иерархического выбора на странице тегов |

## Happy Path

- Парсер принимает пакетные CSV, даёт 9 областей, 26 подразделов, 64 тега и
  897 правил; preview показывает дерево, а применение сохраняет его.
- Словарь начисляет вес один раз на маркер с учётом `whole_word` /
  `word_start`; preview выбранных источников не меняет назначения, явное
  применение добавляет только dictionary provenance.
- Повторная установка тех же ресурсов идемпотентна; существующие теги,
  aliases, назначения и блокировки остаются целыми.
- Уровни 1 и 2 в ленте раскрываются в листовые теги, назначение возможно
  только конечным тегом.

## Privacy and Credential Safety (mandatory when tests.instructions.md requires it)

| Check | Test name |
| --- | --- |
| Unauthenticated clients cannot access private content | `test_taxonomy_and_dictionary_actions_require_authentication` |
| Credentials/session material are absent from responses, exceptions and logs | Существующие `test_login_setup_and_errors_do_not_echo_sentinel_secrets` и `test_import_worker_failure_hides_private_exception_details`; новые маршруты не принимают Telegram session/credentials |
| Session/configuration files are not web-served | `test_content_routes_do_not_serve_database_or_source_paths`, дополненный проверкой CSV-ресурсов в `/static/` |
| Simulated rate limits are respected without early retry or evasion | Не применимо: FUTURE-25 не выполняет запросы к Telegram, не меняет retry или rate-limit код |
| Tests use no live network or real Telegram session | Обязательная autouse-фикстура `prevent_network` в `tests/conftest.py`; новые тесты используют временную SQLite и синтетические данные |

## Edge And Degenerate Cases

| Case | Test name |
| --- | --- |
| Empty input | `test_dictionary_scoring_returns_no_matches_for_empty_text` |
| Single element | `test_dictionary_scoring_counts_one_boundary_checked_marker` |
| All values equal | `test_dictionary_scoring_orders_equal_scores_deterministically` |
| Maximum realistic size | `test_bundled_taxonomy_csv_has_expected_shape_and_rule_count` проверяет весь набор из 897 правил |
| No feasible solution | `test_taxonomy_csv_rejects_keyword_for_unknown_tag` и пустой текст без совпадений |
| Блокировка после preview | `test_dictionary_preview_and_apply_respect_tag_blocks` — свежая блокировка не допускает назначения при apply, а существующие блокировки исключаются из следующего preview |

## Deliberately Not Tested

| What | Why |
| --- | --- |
| Точность словаря как семантической классификации | Детерминированные unit-тесты доказывают механику и границы, но не точность на живых новостях; до scheduler требуется ручная проверка preview |
| Автоматический запуск по расписанию или после импорта | Явно исключён из FUTURE-25; результат должен применяться только после ручного подтверждения |
| IAB/IPTC-кроссволк | В эту работу входит только однозначное сопоставление; полный внешний словарь не импортируется |

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |
| 2026-12-02 | `.\.venv\Scripts\python.exe -m pytest tests/unit/domain/test_tagging.py tests/unit/application/test_tag_import.py tests/integration/adapters/storage/test_database.py::test_version_sixteen_migrates_taxonomy_without_losing_existing_state tests/integration/adapters/storage/test_repository.py::test_taxonomy_application_is_idempotent_and_preserves_user_assignment tests/integration/web/test_app.py::test_taxonomy_preview_is_read_only_until_explicit_apply tests/integration/web/test_app.py::test_dictionary_preview_does_not_create_assignments_before_confirmation tests/integration/web/test_app.py::test_import_worker_failure_hides_private_exception_details tests/integration/web/test_security.py::test_taxonomy_and_dictionary_actions_require_authentication tests/integration/web/test_security.py::test_dictionary_apply_requires_csrf_and_loopback_origin tests/integration/web/test_security.py::test_content_routes_do_not_serve_database_or_source_paths tests/integration/web/test_security.py::test_login_setup_and_errors_do_not_echo_sentinel_secrets tests/integration/web/test_layout.py::test_tags_page_exposes_accessible_three_level_taxonomy_controls -q` | RED: 12 failed, 11 passed, 1 warning | Все 12 новых проверок падают только на отсутствующих контрактах FUTURE-25: модели/парсер, миграция 0017, репозиторий, POST-маршруты и элементы иерархии. Защитные проверки и прежние тесты прошли; ошибок синтаксиса/среды нет. |
| 2026-12-02 | `.\.venv\Scripts\python.exe -m ruff check` и `.\.venv\Scripts\python.exe -m ruff format --check` для всех семи изменённых тестовых файлов | PASS | Lint и форматирование проходят. |
| 2026-12-02 | `.\.venv\Scripts\python.exe -m pytest tests\integration\adapters\storage\test_database.py -q` | PASS: 20 passed | Подтверждены миграции и обновлённые ожидания версии 17; старый тест строит исходную БД миграциями только до версии 11. |
| 2026-12-02 | `.\.venv\Scripts\python.exe -m pytest -q` (первый полный прогон после реализации) | FAIL: 480 passed, 12 failed | Обнаружены устаревшие ожидания версии 16 и тест, который понижал `user_version` уже полностью обновлённой БД; оба источника исправлены без ослабления проверок. |
| 2026-12-02 | `.\.venv\Scripts\python.exe -m pytest tests\integration\adapters\storage\test_repository.py::test_dictionary_preview_and_apply_respect_tag_blocks -q` | PASS: 1 passed | Проверены ручные блокировки, подавление тега из ленты, блок после preview и успешное применение незаблокированного результата. |
| 2026-12-02 | `.\.venv\Scripts\python.exe -m pytest -q` | PASS: 493 passed, 1 warning | Полный офлайн-suite. Единственное предупреждение — существующее Starlette/httpx deprecation warning. |
| 2026-12-02 | `.\.venv\Scripts\python.exe -m mypy src` | PASS | `Success: no issues found in 45 source files`. |
| 2026-12-02 | `.\.venv\Scripts\python.exe -m ruff check .` | PASS | Все проверки Ruff пройдены. |
| 2026-12-02 | `.\.venv\Scripts\python.exe -m ruff format --check .` | PASS | 144 файла уже отформатированы. |
| 2026-12-02 | `/4-close`: `.\.venv\Scripts\python.exe -m pytest -q` | PASS: 493 passed, 1 warning | Повторный полный suite перед закрытием; существующее предупреждение Starlette/httpx. |
| 2026-12-02 | `/4-close`: `.\.venv\Scripts\python.exe -m mypy src` | PASS | Повторная проверка типов: 45 source files, без замечаний. |
| 2026-12-02 | `/4-close`: `.\.venv\Scripts\python.exe -m ruff check .` и `.\.venv\Scripts\python.exe -m ruff format --check .` | PASS | Повторные lint и format gates прошли. |
| 2026-12-02 | `/4-close`: ручная статистическая оценка preview на данных пользователя | НЕ ПРОВОДИЛАСЬ | По решению пользователя от 2026-12-02 закрываем без статистического замера; качество и ложные срабатывания будут корректироваться по мере использования. Точность не подтверждена. |

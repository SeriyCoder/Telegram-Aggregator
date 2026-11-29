# План тестирования — FUTURE-12 Папка входящих экспортов Telegram Desktop

| Поле | Значение |
| --- | --- |
| item | FUTURE-12 |
| memo | `doc/work/archive/phase-1/FUTURE-12-memo.md` |
| created | 2026-11-29 |
| state | green |

## Test Files

| Path | Runner | Covers |
| --- | --- | --- |
| `tests/unit/adapters/telegram_export/test_inbox.py` | pytest | Допустимые файлы, глубина поиска, границы папки и SHA-256 |
| `tests/unit/application/test_importing.py` | pytest | Перекрывающиеся периоды, повторный hash, ошибка одного файла, отключённый источник и лимит 50 |
| `tests/integration/adapters/storage/test_database.py` | pytest | Миграция 7 → 8 и сохранение существующих постов |
| `tests/integration/adapters/storage/test_repository.py` | pytest | Уникальность журнала и атомарность журнала с публикациями |
| `tests/integration/test_entrypoint.py` | pytest | Команда `import-inbox`, повторный запуск и безопасный вывод |
| `tests/integration/web/test_app.py` | pytest | Папка импорта на защищённой странице и POST/redirect |
| `tests/integration/web/test_security.py` | pytest | Auth, CSRF/Origin и отсутствие утечки путей/содержимого |
| `tests/unit/config/test_settings.py` | pytest | `inbox_dir` находится внутри `data_dir` |

## Happy Path

- Несколько экспортов одного источника с пересекающимися ID добавляют только
  отсутствующие публикации; исходные версии остаются неизменными.
- Одинаковый hash повторно не разбирается и не создаёт повторную запись журнала.
- Неизвестный ранее экспорт записывает сообщения и hash атомарно.
- CLI и GUI вызывают один use case; GUI возвращает redirect на страницу
  источников, а страница показывает фиксированный путь и безопасные счётчики.
- Лимит относится к 50 новым hash за один запуск; уже зарегистрированные
  экспорты его не расходуют, остаток остаётся для следующего запуска.

## Privacy and Credential Safety

| Check | Test name |
| --- | --- |
| Unauthenticated clients cannot access private content | `test_import_inbox_route_requires_authentication` |
| Credentials/session material are absent from responses, exceptions and logs | `test_import_inbox_error_does_not_echo_file_name_path_or_json_content` |
| Session/configuration files are not web-served | `test_content_routes_do_not_serve_database_or_source_paths` |
| Simulated rate limits are respected without early retry or evasion | Не применимо: команда не обращается к Telegram/API и не выполняет сетевые повторы |
| Tests use no live network or real Telegram session | `prevent_network` autouse fixture; синтетические JSON и временные каталоги |

## Edge And Degenerate Cases

| Case | Test name |
| --- | --- |
| Empty input | `test_empty_inbox_reports_no_work` |
| Single element | `test_one_export_is_imported_and_journaled` |
| All values equal | `test_duplicate_export_hash_is_processed_once` |
| Maximum realistic size | `test_import_inbox_processes_at_most_fifty_new_exports` |
| No feasible solution | `test_disabled_source_is_not_imported_or_journaled`; `test_inbox_candidates_reject_symlinks_and_escaped_paths` |

## Deliberately Not Tested

| What | Why |
| --- | --- |
| Telegram Desktop export creation | Вне приложения; тесты используют синтетические файлы и имеющиеся безопасные fixtures |
| Автоматическое расписание | FUTURE-06 |
| Импорт медиа без текстовой подписи | Существующее поведение парсера не меняется |
| Телефонный или удалённый доступ | Вне утверждённого desktop scope |

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |
| 2026-11-29 | `.\.venv\Scripts\python.exe -m pytest` | RED: 20 failed, 222 passed, 1 warning | Все 222 существующих проверки прошли. Новые проверки красные на отсутствующих функциях FUTURE-12: inbox adapter/use case, schema/repository journal, settings, CLI и защищённые web route. Syntax/collection/tooling failures отсутствуют. |
| 2026-11-29 | `.\.venv\Scripts\python.exe -m pytest` | GREEN: 242 passed, 1 warning | Четыре существующие проверки миграций ожидали схему 7; ожидание обновлено до схемы 8, добавленной FUTURE-12. |
| 2026-11-29 | `.\.venv\Scripts\python.exe -m mypy src` | GREEN | Проверены 36 файлов исходного кода. |
| 2026-11-29 | `.\.venv\Scripts\python.exe -m ruff check .` | GREEN | Ошибок lint нет. |
| 2026-11-29 | `.\.venv\Scripts\python.exe -m ruff format --check .` | GREEN | Все 103 файла отформатированы. |

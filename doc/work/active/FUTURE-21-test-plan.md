# Test Plan — FUTURE-21 Дополнительные папки импорта

| Field | Value |
| --- | --- |
| item | FUTURE-21 |
| memo | `doc/work/active/FUTURE-21-memo.md` |
| created | 2026-12-02 |
| state | green |

## Test Files

| Path | Runner | Covers |
| --- | --- | --- |
| `tests/unit/config/test_import_paths.py` | pytest | Абсолютный существующий каталог; отказ для пустого, относительного, UNC, device-пути, корня диска, файла, отсутствующей папки и ссылки; ключ без учёта регистра; ввод не отражается в ошибке |
| `tests/unit/adapters/telegram_export/test_inbox.py` | pytest | Обход дополнительной папки до трёх уровней, пропуск ссылок, стабильный порядок, отсутствующая папка |
| `tests/unit/application/test_importing.py` | pytest | Независимый импорт вложенных экспортов, пересекающиеся корни, общий лимит 50, недоступная папка без раскрытия пути, исходные файлы не меняются |
| `tests/integration/adapters/storage/test_database.py` | pytest | Миграция 0012 (версия 12) сохраняет данные и добавляет таблицу |
| `tests/integration/adapters/storage/test_repository.py` | pytest | Сохранение списка между экземплярами, отказ для дубля, удаление только пути |
| `tests/integration/web/test_app.py` | pytest | Разделы страницы, добавление и сохранение пути без импорта, общий запуск импортирует вложенные экспорты, удаление пути сохраняет источники, отказ без отражения ввода |
| `tests/integration/web/test_security.py` | pytest | Auth, CSRF и Origin для добавления и удаления пути |
| `tests/integration/test_entrypoint.py` | pytest | `import-inbox` учитывает сохранённые папки и не печатает пути |

## Happy Path

- Добавить папку с несколькими каналами во вложенных каталогах; добавление
  ничего не импортирует; «Проверить все папки» импортирует каждый экспорт.
- Повторный запуск не читает уже обработанные файлы (SHA-256).
- Убрать папку из списка: источники, публикации, журнал и файлы сохраняются.

## Privacy and Credential Safety (mandatory when tests.instructions.md requires it)

| Check | Test name |
| --- | --- |
| Unauthenticated clients cannot access private content | `test_import_directory_routes_require_authentication` |
| Credentials/session material are absent from responses, exceptions and logs | `test_invalid_or_duplicate_import_folder_is_rejected_without_echo`, `test_unsafe_or_relative_paths_are_rejected_without_echo`, `test_import_inbox_command_uses_registered_folders_without_printing_paths` |
| Session/configuration paths are not web-served | Существующий `test_content_routes_do_not_serve_database_or_source_paths`; новых file-serving маршрутов нет |
| Simulated rate limits are respected without early retry or evasion | Не применимо: Telegram не используется |
| Tests use no live network or real Telegram session | Autouse fixture `prevent_network`; синтетические экспорты во временных каталогах; UNC-пути отклоняются до обращения к файловой системе |

## Edge And Degenerate Cases

| Case | Test name |
| --- | --- |
| Empty input | `test_unsafe_or_relative_paths_are_rejected_without_echo[]` |
| Single element | `test_added_import_folder_persists_and_imports_nested_exports` |
| All values equal | `test_overlapping_extra_folders_process_each_file_once` (одна папка трижды и вложенная) |
| Maximum realistic size | `test_limit_of_fifty_is_shared_by_inbox_and_extra_folders` (60 файлов в трёх корнях) |
| No feasible solution | `test_unavailable_extra_folder_is_reported_without_stopping_others`, `test_missing_directory_and_file_are_rejected` |

## Deliberately Not Tested

| What | Why |
| --- | --- |
| Подключённый сетевой диск (`GetDriveTypeW`) | Требует реального сетевого ресурса; UNC-пути проверены, проверка типа диска — защитная дополнительная мера |
| Реальные NTFS junction | Создание требует прав/окружения; поведение проверено через подмену `is_symlink` |
| Нативный диалог выбора папки | Вне scope |

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |
| 2026-12-02 | `& '.venv\Scripts\python.exe' -m pytest tests\unit\config\test_import_paths.py tests\unit\adapters\telegram_export\test_inbox.py tests\unit\application\test_importing.py tests\integration\adapters\storage\test_database.py tests\integration\adapters\storage\test_repository.py tests\integration\web\test_app.py tests\integration\web\test_security.py tests\integration\test_entrypoint.py -q --tb=line` | RED: 34 failed, 168 passed, 1 warning | Ожидаемые причины: нет модуля `config.import_paths`, функции `list_directory_candidates`, параметра `extra_dirs`, методов репозитория, схемы версии 12 и маршрутов `/sources/import-directories`. Ошибок сбора нет. |
| 2026-12-02 | `& '.venv\Scripts\python.exe' -m pytest -q` | GREEN: 373 passed, 1 warning | Предупреждение Starlette/httpx известно. |
| 2026-12-02 | `mypy src`; `ruff check .`; `ruff format --check .` | GREEN: 38 файлов без ошибок; Ruff чисто; 124 файла отформатированы | — |
| 2026-12-02 | Браузерный smoke на одноразовой базе в `%TEMP%`, 127.0.0.1:8765 | GREEN | Добавлена папка с двумя каналами во вложенных папках (глубина 2 и 3) — импортированы оба; относительный путь → 400 без отражения ввода; удаление источника FUTURE-22 работает; «Убрать из списка» сохранил оставшийся источник. 1280/900/375 px: горизонтальной прокрутки нет, форма 640/640/299 px, поле 45 px высотой, справка закрыта по умолчанию. База и сервер удалены. |

# Test Plan — UDR-15 Единый раздел импорта каналов

| Field | Value |
| --- | --- |
| item | UDR-15 (включает UDR-02–05 и UDR-16) |
| memo | `doc/work/active/UDR-15-memo.md` |
| created | 2026-12-04 |
| state | green |

## Test Files

| Path | Runner | Covers |
| --- | --- | --- |
| `tests/integration/web/test_layout.py` | pytest | Навигация, единое управление, подпись, раскрываемая инструкция и история с реальными счётчиками, ссылка из планировщика. |
| `tests/integration/web/test_app.py` | pytest | Безопасная ошибка папки, добавление и возврат на якоря управления и прогресса. |
| `tests/integration/web/test_security.py` | pytest | Неавторизованный доступ к новой странице запрещён. |

## Happy Path

- Аутентифицированный клиент открывает импорт, видит управление папками, запуск, отмену и прогресс; источники и планировщик ведут к единому разделу.
- Сохранённая история и одно общее пояснение доступны в закрытых disclosure.
- Добавление папки и действия импорта возвращают к соответствующему якорю.

## Privacy and Credential Safety

| Check | Test name |
| --- | --- |
| Неавторизованные клиенты не получают приватное содержимое | `test_udr15_import_page_requires_authentication`, существующие проверки защищённых POST и статуса импорта. |
| Учётные данные и сессия отсутствуют в ответах, исключениях и журналах | `test_login_setup_and_errors_do_not_echo_sentinel_secrets`; `test_udr15_folder_errors_and_actions_return_to_import_controls` проверяет, что ошибка не раскрывает введённый путь. |
| Файлы сессии и конфигурации не обслуживаются веб-сервером | `test_content_routes_do_not_serve_database_or_source_paths`; статические маршруты не меняются. |
| Rate limit соблюдается без обхода | Не относится: запросы Telegram и поведение повторов не меняются. |
| Нет внешней сети и реальной сессии Telegram | Offline TestClient и SQLite; существующие защитные фикстуры. Планировщик в новой проверке заменён поддельным адаптером. |

## Edge And Degenerate Cases

| Case | Test name |
| --- | --- |
| Пустой список | `test_udr15_import_page_concentrates_folder_and_import_controls`, `test_udr15_scheduler_links_to_the_single_folder_manager`. |
| Одна запись | `test_udr15_saved_import_history_is_collapsed_without_losing_counts`. |
| Все значения равны | Не относится: алгоритмы сравнения и дедупликации не меняются. |
| Максимальный реалистичный размер | Не относится: лимиты и механизм обработки не меняются; сохраняется существующий suite импорта. |
| Невозможное действие | `test_udr15_folder_errors_and_actions_return_to_import_controls`, `test_udr15_import_page_requires_authentication`. |

## Deliberately Not Tested

| What | Why |
| --- | --- |
| Реальная задача Windows и настоящий экспорт Telegram | Недопустимы побочные действия на устройстве пользователя; используются фиктивные данные и адаптеры. |
| Фильтрация публикаций до сохранения | Явно вне объёма. |

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |
| 2026-12-04 | `.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --tb=short` | red | 8 failed, 504 passed, 26 deselected. Новый GET возвращает 404; ссылки и управление ещё не перенесены; запуск и отмена возвращают на старый URL; ошибка показывает старую подпись. Ошибок синтаксиса и окружения нет. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider tests\integration\web\test_layout.py tests\integration\web\test_security.py tests\integration\web\test_app.py -k udr15` | green | 8 passed, 139 deselected. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --tb=short tests\integration\web` | green | 144 passed, 3 deselected. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --tb=short` | red, повтор green | Первый запуск: 511 passed, один прежний тест прервался из-за остановленного портала TestClient. Изолированно он прошёл; повторный полный запуск: 512 passed, 26 deselected. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -B -m mypy src`; `.\.venv\Scripts\python.exe -B -m ruff check --no-cache .`; `.\.venv\Scripts\python.exe -B -m ruff format --check --no-cache .` | green | Mypy: 46 файлов; Ruff: без замечаний, 160 файлов отформатированы. |
| 2026-12-04 | Браузер, изолированная база и поддельный планировщик | green | Панель 1088×535, 868×535, 336×934 px при 1280, 900 и 375 px; горизонтальной прокрутки нет. Общая инструкция и история открываются Enter и закрываются Space, при увеличении 200% переполнения нет. Реальный импорт синтетического JSON: 1/1 файл, 100%, переход в планировщик и обратно сохраняет прогресс; ошибка папки видима и не отражает путь. Для текущего CSS использован cache-busting; UI-01 уже записан. |
| 2026-12-04 | `/4-close`: полный pytest, mypy, Ruff lint и формат | green | 512 passed, 26 deselected; mypy 46 файлов, Ruff без замечаний, 160 файлов отформатированы. |

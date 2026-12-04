# Test Plan — FUTURE-27 Упрощённый экспорт выбранных каналов через Telegram Desktop

| Field | Value |
| --- | --- |
| item | FUTURE-27 |
| memo | `doc/work/active/FUTURE-27-memo.md` |
| created | 2026-12-04 |
| state | green |

## Why No New Tests (kind: research only)

Не применяется: FUTURE-27 имеет `kind: behaviour`; добавляются локальная
персистентность напоминаний и защищённые web-формы.

## Test Files

| Path | Runner | Covers |
| --- | --- | --- |
| `tests/integration/adapters/storage/test_database.py` | pytest | Миграция 17 → 18, новая таблица и сохранение существующих постов |
| `tests/integration/adapters/storage/test_repository.py` | pytest | Персистентность напоминаний отдельно от источников и безопасное удаление |
| `tests/integration/web/test_app.py` | pytest | Добавление напоминания, безопасный вывод и отсутствие импорта от одного напоминания |
| `tests/integration/web/test_security.py` | pytest | Auth, CSRF и Origin для новых маршрутов |
| `tests/integration/web/test_layout.py` | pytest | Доступные controls и инструкция экспорта на странице источников |

## Happy Path

- Добавленное напоминание сохраняется после повторного открытия Repository, но
  не становится источником или публикацией.
- Удаление напоминания не удаляет импортированный источник и его посты.
- Аутентифицированная страница показывает форму и ручную инструкцию; введённое
  пользователем имя выводится как текст, не как HTML.
- Импорт JSON продолжает работать через существующую кнопку и pipeline; API,
  Telegram Desktop UI и сетевые обращения не добавляются.

## Privacy and Credential Safety (mandatory when tests.instructions.md requires it)

| Check | Test name |
| --- | --- |
| Unauthenticated clients cannot access private content | `test_export_target_routes_require_authentication` |
| Credentials/session material are absent from responses, exceptions and logs | Not applicable: новые формы не принимают credentials/session material; существующие тесты безопасности остаются обязательными |
| Session/configuration files are not web-served | `test_content_routes_do_not_serve_database_or_source_paths` (существующая проверка; сессии и конфигурация не меняются) |
| Simulated rate limits are respected without early retry or evasion | Not applicable: FUTURE-27 не отправляет Telegram-запросы и не меняет rate-limit boundary |
| Tests use no live network or real Telegram session | `prevent_network` autouse fixture in `tests/conftest.py`; новые тесты используют локальную SQLite и TestClient |

## Edge And Degenerate Cases

| Case | Test name |
| --- | --- |
| Empty input | `test_export_target_submission_rejects_empty_name` |
| Single element | `test_export_targets_persist_separately_from_imported_sources` |
| All values equal | Not applicable: список не ранжирует и не агрегирует значения |
| Maximum realistic size | Not applicable: memo не задаёт лимит или ranking для списка; данные локально хранятся в SQLite |
| No feasible solution | `test_export_target_submission_rejects_empty_name`; `test_export_target_migration_preserves_existing_posts` |

## Deliberately Not Tested

| What | Why |
| --- | --- |
| Реальный Telegram Desktop export или управление его окнами | В FUTURE-27 экспорт остаётся ручным; автоматизация вынесена в FUTURE-28 |
| Telegram API, аккаунт, credentials, rate limits и сетевые ошибки | Прямого подключения к Telegram в этом пункте нет |
| Обработка нового формата экспорта | Используется существующий parser и уже покрытый import pipeline |
| Работа по расписанию или автоматическое наблюдение за файлами | Эти поведения явно вне scope |

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |
| 2026-12-04 | `.\.venv\Scripts\python.exe -m pytest tests/integration/adapters/storage/test_database.py tests/integration/adapters/storage/test_repository.py tests/integration/web/test_app.py tests/integration/web/test_security.py tests/integration/web/test_layout.py -k export_target` | RED: 8 failed, 215 deselected, 1 warning | Все 8 тестов падают по ожидаемым причинам отсутствующей функции: схема 18/таблица `export_targets`, методы Repository, защищённые маршруты и UI. Ошибок синтаксиса или инструментария нет. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -m ruff check <5 test files>; .\.venv\Scripts\python.exe -m ruff format --check <5 test files>` | passed | Проверены пять изменённых Python-файлов тестов. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -m pytest tests/unit/adapters/telegram/test_client.py tests/unit/adapters/telegram/test_session.py tests/unit/application/test_sources.py tests/unit/application/test_sync.py tests/unit/application/test_importing.py tests/unit/application/test_jobs.py tests/integration/adapters/storage/test_database.py tests/integration/adapters/storage/test_repository.py tests/integration/test_entrypoint.py tests/integration/web/test_security.py tests/integration/web/test_layout.py` | BLOCKED: 32 failed, 226 passed, 1 warning | 6 падений относятся к ожидаемому RED FUTURE-27; 26 — к не реализованным тестам отложенного FUTURE-02, которые всё ещё запускаются стандартным pytest. Полный suite gate для реализации FUTURE-27 пока не может стать зелёным без решения по сохранению этих тестов. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -m pytest --collect-only -q` | passed: 487 collected, 26 deselected | В полном наборе по умолчанию остаются все активные тесты; маркер исключает только тесты паузы. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -m pytest -m deferred --collect-only -q` | passed: 26 collected, 487 deselected | Все тесты FUTURE-02 доступны явным селектором. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -m pytest -q --tb=no` | RED: 8 failed, 479 passed, 26 deselected, 1 warning | Все 8 падений относятся к активным RED-тестам FUTURE-27; несвязанных падений отложенного FUTURE-02 больше нет. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -m pytest -m deferred -q --tb=no tests/unit/adapters/telegram/test_client.py tests/unit/adapters/telegram/test_session.py tests/unit/application/test_sources.py tests/unit/application/test_sync.py tests/unit/application/test_importing.py tests/unit/application/test_jobs.py tests/integration/adapters/storage/test_database.py tests/integration/adapters/storage/test_repository.py tests/integration/test_entrypoint.py tests/integration/web/test_security.py tests/integration/web/test_layout.py` | RED: 26 failed, 232 deselected, 1 warning | Явный запуск подтвердил, что сохранены все 26 красных тестов FUTURE-02; команды и ожидания соответствуют его архивному test plan. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -m ruff check <9 изменённых test files>; .\.venv\Scripts\python.exe -m ruff format --check <9 изменённых test files>` | passed | Проверены девять файлов с точечными маркерами. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -m pytest -q tests/integration/adapters/storage/test_database.py tests/integration/adapters/storage/test_repository.py tests/integration/web/test_app.py tests/integration/web/test_security.py tests/integration/web/test_layout.py -k export_target` | passed: 9 passed, 215 deselected, 1 warning | Все тесты миграции, хранения, форм, удаления, безопасности и списка источников FUTURE-27 прошли. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -m pytest -q` | passed: 488 passed, 26 deselected, 1 warning | Полный активный набор зелёный; все 26 тестов остаются доступными отдельным маркером FUTURE-02. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -m mypy src` | passed | `Success: no issues found in 46 source files`. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -m ruff check .`; `.\.venv\Scripts\python.exe -m ruff format --check .` | passed | 149 файлов проверены; lint ошибок и нарушений форматирования нет. |
| 2026-12-04 | Integrated browser smoke на `http://127.0.0.1:8765` | BLOCKED | Порт 8765 был занят неизвестным процессом; к нему не подключались. Изолированный сервер на 8766 открыл страницу настройки, но POST-проверку из осторожности не выполняли. При повторной проверке подтверждено: помимо точного Origin приложение принимает `Origin: null` при действительном CSRF. Временная база удалена. |
| 2026-12-04 | Edge + Playwright, `http://127.0.0.1:8765`, временные SQLite и профиль браузера | passed | Настройка, добавление и удаление напоминания и повторный вход прошли через реальные POST/redirect и CSRF; после выхода доступ к источникам закрыт. Браузер отправил `Origin: null`. Напоминание сохранилось после reload, вывод HTML экранирован, источник не создан. Инструкция открывается и закрывается клавишей Enter. При ширине 1280/900/375 px ширина панели 1088/868/351 px, высота инструкции в закрытом виде 24/24/48 px и в открытом — 160/184/424 px; горизонтальной прокрутки нет. Внешних запросов страницы не наблюдалось; временные база, профиль и инструмент удалены. |
| 2026-12-04 | `/4-close`: `.\.venv\Scripts\python.exe -m pytest -q` | passed: 488 passed, 26 deselected, 1 warning | Полный активный набор повторно прошёл; осталось одно предупреждение Starlette/httpx из установленного test client. |
| 2026-12-04 | `/4-close`: `.\.venv\Scripts\python.exe -m mypy src` | passed | `Success: no issues found in 46 source files`. |
| 2026-12-04 | `/4-close`: `.\.venv\Scripts\python.exe -m ruff check .`; `.\.venv\Scripts\python.exe -m ruff format --check .` | passed | Lint чистый; 149 файлов уже отформатированы. |

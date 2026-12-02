# Test Plan — FUTURE-15 Сборники публикаций и закрепление

| Field | Value |
| --- | --- |
| item | FUTURE-15 |
| memo | `doc/work/active/FUTURE-15-memo.md` |
| created | 2026-12-02 |
| state | green |

## Test Files

| Path | Runner | Covers |
| --- | --- | --- |
| `tests/unit/config/test_settings.py` | pytest | Лимит закреплений: default 10, границы 1 и 500, отказ для невалидных значений и отсутствие утечки синтетического секрета |
| `tests/unit/domain/test_filtering.py` | pytest | Сохранение списка источников и трёхсостояния закладки при валидации; отказ для неизвестного состояния |
| `tests/unit/web/test_forms.py` | pytest | Парсинг нескольких источников и трёхсостояния; перевод локального времени истечения закрепления в UTC |
| `tests/unit/application/test_collections.py` | pytest | Валидация ID обновления и отказ от пустого имени до обращения к storage |
| `tests/integration/adapters/storage/test_database.py` | pytest | Переход schema 10 → 11, новые таблицы и сохранность старых публикаций |
| `tests/integration/adapters/storage/test_repository.py` | pytest | Точный multi-source результат и OR-теги вместе с поиском/датой/избранным; сохранённый результат до и после ручного refresh; теги сборника, иерархия; лимит pin на источник и expiration |
| `tests/integration/web/test_app.py` | pytest | Авторизованное создание/обновление сборника, фильтр избранного и состояние формы после redirect |
| `tests/integration/web/test_security.py` | pytest | Auth для новых content routes, CSRF/Origin для создания и обновления, отсутствие выдачи приватного маркера при отказе |
| `tests/integration/web/test_layout.py` | pytest | Страницы сборников после входа и доступные справки, закрытые по умолчанию |

## Happy Path

- На синтетических источниках создать сохранённый сборник, вручную обновить
  его состав и проверить точные пары «источник + ID»; публикация, добавленная
  после refresh, появляется только после следующего нажатия кнопки.
- Проверить multi-source объединение вместе с пересечением поиска, дат и
  состояния избранного; несколько тегов остаются OR, результат проверяется
  до пагинации.
- Добавить тег сборника, убедиться, что он не появился в глобальном каталоге;
  после изменения состава сохранить назначение неактивным, а дочерний сборник
  ограничить текущими элементами родителя.
- Создать pin с лимитом на источник, проверить разрешённое и запрещённое
  закрепление, освобождение лимита истёкшим pin и независимость другого
  источника.
- Повторно открыть авторизованную страницу после redirect и проверить
  выбранные источники, закладку и сохранённые критерии.

## Privacy and Credential Safety

| Check | Test name |
| --- | --- |
| Unauthenticated clients cannot access private content | `test_every_content_route_requires_authentication` с `/collections` и `/collections/1`; POST создания без сессии проверяется отдельно |
| Credentials/session material are absent from responses, exceptions and captured logs | `test_pin_limit_configuration_errors_do_not_disclose_environment_secrets`; коллекционные формы не принимают credential/session-поля, существующие setup/login проверки остаются в suite |
| Session/configuration files are not web-served | Существующий `test_content_routes_do_not_serve_database_or_source_paths`; новые страницы не добавляют file-serving routes |
| Simulated rate limits are respected without early retry or evasion | Не применимо: FUTURE-15 не меняет Telegram adapter, запросы или retry |
| Tests use no live network or real Telegram session | Обеспечивает autouse fixture `prevent_network` из `tests/conftest.py`; данные — синтетические и SQLite временного каталога |

## Edge And Degenerate Cases

| Case | Test name |
| --- | --- |
| Empty input | `test_refreshing_a_collection_with_no_matches_saves_an_empty_snapshot` |
| Single element | `test_refreshing_collection_keeps_a_snapshot_until_explicit_refresh` |
| All values equal | `test_multi_source_query_combines_search_date_or_tags_and_bookmark_state` включает одинаковые ID, текст и время в разных источниках |
| Maximum realistic size | `test_pin_limit_accepts_configured_boundaries` проверяет 500; `test_query_accepts_the_maximum_page_size` проверяет размер страницы 500, без throughput-бенчмарка импорта |
| No feasible solution | `test_refreshing_a_collection_with_no_matches_saves_an_empty_snapshot`; unauthenticated GET/POST также должны быть отклонены |

## Deliberately Not Tested

| What | Why |
| --- | --- |
| Производительность импорта, Telegram rate-limit и scheduler | Не меняются; сетевые обращения и фоновые задачи исключены из scope |
| Точная пиксельная геометрия интерфейса | Проверяется отсутствие горизонтального переполнения в браузере на согласованных ширинах; отдельные размеры и визуальное сравнение не являются критерием |
| Независимые блокноты, экспорт и межблочный перенос | FUTURE-19/20, вне текущего scope |
| Максимальная пропускная способность для большого локального архива | Для FUTURE-15 нет утверждённого throughput-порога; проверяются лимиты контракта, а не неподтверждённая производительность |

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |
| 2026-12-02 | `& '.venv\Scripts\python.exe' -m pytest tests/unit/config/test_settings.py tests/unit/domain/test_filtering.py tests/unit/web/test_forms.py tests/unit/application/test_collections.py tests/integration/adapters/storage/test_database.py tests/integration/adapters/storage/test_repository.py tests/integration/web/test_app.py tests/integration/web/test_security.py tests/integration/web/test_layout.py --tb=short` | RED: 29 failed, 161 passed | Все падения — ожидаемые отсутствующие контракты FUTURE-15: настройка, валидация/фильтры, явное обновление сборника, срок pin, миграция и защищённые страницы. Синтаксических ошибок и ошибок инструментария нет; системный Python не содержал pytest, запуск выполнен в `.venv` без установки зависимостей. |
| 2026-12-02 | `& '.venv\Scripts\python.exe' -m pytest --tb=short` | GREEN: 335 passed, 1 warning | Полный suite зелёный. Осталось только предупреждение Starlette/httpx из тестового окружения. |
| 2026-12-02 | `& '.venv\Scripts\python.exe' -m mypy src`; `& '.venv\Scripts\python.exe' -m ruff check .`; `& '.venv\Scripts\python.exe' -m ruff format --check .` | GREEN | Mypy: 37 source files без ошибок; Ruff check прошёл; 117 файлов уже отформатированы. |
| 2026-12-02 | Реальный браузер, изолированный SQLite и синтетический экспорт; `/collections`, `/collections/1`, `/` при 1280×900, 900×900 и 375×812 | GREEN | Справки и редактор критериев (на странице сборника) раскрыты для измерения; на всех 9 измерениях горизонтального переполнения нет; ширина `main`: 1120, 885 и 360 px соответственно. После перезагрузки справка закрыта, Enter открывает её. Создание сборника и ручное обновление снимка проверены; временная база, сервер и smoke-скрипт удалены. |
| 2026-12-02 | `& '.venv\Scripts\python.exe' -m pytest --tb=short`; `& '.venv\Scripts\python.exe' -m mypy src`; `& '.venv\Scripts\python.exe' -m ruff check .`; `& '.venv\Scripts\python.exe' -m ruff format --check .` | GREEN: 335 passed, 1 warning; mypy, Ruff check и format check passed | Повторный обязательный gate перед закрытием. Mypy: 37 source files без ошибок; 117 файлов отформатированы; предупреждение Starlette/httpx не блокирует suite. |

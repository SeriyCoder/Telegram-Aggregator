# Test Plan — UDR-12 Не импортировать заново удалённый источник

| Field | Value |
| --- | --- |
| item | UDR-12 |
| memo | `doc/work/archive/phase-1/UDR-12-memo.md` |
| created | 2026-12-04 |
| state | green |

## Why No New Tests

Не применяется: UDR-12 меняет локальную схему хранения, удаление, пути импорта
и защищённый веб-интерфейс. Нужны реальные интеграционные проверки; полный
набор существующих тестов остаётся обязательным перед закрытием.

## Test Files

| Path | Runner | Covers |
| --- | --- | --- |
| `tests/integration/adapters/storage/test_database.py` | pytest | Миграция 18 → 19 сохраняет публикации, журнал импорта, планировщик и прежнее состояние фонового импорта |
| `tests/integration/adapters/storage/test_repository.py` | pytest | Исключение переживает удаление и повторное открытие базы; прежний повторный импорт работает только с явным отказом от исключения |
| `tests/integration/adapters/jobs/test_runner.py` | pytest | Цикл планировщика соблюдает постоянное исключение, продолжает другой источник и сохраняет безопасный счётчик |
| `tests/integration/web/test_app.py` | pytest | Удаление по умолчанию блокирует ID, подтверждение и список понятны, снятие не восстанавливает посты и не запускает импорт, ручная фоновая кнопка сохраняет счётчик |
| `tests/integration/web/test_security.py` | pytest | Защищённое снятие исключения требует сессию, CSRF и loopback Origin |
| `tests/integration/web/test_layout.py` | pytest | Строка исключения предоставляет отдельную кнопку снятия с уникальным доступным именем |
| `tests/integration/test_entrypoint.py` | pytest | Одиночный CLI отказывает для запрещённого ID; пакетный CLI показывает исключённые файлы отдельно от импорта и ошибок |
| `tests/unit/application/test_sources.py` | pytest | Существующая проверка пустого выбора удаления остаётся действительной |

## Happy Path

Синтетически импортировать источник A, подтвердить его удаление со стандартной
настройкой исключения, закрыть и вновь открыть SQLite. Старый экспорт и другая
версия экспорта с тем же Telegram ID пропускаются без записи источника,
публикаций или SHA-256; источник B из той же папки импортируется. Снять исключение защищённым отдельным действием и проверить, что сохранённая
база не меняется до следующего ручного импорта. Проверить одиночную и фоновую
ручную кнопку, цикл планировщика и строковый результат CLI.

## Privacy and Credential Safety

| Check | Test name |
| --- | --- |
| Unauthenticated clients cannot access private content | `test_import_exclusion_removal_requires_authentication_csrf_and_loopback_origin`; существующие `test_every_content_route_requires_authentication` и `test_content_routes_do_not_serve_database_or_source_paths` |
| Credentials/session material are absent from responses, exceptions and logs | Используются локальные синтетические названия/ID и существующий `test_password_reset_is_local_and_never_echoes_the_password`; новый механизм не принимает credentials или session material |
| Session/configuration files are not web-served | Существующий `test_content_routes_do_not_serve_database_or_source_paths`; маршруты статических файлов не меняются |
| Simulated rate limits are respected without early retry or evasion | Не применимо: новые действия не делают запросов Telegram и не меняют сетевые, retry- или rate-limit-границы |
| Tests use no live network or real Telegram session | Обязательная autouse-фикстура `prevent_network` запрещает сетевые вызовы; экспорт и SQLite синтетические, планировщик Windows не регистрируется |

## Edge And Degenerate Cases

| Case | Test name |
| --- | --- |
| Empty input | Существующий `test_source_deletion_rejects_empty_selection_without_storage_mutation` |
| Single element | `test_deleted_source_stays_excluded_until_explicitly_allowed` |
| All values equal | Два файла одного исключённого Telegram ID не импортируют его повторно |
| Maximum realistic size | `test_persistently_excluded_exports_do_not_consume_the_fifty_file_limit`; одновременно проверяются 50 исключённых и 50 допустимых файлов |
| No feasible solution | `test_deleted_source_stays_excluded_until_explicitly_allowed` проверяет партию, где оба файла запрещены, без новых записей и остатка |

## Deliberately Not Tested

| What | Why |
| --- | --- |
| Фильтрация публикаций до их сохранения | Прямо исключено из UDR-12; это идея для отдельного обсуждения |
| Реальная задача Windows, Telegram Desktop, сеть и credentials | Не требуются для локальной политики по стабильному ID; сеть запрещена в тестах |
| Автоматическое восстановление и повторный импорт после снятия запрета | Снятие только удаляет запрет; импорт должен требовать отдельного явного действия |
| Тексты и данные публикаций в логах/CLI | Тестируемое ограничение — вывод содержит безопасные агрегаты и названия, не содержимое экспорта |

## Browser Smoke

Проверка выполнена на отдельной SQLite-базе и синтетических источниках. Порт
`127.0.0.1:8765` уже использовался существующим процессом; его не останавливали
и не трогали. Для browser smoke запущен временный сервер только на
`127.0.0.1:8766` с соответствующим локальным Origin.

| Viewport | CSS viewport | `#import-exclusions` | Горизонтальная прокрутка |
| --- | ---: | ---: | --- |
| 1280 × 900 | 1265 px | 1088 × 275 px | нет |
| 900 × 900 | 885 px | 853 × 275 px | нет |
| 375 × 900 | 360 px | 336 × 371 px | нет |

Разница в 15 px между viewport и CSS viewport — вертикальная полоса прокрутки.
Предпросмотр оставил оба флажка снятыми; подтверждённое удаление по умолчанию
добавило ID и название в исключения и не сохранило источник. Проверка папки
синтетическим экспортом исключённого ID показала `импортировано: 0`,
`исключено: 1`, `осталось: 0` и явный статус «Новых файлов для импорта нет;
исключено: 1.». После перезагрузки индикатор показывал 100%, а его
`aria-valuetext` — `194 / 194 байт проверено (100%).`. Снятие исключения
клавишей Enter удалило только запрет: источник не восстановился. Поведение
проверено на ширине 375 px; остальные формы и действия доступны как кнопки и
флажки с именами, а подтверждение удаления осталось отдельным. Ссылки основной
навигации на этой странице визуально не различались и не имели `aria-current`;
это относится к уже поставленному в очередь UDR-13 и в UDR-12 не менялось.

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |
| 2026-12-04 | `& '.\.venv\Scripts\python.exe' -B -m pytest -q -p no:cacheprovider --tb=line 'tests\integration\adapters\storage\test_database.py' 'tests\integration\adapters\storage\test_repository.py' 'tests\integration\adapters\jobs\test_runner.py' 'tests\integration\web\test_app.py' 'tests\integration\web\test_security.py' 'tests\integration\web\test_layout.py' 'tests\integration\test_entrypoint.py' -k 'version_eighteen_migration or source_deletion_cascades_and_preserves_unselected_data or deleted_source_stays_excluded or persistently_excluded_exports or unknown_source_id_aborts_bulk_deletion_without_partial_changes or scheduled_cycle_skips_persistently_excluded_channel or sources_page_shows_fixed_inbox_and_import_action or import_button_skips_persistently_excluded_channel or import_status_exposes_only_aggregate_data or confirmed_source_deletion_removes_only_selected_source or source_deletion_can_explicitly_allow_reimport or removing_import_exclusion_does_not_restore_data_or_start_import or source_deletion_requires_explicit_server_confirmation or import_exclusion_removal_requires_authentication_csrf_and_loopback_origin or import_exclusion_has_accessible_source_specific_removal_action or import_inbox_cli_keeps_synchronous_report_contract or import_inbox_cli_reports_permanent_exclusions_separately or direct_import_cli_refuses_a_permanently_excluded_source'` | RED: 18 failed, 262 deselected | Все выбранные проверки дошли до поведенческих assertions; отсутствуют миграция, постоянная политика, API/UI удаления и счётчик. Ошибок коллекции/синтаксиса нет. Единственное предупреждение — существующее Starlette/httpx deprecation. |
| 2026-12-04 | `ruff format --check` и `ruff check` для 7 изменённых Python-тестов | PASS | Все файлы отформатированы, lint чистый. |
| 2026-12-04 | `& '.\.venv\Scripts\python.exe' -B -m pytest -q -p no:cacheprovider` | PASS: 499 passed, 26 deselected | Единственное предупреждение — существующее Starlette/httpx deprecation. |
| 2026-12-04 | `& '.\.venv\Scripts\python.exe' -B -m mypy src` | PASS | 46 source files; `Success: no issues found`. |
| 2026-12-04 | `& '.\.venv\Scripts\python.exe' -B -m ruff check .` | PASS | All checks passed. |
| 2026-12-04 | `& '.\.venv\Scripts\python.exe' -B -m ruff format --check .` | PASS | 153 files already formatted. |
| 2026-12-04 | Browser smoke на одноразовой базе, `127.0.0.1:8766` | PASS | Проверены 1280, 900 и 375 px, отсутствие горизонтальной прокрутки, флажки удаления, POST/redirect, импорт исключённого файла, доступный прогресс после перезагрузки и снятие исключения клавишей Enter. |

# Test Plan — FUTURE-23 Корректировки ленты и фильтров

| Field | Value |
| --- | --- |
| item | FUTURE-23 |
| memo | `doc/work/archive/phase-1/FUTURE-23-memo.md` |
| created | 2026-12-02 |
| state | green |

## Test Files

| Path | Runner | Covers |
| --- | --- | --- |
| `tests/unit/domain/test_filtering.py` | pytest | `test_query_normalizes_excluded_tags_and_sources_without_duplicates`: нормализация и дедупликация |
| `tests/unit/web/test_forms.py` | pytest | `test_feed_filter_form_parses_inclusion_exclusion_and_source_ids`: форма нескольких источников и обеих сторон фильтра |
| `tests/integration/adapters/storage/test_database.py` | pytest | `test_version_twelve_database_migrates_feed_workspace_without_losing_posts` и обновлённые проверки текущей версии схемы |
| `tests/integration/adapters/storage/test_repository.py` | pytest | `test_feed_exclusions_apply_before_pagination_and_source_selection`, `test_named_feed_filter_requires_explicit_replacement`, `test_system_source_tags_use_ids_and_do_not_count_as_user_tag_coverage`, `test_feed_tag_suppression_hides_all_reasons_for_one_post_only` |
| `tests/integration/web/test_app.py` | pytest | `test_feed_exposes_exclusions_saved_filters_history_and_system_source_tags`, `test_applied_and_named_feed_filters_survive_logout_and_login`, `test_get_navigation_does_not_replace_the_last_explicit_feed_filter`, `test_feed_actions_undo_and_redo_bookmark_pin_and_tag_removal`, `test_feed_history_is_capped_and_new_action_discards_redo`, `test_feed_filter_changes_can_be_undone_and_redone`, `test_redo_pin_keeps_history_when_pin_limit_is_temporarily_full`, `test_undo_never_recreates_a_source_deleted_after_its_feed_action`; collection action test confirms actions are excluded from feed history |
| `tests/integration/web/test_security.py` | pytest | `test_feed_workspace_mutations_require_auth_csrf_origin_without_side_effects` |

## Happy Path

- Фильтры по включаемым тегам, исключаемым тегам и нескольким источникам сочетаются до пагинации; OR действует внутри каждого списка, группы условий пересекаются.
- Явно применённые настройки и именованные комбинации переживают выход, новый вход и повторное создание репозитория; очищенное состояние также сохраняется.
- Крестик скрывает ручную и автоматическую причины тега у одной публикации, не меняет каталог, другие публикации или независимые блокировки; явное добавление и undo/redo восстанавливают только действие ленты.
- Три последних успешных изменения в ленте отменяются и повторяются; новая ветка после undo очищает redo, чтения и no-op не занимают историю.
- Системный чип сохраняет источник по Telegram ID, отличим от пользовательского одноимённого тега и не меняет покрытие; старые ссылки и критерии сборников сохраняют прежнее поведение.

## Privacy and Credential Safety (mandatory)

| Check | Test name |
| --- | --- |
| Unauthenticated clients cannot access private content | Существующий `test_every_content_route_requires_authentication`; новые POST-пути проверяются без входа в `test_feed_workspace_mutations_require_auth_csrf_origin_without_side_effects` |
| Credentials/session material are absent from responses, exceptions and logs | `test_feed_workspace_mutations_require_auth_csrf_origin_without_side_effects` использует синтетический маркер; проверяет, что ошибка и отказ не отражают его и что отклонённый POST не записал состояние |
| Session/configuration files are not web-served | Существующий `test_content_routes_do_not_serve_database_or_source_paths`; сохраняется без изменения |
| Simulated rate limits are respected without early retry or evasion | Не применимо: новые функции не отправляют запросы в Telegram и не меняют сетевые/повторные механизмы |
| Tests use no live network or real Telegram session | Обязательный autouse `prevent_network`; только временная SQLite и синтетические источники/публикации |

## Edge And Degenerate Cases

| Case | Test name |
| --- | --- |
| Empty input | Существующий `test_empty_form_values_mean_an_unfiltered_feed`; очистка и восстановление пустого состояния в `test_applied_and_named_feed_filters_survive_logout_and_login` |
| Single element | `test_system_source_tags_use_ids_and_do_not_count_as_user_tag_coverage` |
| All values equal | Дубли значений в `test_query_normalizes_excluded_tags_and_sources_without_duplicates`; повторный no-op в `test_feed_history_is_capped_and_new_action_discards_redo` |
| Maximum realistic size | `test_feed_history_is_capped_and_new_action_discards_redo`: три обратимых шага, четвёртый старейший шаг вытеснен |
| No feasible solution | Исключённая выдача и неоднозначное название источника в storage-тестах; удалённая цель в `test_undo_never_recreates_a_source_deleted_after_its_feed_action`; unauthorized/malformed mutation в security-тесте |

## Deliberately Not Tested

| What | Why |
| --- | --- |
| Согласование настроек между браузерами и компьютерами | В scope только локальный профиль SQLite на одном компьютере |
| Скорость фильтрации на пользовательской базе | Критерий — семантическая корректность; производительность измеряется отдельно только при обнаружении регрессии |
| Системные теги в существующих снимках сборников | По memo системные теги не влияют на снимки и глобальную разметку; проверяется только сохранность критериев/состава |

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |
| 2026-12-02 | `& '.venv\Scripts\python.exe' -m pytest -q --tb=no` | RED: 22 failed, 375 passed, 1 warning | Нет ошибок сбора/синтаксиса. Ожидаемые причины: отсутствуют исключаемые поля запроса, версия миграций 12 вместо 13, подавление эффективного тега и новые формы/маршруты ленты. Единственное предупреждение — существующий Starlette/httpx deprecation. |
| 2026-12-02 | `& '.venv\Scripts\python.exe' -m ruff check tests\unit\domain\test_filtering.py tests\unit\web\test_forms.py tests\integration\adapters\storage\test_database.py tests\integration\adapters\storage\test_repository.py tests\integration\web\test_app.py tests\integration\web\test_security.py`; `-m ruff format --check` с тем же списком | GREEN | Ruff чисто; все 6 тестовых файлов отформатированы. |
| 2026-12-02 | `& '.venv\Scripts\python.exe' -m pytest -q --tb=no` | GREEN: 400 passed, 1 warning | Полный набор; единственное предупреждение — существующий Starlette/httpx deprecation. |
| 2026-12-02 | `mypy src` | GREEN | Проверка типов прошла. |
| 2026-12-02 | `ruff check .` | GREEN | Линтер прошёл. |
| 2026-12-02 | `ruff format --check .` | GREEN | Проверка форматирования прошла. |
| 2026-12-02 | Интегрированный браузер, изолированные БД на `127.0.0.1:8766` | GREEN | Проверены 1280×900, 900×900 и 375×812; горизонтальной прокрутки нет во всех размерах. Фильтр `Smoke Tag` пережил redirect и показал ровно одну публикацию. Справка изначально свёрнута, открывается Enter; отправка фильтра с клавиатуры сохраняет значение после redirect. Одноразовые БД и сервер удалены; пользовательская GUI не затронута. |
| 2026-12-02 | `& '.venv\Scripts\python.exe' -m pytest -q --tb=no` | GREEN: 400 passed, 1 warning | Закрывающий gate; существующее предупреждение Starlette/httpx deprecation. |
| 2026-12-02 | `& '.venv\Scripts\python.exe' -m mypy src` | GREEN | Закрывающий gate: 41 файл исходников, ошибок нет. |
| 2026-12-02 | `& '.venv\Scripts\python.exe' -m ruff check .` | GREEN | Закрывающий gate. |
| 2026-12-02 | `& '.venv\Scripts\python.exe' -m ruff format --check .` | GREEN | Закрывающий gate: 130 файлов отформатированы. |

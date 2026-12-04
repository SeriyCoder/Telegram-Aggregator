# Test Plan — FUTURE-29 Единое «Избранное» с необязательным сроком

| Field | Value |
| --- | --- |
| item | FUTURE-29 |
| memo | `doc/work/active/FUTURE-29-memo.md` |
| created | 2026-12-04 |
| state | green |

## Test Files

| Path | Runner | Covers |
| --- | --- | --- |
| `tests/integration/adapters/storage/test_database.py` | pytest | Миграция 20 → 21 без потерь; версия схемы 21 во всех тестах миграций |
| `tests/integration/adapters/storage/test_repository.py` | pytest | Активность по сроку, отсутствие лимита, срок в прошлом, повторное добавление, перевод `pin_state`, сводка источника без `pin_count` |
| `tests/integration/web/test_app.py` | pytest | Срок через `/bookmark`, фильтр, сборник, undo/redo со сроком, старые записи истории, `/pin` отсутствует |
| `tests/integration/web/test_layout.py` | pytest | Нет селектора «Закрепления», закрытый блок «Срок избранного», справка |
| `tests/integration/web/test_security.py` | pytest | Маршрут избранного со сроком: вход, CSRF, Origin, 400 без отражения ввода |

## Happy Path

- `test_version_twenty_migration_moves_pins_into_favorites_without_loss`: закладки и закрепления переносятся; при совпадении остаётся бессрочная закладка; истёкшее закрепление хранится, но неактивно; таблица `pins` не меняется.
- `test_favorite_with_expiration_is_hidden_after_expiry_and_can_be_readded`: избранное со сроком видно в фильтре, после истечения скрыто, строка хранится, повторное добавление бессрочно.
- `test_feed_actions_undo_and_redo_favorite_expiration_and_tag_removal`: история хранит срок, undo/redo восстанавливают «есть / срок».
- `test_legacy_pin_and_bookmark_history_entries_replay_as_favorites`: записи истории `pin` и `bookmark` без срока воспроизводятся как избранное.
- `test_favorite_expiry_controls_activity_without_a_per_source_limit`: 13 отметок одного источника без лимита; фильтр «Избранные / Не избранные» учитывает срок.
- `test_legacy_pin_state_in_saved_filters_maps_to_favorites`: старый `pin_state` в последнем и сохранённых фильтрах переводится в `bookmark_state`.
- `test_collection_snapshot_changes_only_after_manual_refresh`: срок из сборника через `/bookmark`, история ленты не пишется.
- Разметка: `test_udr2_favorite_controls_say_what_they_do`, `test_feed_card_keeps_favorite_expiry_inside_closed_keyboard_disclosure`, `test_udr2_filter_panel_is_titled_and_groups_conditions_saved_and_history`, `test_feed_filter_panel_contains_saved_filters_and_both_closed_help_sections`, `test_feed_filters_are_grouped_*` (без `pin_state`).

### Изменённые ожидания (по утверждённому memo)

| Было | Стало | Основание |
| --- | --- | --- |
| `test_pin_toggle_changes_the_pinned_feed` | `test_favorite_with_expiration_is_hidden_after_expiry_and_can_be_readded` | Маршрут `/pin` и фильтр `pin_state` удаляются |
| `test_feed_actions_undo_and_redo_bookmark_pin_and_tag_removal` | `..._favorite_expiration_and_tag_removal` | Закрепление стало сроком избранного |
| `test_redo_pin_keeps_history_when_pin_limit_is_temporarily_full` | `test_legacy_pin_and_bookmark_history_entries_replay_as_favorites` | Лимита больше нет (Open Question 3) |
| `test_pin_limit_is_per_source_and_expired_pins_release_capacity` | `test_favorite_expiry_controls_activity_without_a_per_source_limit` | То же |
| `test_pin_mutation_requires_authentication_and_csrf` | `test_favorite_expiry_requires_authentication_csrf_and_does_not_echo_input` | Проверки безопасности переходят на `/bookmark` и усилены |
| `pin_count`, `list_pins` в тестах удаления источника | `bookmark_count`, фильтр избранного | Сводка без `pin_count` |
| `user_version == 20` | `21` | Новая миграция |

## Privacy and Credential Safety

| Check | Test name |
| --- | --- |
| Unauthenticated clients cannot access private content | `test_favorite_expiry_requires_authentication_csrf_and_does_not_echo_input` |
| Credentials/session material are absent from responses, exceptions and logs | Там же: ошибочный срок не отражается в ответе 400 |
| Session/configuration files are not web-served | Не затрагивается; существующие тесты `test_security.py` |
| Simulated rate limits are respected without early retry or evasion | Не затрагивается: сеть и Telegram не используются |
| Tests use no live network or real Telegram session | Анти-сетевые фикстуры `conftest.py` |

## Edge And Degenerate Cases

| Case | Test name |
| --- | --- |
| Пустой срок — бессрочно | `test_favorite_with_expiration_is_hidden_after_expiry_and_can_be_readded` |
| Срок в прошлом — отказ | `test_favorite_expiry_controls_activity_without_a_per_source_limit`, `test_favorite_expiry_requires_authentication_csrf_and_does_not_echo_input` |
| Закладка и закрепление на одной публикации | `test_version_twenty_migration_moves_pins_into_favorites_without_loss` |
| Истёкшее закрепление при миграции | Там же |
| Больше 10 отметок в одном источнике | `test_favorite_expiry_controls_activity_without_a_per_source_limit` |
| Старый `pin_state` при явном `bookmark_state` | `test_legacy_pin_state_in_saved_filters_maps_to_favorites` |

## Deliberately Not Tested

| What | Why |
| --- | --- |
| Неиспользуемая настройка `TKB_PIN_LIMIT_PER_SOURCE` | Сохраняется без изменений; удаление — FUTURE-30 |
| Визуальная компактность блока срока | Браузерная проверка при 1280, 900 и 375 px в `/3-implement` |

## Browser Check (2026-12-04)

Временный сервер `127.0.0.1:18978` с синтетическими данными: блок «Срок избранного» закрыт по умолчанию, открывается Enter; срок `2099-03-01 12:30` сохраняется и возвращается в заголовке и поле местным временем; кнопка переключается на «Убрать из избранного», «Отменить» становится доступной; горизонтальной прокрутки нет при 1280, 900 и 375 px; открытая форма помещается в карточку при 375 px. Сервер остановлен, временные данные удалены.

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |
| 2026-12-04 | `python -B -m pytest -q -p no:cacheprovider --tb=line` | 17 failed, 550 passed, 26 deselected | RED по назначению: нет схемы 21 и столбца `bookmarks.expires_at`; `set_bookmark` без `expires_at`; `PostRecord` без `bookmark_expires_at`; `pin_state` не переводится; разметка с «Закрепить на срок»; срок в прошлом принимается (303 вместо 400) |
| 2026-12-04 | `python -B -m pytest -q -p no:cacheprovider --tb=short`; `python -m mypy src`; `python -m ruff check --no-cache .`; `python -m ruff format --check --no-cache .` | 568 passed, 26 deselected; mypy, ruff и format без замечаний | GREEN после `/3-implement`; добавлен тест перевода `pin_state` в сборнике |

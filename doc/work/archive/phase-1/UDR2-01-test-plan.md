# Test Plan — UDR2-01 Поиск и фильтрация ленты

| Field | Value |
| --- | --- |
| item | UDR2-01 |
| memo | `doc/work/active/UDR2-01-memo.md` |
| created | 2026-12-04 |
| state | green |

## Test Files

| Path | Runner | Covers |
| --- | --- | --- |
| `tests/unit/domain/test_filtering.py` | pytest | Разбор запроса: запятые, подстроки от 3 символов, «ИИ»/«AI»/«II», пропуск коротких частей, кавычки, дубликаты |
| `tests/integration/adapters/storage/test_repository.py` | pytest | Подстрока без учёта регистра, OR через запятую, короткие части, целые слова «ИИ»/«AI», пересечение с источниками и пагинацией, синхронизация индекса, удаление источника, сборники, литеральность спецсимволов |
| `tests/integration/adapters/storage/test_database.py` | pytest | Версия схемы 20; миграция базы версии 19 заполняет `posts_trigram` без потери публикаций |
| `tests/integration/web/test_app.py` | pytest | Уведомление о пропущенных частях; «Отменить»/«Повторить»; `GET /filters` → 303 только после входа |
| `tests/integration/web/test_layout.py` | pytest | Заголовок панели, подсказка поиска, «Дополнительные условия», сохранённые фильтры под кнопками, отдельная группа истории, отдельная секция постоянных правил, подписи закладки и закрепления |

## Happy Path

- «итон» находит «Python» и «PYTHON»; «ЗРАИЛ» — оба поста об Израиле.
- «python, sqlite» — хотя бы одна часть; «python sqlite» — одна непрерывная подстрока.
- «ок, итон» применяет «итон» и сообщает о пропуске «ок».
- «ИИ», «AI», «II» находят только отдельное слово, не «ПИИТ» и не «said».
- Сборник с текстом «итон, ок, кономик» получает объединение при обновлении.
- Панель фильтра: h2 «Фильтрация публикаций в ленте», история отдельной группой с доступными именами, правила — отдельная секция.

## Privacy and Credential Safety (mandatory when tests.instructions.md requires it)

| Check | Test name |
| --- | --- |
| Unauthenticated clients cannot access private content | `test_udr2_legacy_rules_page_redirects_to_feed_rules_only_after_login`; существующие `test_every_content_route_requires_authentication`, `test_udr13_scheduler_status_does_not_expose_protected_pages_without_login` |
| Credentials/session material are absent from responses, exceptions and logs | Не затрагивается: изменения не касаются Telegram-сессии; существующие тесты безопасности без изменений |
| Session/configuration files are not web-served | Не затрагивается: маршруты статики не меняются |
| Simulated rate limits are respected without early retry or evasion | Не затрагивается: сети и Telegram нет |
| Tests use no live network or real Telegram session | Все новые тесты используют временную SQLite и синтетический набор |
| Удалённые публикация и источник больше не находятся по подстроке | `test_udr2_substring_index_follows_insert_update_delete_and_source_removal` |
| Операторы FTS и кавычки не исполняются и не вызывают ошибок | `test_search_treats_special_input_as_literal_text_not_syntax` |
| Мутации правил сохраняют аутентификацию, CSRF и Origin | существующий `test_udr14_rule_mutations_keep_auth_csrf_and_origin_protection` |

## Edge And Degenerate Cases

| Case | Test name |
| --- | --- |
| Empty input | `test_udr2_search_text_splits_into_substrings_words_and_skipped_parts[None/""]`, `test_empty_search_query_returns_the_unsearched_filtered_feed` |
| Single element | `test_udr2_search_finds_case_insensitive_substrings_and_any_comma_part[итон]` |
| All values equal | `...[итон, ИТОН, Итон]` — дубликаты сворачиваются |
| Maximum realistic size | Не тестируется отдельно (см. ниже) |
| No feasible solution | `...[нет совпадений]`; все части короткие → лента не сужается (`test_udr2_search_parts_shorter_than_three_characters_do_not_narrow_feed`) |
| Только пунктуация и пустые части между запятыми | `[ , --- , !!! ,]`, `[ итон ,, нет совпадений , ]` |
| Пробел внутри части | `[ab c]`, `[python новости]`, `[НОВОСТИ: sql]` |
| Миграция существующей базы | `test_udr2_version_nineteen_database_backfills_substring_search_index` |

## Deliberately Not Tested

| What | Why |
| --- | --- |
| Производительность на очень больших архивах | Нет синтетического набора нужного размера в офлайн-тестах; trigram-индекс выбран именно для этого, проверяется браузерно на fixture |
| «елк» ↔ «ёлка» | Вне объёма (Open Question memo) |
| Визуальная компактность и фокус | Браузерная проверка на `/3-implement` с измерениями 1280/900/375 px |

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |
| 2026-12-04 | `python -B -m pytest -q -p no:cacheprovider --tb=no` | 38 failed, 524 passed, 26 deselected | RED: ожидаемые причины — `NotImplementedError` в `parse_search_terms`, версия схемы 19 ≠ 20, поиск по подстроке/OR не находит, разметка панели, «Назад»/«Вперёд», `GET /filters` отвечает 200. Изменены ожидания существующих тестов по утверждённому memo: версия 20 в `test_database.py`, OR и «python sqlite» в `test_repository.py`, «Отменить»/«Повторить» в `test_app.py`, подпись сохранённых фильтров в `test_layout.py` |
| 2026-12-04 | `python -B -m pytest -q -p no:cacheprovider --tb=short`; `mypy src`; `ruff check --no-cache .`; `ruff format --check --no-cache .` | 562 passed, 26 deselected; mypy: no issues in 46 files; ruff: all checks passed; 168 files formatted | GREEN. Отклонения (идемпотентная миграция, «YTHO», `/filters` → `/?rules=open` в трёх проверках навигации) записаны в memo |
| 2026-12-04 | Браузер, временная синтетическая база `127.0.0.1:18978`, 1280×900 / 900×900 / 375×812 | GREEN | Поиск «ГАЛАХ, ytho, ок, ИИ» — 3 публикации и уведомление о «ок». Панель 1088×497 / 853×497 / 336×685 px, правила 1088×194 / 853×194 / 336×233 px, поле поиска высотой 36 px; горизонтальной прокрутки нет и с открытыми блоками. Enter открывает «Дополнительные условия», сохранённые фильтры и правила; избранное → отмена → повтор с клавиатуры; фокус — жёлтая рамка. `/filters` → `/?rules=open#feed-rules`. База, сервер и скрипт удалены |

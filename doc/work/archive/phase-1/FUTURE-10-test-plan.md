# Test Plan — FUTURE-10 Покрытие и каталогизация тегов

| Field | Value |
| --- | --- |
| item | FUTURE-10 |
| memo | `doc/work/active/FUTURE-10-memo.md` |
| created | 2026-12-01 |
| state | green |

## Why No New Tests (kind: research only)

Не применяется: утверждённое memo `kind: behaviour`; меняются фильтрация,
схема хранения, аутентифицированные маршруты и пользовательские действия.

## Test Files

| Path | Runner | Covers |
| --- | --- | --- |
| `tests/unit/web/test_forms.py` | pytest | Допустимые и недопустимые корзины покрытия в форме ленты |
| `tests/unit/application/test_tag_import.py` | pytest | Структура JSON, дублирующиеся ключи и ограничение размера импорта |
| `tests/unit/adapters/tagging/test_local_engine.py` | pytest | Полный набор точных оснований, а не только первые пять |
| `tests/integration/adapters/storage/test_database.py` | pytest | Миграция 9→10, старые назначения и preview без потери данных |
| `tests/integration/adapters/storage/test_repository.py` | pytest | Уникальное эффективное покрытие, provenance и фильтр до пагинации |
| `tests/integration/web/test_app.py` | pytest | Точный scope preview; явный create вместо скрытого merge |
| `tests/integration/web/test_layout.py` | pytest | Фильтр ленты, текстовая отметка, каталог и точная страница оснований |
| `tests/integration/web/test_security.py` | pytest | Auth, CSRF, Origin и неразглашение для новых import/evidence POST и GET |
| `tests/integration/test_entrypoint.py` | pytest | Scope назначения CLI и сохранение действующей совместимости без вывода текста |

## Happy Path

- `test_post_query_accepts_each_tag_coverage_bucket` — форма сохраняет `0`,
  `1`, `2` и `3+`, а неизвестное значение отклоняется.
- `test_feed_coverage_counts_unique_effective_tags_before_pagination` —
  ручная, буквальная, контекстная и hashtag-причины одного `tag_id` дают
  один тег; четыре корзины возвращают точные посты и применяются до cursor.
- `test_assignment_scope_limits_preview_to_posts_below_its_threshold` —
  `untagged`, `lt2`, `lt3` и `all` выбирают посты по исходному числу
  эффективных тегов; две подходящие пары одного поста сохраняются вместе.
- `test_stale_assignment_scope_rejects_the_whole_preview_without_changes` —
  появившийся после preview тег блокирует весь apply, а не только одну пару.
- `test_local_engine_returns_all_posts_that_support_a_suggestion` — более
  пяти точных поддерживающих постов доступны без усечения и без смены корпуса.
- `test_version_nine_migration_preserves_assignments_and_marks_old_runs_all` —
  миграция сохраняет назначения, блокировки и preview; старый запуск сохраняет
  поведение области `all`.
- `test_explicit_create_does_not_silently_merge_catalog_tags` — совпадение
  имени при выборе `create` не присоединяет предложение к существующему тегу.
- `test_tag_evidence_page_shows_exact_posts_and_paginates` — источники и ID
  однозначны, подсветка опирается на точные фрагменты, размер страницы — 50.
- `test_catalog_import_preview_does_not_create_tags_or_assignments` —
  проверенный локальный JSON сначала отображает preview; подтверждение —
  отдельное действие; неверный фрагмент отклоняется без частичного импорта.
- `test_tagging_cli_accepts_each_assignment_scope` и
  `test_tagging_cli_defaults_assignment_scope_to_untagged` — CLI принимает
  четыре области и сохраняет предлагаемый безопасный умолчательный scope.

## Privacy and Credential Safety (mandatory when tests.instructions.md requires it)

| Check | Test name |
| --- | --- |
| Unauthenticated clients cannot access private content | `test_every_content_route_requires_authentication` включает страницу evidence; `test_catalog_import_and_evidence_review_require_authentication` проверяет новые POST и неизменность базы |
| Credentials/session material are absent from responses, exceptions and logs | `test_catalog_import_and_evidence_review_require_csrf_and_loopback_origin` использует синтетический marker и проверяет response и captured logs |
| Session/configuration files are not web-served | Существующий `test_content_routes_do_not_serve_database_or_source_paths`; новые маршруты не добавляют файловую раздачу |
| Simulated rate limits are respected without early retry or evasion | Не применяется: FUTURE-10 не меняет Telegram adapter, запросы, cooldown или retry |
| Tests use no live network or real Telegram session | Обязательный autouse `prevent_network`; только временная SQLite и synthetic posts, без Telegram adapter/session |

## Edge And Degenerate Cases

| Case | Test name |
| --- | --- |
| Empty input | Пустой и ошибочный каталог-импорт отклоняется, существующие каталог и назначения не меняются |
| Single element | Один эффективный тег, повторённый несколькими причинами, считается один раз |
| All values equal | Не размеченные synthetic posts вместе попадают в корзину `0`; остальные корзины пусты |
| Maximum realistic size | 51 основание даёт две страницы 50/1; ссылка и checkbox не раскрывают посты других источников |
| No feasible solution | Неверный JSON/evidence вызывает явную ошибку, не частичное сохранение и не success-shaped preview |

## Deliberately Not Tested

| What | Why |
| --- | --- |
| Семантическая правильность кластеризации на пользовательских публикациях | Тесты используют синтетические данные; утверждённый контракт не обещает точность AI или морфологии |
| Telegram rate-limit и реальные session credentials | Область не меняет Telegram boundary; сеть запрещена в тестах |
| Визуальная оценка реальных постов и production-БД | Веб-тесты используют изолированную временную БД; любой браузерный smoke делается отдельно без реального текста |
| Фоновая работа, удалённое AI и применение импортированного каталога к постам | Планировщик и сетевой round-trip вне FUTURE-10; импортированный каталог не назначает теги |

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |
| 2026-12-01 | `.\.venv\Scripts\python.exe -m pytest -q tests\unit\web\test_forms.py tests\unit\adapters\tagging\test_local_engine.py tests\integration\adapters\storage\test_database.py tests\integration\adapters\storage\test_repository.py tests\integration\web\test_app.py tests\integration\web\test_layout.py tests\integration\web\test_security.py tests\integration\test_entrypoint.py` | RED: 27 failed, 145 passed, 1 warning (12.48 s) | Падения относятся к отсутствующим FUTURE-10 полям/фильтрам, схеме 10, scope, UI/API каталога и evidence, CLI и правилам явного create/stale apply; синтаксических ошибок, ошибок импорта или фикстур после исправления synthetic-поста нет. Production-код не менялся. |
| 2026-12-02 | Та же команда целевого набора FUTURE-10 | GREEN: 176 passed, 1 warning (28.16 s) | Все тесты плана прошли; единственное предупреждение — существующее предупреждение Starlette о `httpx`. |
| 2026-12-02 | `.\.venv\Scripts\python.exe -m pytest -q` | GREEN: 306 passed, 1 warning (30.14 s) | Полный офлайн-suite прошёл. Первичная попытка сбора после добавления прикладного теста обнаружила конфликт basename `test_tagging.py`; файл переименован в `test_tag_import.py`, после чего полный сбор успешен. |
| 2026-12-02 | `.\.venv\Scripts\python.exe -m mypy src` | GREEN: 36 source files | Проверка типов без замечаний. |
| 2026-12-02 | `.\.venv\Scripts\python.exe -m ruff check .` | GREEN | Все lint-проверки прошли. |
| 2026-12-02 | `.\.venv\Scripts\python.exe -m ruff format --check .` | GREEN: 108 files already formatted | Форматирование соответствует Ruff. |
| 2026-12-02 | Browser smoke: временная синтетическая SQLite, `http://127.0.0.1:8765` | GREEN | Лента, каталог и основания ответили `200` при ширинах 1280/900/375 px; во всех девяти замерах `scrollWidth = clientWidth` (1265/885/360 px соответственно). Проверены keyboard-submit поиска каталога (значение не попало в URL), отдельный preview и подтверждение импорта с сообщением, что назначения не создавались; после POST выбор источника сохранён. Сервер остановлен, временная база удалена. |
| 2026-12-02 | Close gate: `.\.venv\Scripts\python.exe -m pytest -q`; `.\.venv\Scripts\python.exe -m mypy src`; `.\.venv\Scripts\python.exe -m ruff check .`; `.\.venv\Scripts\python.exe -m ruff format --check .` | GREEN: 306 passed, 1 warning; mypy 36 files; Ruff clean; 108 files formatted | Полный повторный gate перед закрытием. Единственное предупреждение — существующее Starlette deprecation warning для `httpx`. |

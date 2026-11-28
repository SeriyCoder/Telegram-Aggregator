# Test Plan — FUTURE-04 Локальная контекстная система тегов

| Field | Value |
| --- | --- |
| item | FUTURE-04 |
| memo | `doc/work/active/FUTURE-04-memo.md` |
| created | 2026-11-27 |
| state | green |

## Test Files

| Path | Runner | Covers |
| --- | --- | --- |
| `tests/unit/domain/test_tagging.py` | pytest | Одно отображение тега при нескольких происхождениях, confidence boundary, ручная блокировка и дедупликация 500 повторов |
| `tests/unit/adapters/tagging/test_local_engine.py` | pytest | Повторяемое предложение темы, назначение только совпавших постов без сети и точные оценки примера из десяти постов |
| `tests/integration/adapters/storage/test_database.py` | pytest | Миграции и сохранение ручных тегов, предложений и preview 6→7 |
| `tests/integration/adapters/storage/test_repository.py` | pytest | Idempotent apply и сохранение manual-origin после context block |
| `tests/integration/web/test_app.py` | pytest | Независимые сценарии каталога и назначений, сохранность обоих preview и состояния правил после redirect |
| `tests/integration/web/test_layout.py` | pytest | Разделённые вкладки, свёрнутая справка, статистика и предпросмотры назначений, сохранность форм для нескольких источников |
| `tests/integration/web/test_security.py` | pytest | Auth/CSRF для вкладки и подготовки назначений, отклонение неизвестного назначения анализа |
| `tests/integration/test_entrypoint.py` | pytest | Совместный CLI-анализ сохраняет предложения и preview без вывода содержимого |

## Happy Path

- `test_same_tag_is_visible_once_with_all_origins_preserved` — ручное,
  правиловое и контекстное назначение дают один эффективный тег с тремя
  причинами.
- `test_context_preview_accepts_threshold_and_deduplicates_maximum_batch` —
  точная граница confidence допускается, низкая confidence не допускается,
  повтор 500 одинаковых кандидатов возвращается один раз.
- `test_manual_block_excludes_only_selected_post_tag_from_context_preview` —
  блокировка действует на одну пару «пост + тег» и не скрывает другие посты.
- `test_version_four_database_migrates_manual_tags_to_context_schema` — schema 5
  создаётся, старое ручное назначение переносится с provenance `manual`.
- `test_authenticated_tag_catalogue_exposes_all_mine_and_suggestions_views` —
  после входа GUI показывает единый каталог и три представления.
- `test_local_engine_suggests_repeated_topic_and_assigns_approved_profile` —
  локальный движок использует корпус одного источника без сети.
- `test_context_apply_is_idempotent_and_block_preserves_manual_origin` — второй
  apply не создаёт дубликат, а context block не снимает ручной теги.
- `test_channel_footer_and_subscribe_are_not_suggestions`
  — повторяющиеся header/footer и CTA источника не становятся темами.
- `test_common_words_and_source_wide_single_terms_are_not_suggestions`
  — generic words и однократно широкий термин не вытесняют multi-word themes.
- `test_url_only_and_link_with_short_caption_are_not_tagged`
  — link-only/short URL caption не становится suggestion или assignment, но
  пост остаётся в storage.
- `test_single_function_words_never_become_tag_suggestions`
  — unigram/function words не создают статистические tag candidates.
- `test_common_social_phrases_never_become_tag_suggestions`
  — типовые conversational/CTA phrases не становятся tags.
- `test_prime_minister_inflections_are_one_canonical_phrase`
  — inflected job phrase объединяется, не ломая `премьера фильма`.
- `test_ben_gvir_inflection_uses_one_canonical_phrase`
  — proper-name inflection `Гвира/Гвире` не создаёт дубль candidate.
- `test_tag_thresholds_persist_and_suggestion_coverage_filters`
  — значение assignment threshold сохраняется после redirect, а suggestion
  coverage 0.95 удаляет pending phrases.
- `test_authenticated_tag_catalogue_exposes_all_mine_and_suggestions_views`
  — title/help/autocomplete и названия разделов соответствуют новой базе тегов.
- `test_tagging_analysis_accepts_multiple_sources`
  — несколько checkbox-sources создают независимые runs.
- `test_selected_suggestions_are_approved_atomically_with_one_color`
  — invalid mixed batch rollback; valid batch получает один palette color.
- `test_bulk_approve_preserves_sources_and_returns_to_selection`
  — redirect сохраняет selected source/anchor и не прыгает к началу страницы.
- `test_suggestion_help_and_assignment_preview_are_collapsed`
  — одна общая закрытая справка и закрытые предпросмотры двух источников;
  в каждом сохранены действие применения, CSRF и выбранные источники; справка
  по уверенности закрыта и объясняет повторный анализ.
- `test_assignment_statistics_count_current_posts_and_saved_thresholds`
  — пары, разные посты и теги подсчитаны отдельно для двух источников; новый
  импорт меняет текущий знаменатель, а округление 94,99% не проходит порог 95%.
  Порог ниже исходного обозначен как недоступный.
- `test_assignment_statistics_handle_empty_preview`
  — нулевые значения показаны явно, таблица сравнения не выводится, применение
  пустого списка недоступно.
- `test_catalog_and_assignment_tabs_have_separate_controls_and_closed_help`
  — каталог не показывает назначение и правила; отдельная вкладка показывает
  preview, правила и закрытые объяснения, сохраняя выбранный источник.
- `test_preparing_assignments_preserves_pending_tag_suggestions` и
  `test_assignment_analysis_keeps_warning_about_outdated_suggestions`
  — подготовка и применение назначений не перезаписывают pending proposals
  и не скрывают предупреждение о старой версии движка.
- `test_suggesting_names_preserves_saved_assignment_previews` и
  `test_suggesting_names_does_not_run_assignment_engine`
  — поиск названий не вычисляет назначения, не скрывает непустой или пустой
  preview двух источников и не восстанавливает уже применённый preview.
- `test_version_six_preserves_suggestions_and_assignment_preview`
  — миграция 6→7 сохраняет старый совместный run, кандидата и preview.
- `test_tagging_cli_keeps_combined_analysis_without_printing_content`
  — CLI по-прежнему формирует оба результата и не выводит текст постов.
- `test_literal_rule_actions_return_to_the_assignment_tab`
  — добавление, отключение и удаление правила возвращают к открытому редактору
  с сохранённым источником.
- `test_ten_post_confidence_example_matches_the_explained_thresholds`
  — фактический движок даёт оценки из справки; пороги 35%/65%/95% оставляют
  соответственно 7/4/4 из десяти постов.
- `test_assignment_preparation_requires_auth_csrf_and_valid_target`
  — новая вкладка и существующая форма недоступны без входа; CSRF и допустимый
  режим проверяются до изменения базы.

## Privacy and Credential Safety (mandatory when tests.instructions.md requires it)

| Check | Test name |
| --- | --- |
| Unauthenticated clients cannot access private content | Существующий `test_every_content_route_requires_authentication`; RED-набор добавляет `/tags?view=suggestions` |
| Credentials/session material are absent from responses, exceptions and logs | Существующие web security tests; новый каталог не добавляет отдельную обработку credentials/session |
| Session/configuration files are not web-served | Существующий `test_content_routes_do_not_serve_database_or_source_paths`; tagging view использует тот же authenticated app/static boundary |
| Simulated rate limits are respected without early retry or evasion | Неприменимо: FUTURE-04 не вызывает Telegram и не меняет retry/cooldown |
| Tests use no live network or real Telegram session | Autouse `prevent_network`; domain и GUI tests используют синтетические записи без Telegram adapter/session |

## Edge And Degenerate Cases

| Case | Test name |
| --- | --- |
| Empty input | `test_empty_context_preview_has_no_assignments`, `test_assignment_statistics_handle_empty_preview` |
| Single element | `test_manual_block_excludes_only_selected_post_tag_from_context_preview` |
| All values equal | `test_context_preview_accepts_threshold_and_deduplicates_maximum_batch` |
| Maximum realistic size | 500 одинаковых assignment candidates в одном preview — текущий установленный верхний лимит MVP-01 |
| No feasible solution | Все кандидаты ниже порога либо заблокированы; preview пуст, ничего не применяется |

## Финальные проверки закрытия — 2026-11-28

| Проверка | Результат |
| --- | --- |
| `python -m pytest -q` | 223 passed; одно существующее предупреждение Starlette/httpx |
| `python -m mypy src` | Успешно: 35 файлов |
| `python -m ruff check .` | Успешно |
| `python -m ruff format --check .` | Успешно: 97 файлов уже отформатированы |

## Deliberately Not Tested

| What | Why |
| --- | --- |
| Качество семантической классификации на реальном корпусе | В RED фиксируется контракт и ограничения, а качество движка оценивается позднее по синтетическим понятным текстам и ручному smoke |
| Планировщик, автоматический запуск после импорта и отмена задания | Явно FUTURE-06 |
| Скачиваемая/облачная модель, Gemini, NotebookLM и сеть | Явно вне FUTURE-04 |
| Полный визуальный дизайн | Покрывается HTML contract и ручным smoke; не требуется для контекстного ядра |
| Любой реальный Telegram source/session | Тесты офлайн и не должны требовать credentials |

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |
| 2026-11-27 | `.venv\Scripts\python.exe -m pytest -q tests\unit\domain\test_tagging.py tests\integration\adapters\storage\test_database.py::test_version_four_database_migrates_manual_tags_to_context_schema tests\integration\web\test_app.py::test_authenticated_tag_catalogue_exposes_all_mine_and_suggestions_views` | **red**: 6 failed | Четыре ожидаемых `NotImplementedError`, schema осталась 4 вместо 5, GUI не содержит три представления каталога |
| 2026-11-27 | `.venv\Scripts\python.exe -m pytest -q` | **red**: 6 failed, 189 passed | Все прежние тесты зелёные; падают только шесть новых контрактов |
| 2026-11-27 | `.venv\Scripts\python.exe -m mypy src`; `.venv\Scripts\python.exe -m ruff check .`; `.venv\Scripts\python.exe -m ruff format --check .` | pass | Type-only API компилируется строго; lint и format зелёные |
| 2026-11-27 | `.venv\Scripts\python.exe -m pytest -q`; `.venv\Scripts\python.exe -m mypy src`; `.venv\Scripts\python.exe -m ruff check .`; `.venv\Scripts\python.exe -m ruff format --check .` | **green**: 197 passed; mypy/Ruff/format pass | Финальный full gate реализации; один существующий deprecation warning Starlette TestClient |
| 2026-11-27 | Synthetic local pipeline | **green**: 1 suggestion, 2 assignments | Предложение → approve → preview → apply; повторный apply добавил 0 связей, ручной block проверен отдельным integration-тестом |
| 2026-11-27 | `.venv\Scripts\python.exe -m pytest -q`; `.venv\Scripts\python.exe -m mypy src`; `.venv\Scripts\python.exe -m ruff check .`; `.venv\Scripts\python.exe -m ruff format --check .` | **green**: 198 passed; mypy/Ruff/format pass | Повторный gate после фильтра footer/CTA и очистки stale pending suggestions |
| 2026-11-27 | `.venv\Scripts\python.exe -m pytest -q`; `.venv\Scripts\python.exe -m mypy src`; `.venv\Scripts\python.exe -m ruff check .`; `.venv\Scripts\python.exe -m ruff format --check .` | **green**: 199 passed; mypy/Ruff/format pass | Engine v3: расширенный generic stoplist и source-wide unigram filter; regression для `уже/лет/все/Израиль` |
| 2026-11-27 | `.venv\Scripts\python.exe -m pytest -q`; `.venv\Scripts\python.exe -m mypy src`; `.venv\Scripts\python.exe -m ruff check .`; `.venv\Scripts\python.exe -m ruff format --check .` | **green**: 200 passed; mypy/Ruff/format pass | Engine v4: URL-only/short URL-caption исключены; launcher теперь start/restart текущего project process |
| 2026-11-27 | `.venv\Scripts\python.exe -m pytest -q`; `.venv\Scripts\python.exe -m mypy src`; `.venv\Scripts\python.exe -m ruff check .`; `.venv\Scripts\python.exe -m ruff format --check .` | **green**: 201 passed; mypy/Ruff/format pass | Engine v5: только повторяющиеся 2–3-word phrases; function/unigram candidates запрещены |
| 2026-11-27 | `.venv\Scripts\python.exe -m pytest -q`; `.venv\Scripts\python.exe -m mypy src`; `.venv\Scripts\python.exe -m ruff check .`; `.venv\Scripts\python.exe -m ruff format --check .` | **green**: 202 passed; mypy/Ruff/format pass | Engine v6 исключает common social/CTA phrases; `/tags?view=rejected` показывает persistent negative list |
| 2026-11-27 | `.venv\Scripts\python.exe -m pytest -q`; `.venv\Scripts\python.exe -m mypy src`; `.venv\Scripts\python.exe -m ruff check .`; `.venv\Scripts\python.exe -m ruff format --check .` | **green**: 203 passed; mypy/Ruff/format pass | Checkbox bulk reject atomic; invalid mixed selection не изменяет ни одного suggestion |
| 2026-11-27 | `.venv\Scripts\python.exe -m pytest -q`; `.venv\Scripts\python.exe -m mypy src`; `.venv\Scripts\python.exe -m ruff check .`; `.venv\Scripts\python.exe -m ruff format --check .` | **green**: 205 passed; mypy/Ruff/format pass | Schema 6: separate coverage/assignment thresholds verified in storage/web UI |
| 2026-11-27 | `.venv\Scripts\python.exe -m pytest -q`; `.venv\Scripts\python.exe -m mypy src`; `.venv\Scripts\python.exe -m ruff check .`; `.venv\Scripts\python.exe -m ruff format --check .` | **green**: 208 passed; mypy/Ruff/format pass | Tag workspace redesign, multi-source analysis, manual catalog autocomplete and Ben Gvir normalization |
| 2026-11-27 | `.venv\Scripts\python.exe -m pytest -q`; `.venv\Scripts\python.exe -m mypy src`; `.venv\Scripts\python.exe -m ruff check .`; `.venv\Scripts\python.exe -m ruff format --check .` | **green**: 210 passed; mypy/Ruff/format pass | State-preserving review, latest run per source, atomic bulk approve/reject and 18-color palette |
| 2026-11-27 | `.venv\Scripts\python.exe -m pytest -q`; `.venv\Scripts\python.exe -m mypy src`; `.venv\Scripts\python.exe -m ruff check .`; `.venv\Scripts\python.exe -m ruff format --check .` | **green**: 205 passed; mypy/Ruff/format pass | Engine v7: pymorphy3 inflection merge, context disambiguation, threshold persistence UI |
| 2026-11-27 | Local 748-post benchmark + full suite | **green**: 0.83 s first / 0.14 s repeated; 205 tests pass | Engine v8 token lemma cache, ASCII fast path, reanalysis banner; no text printed |
| 2026-11-28 | `.venv\Scripts\python.exe -m pytest -q tests\integration\web\test_layout.py::test_suggestion_help_and_assignment_preview_are_collapsed` | **red**: 1 failed | Ожидаемо отсутствовала общая свёрнутая справка |
| 2026-11-28 | `.venv\Scripts\python.exe -m pytest -q tests\integration\web\test_layout.py tests\integration\web\test_app.py tests\integration\web\test_security.py tests\integration\adapters\storage\test_repository.py::test_context_apply_is_idempotent_and_block_preserves_manual_origin`; Ruff check/format для `test_layout.py` | **green**: 24 passed; Ruff pass | Два источника, формы, существующие web/security и идемпотентность применения; один существующий warning Starlette |
| 2026-11-28 | Browser smoke, отдельная синтетическая база на loopback | **pass**: 1280/900/375 px | В закрытом виде справка 22/22/22 px, предпросмотр 22/22/44 px; оба открываются Enter, горизонтальной прокрутки нет. Применение в тестовой базе сохранило источник и назначило тег; для нестандартного порта эмулирован `Origin: null` с действительным CSRF |
| 2026-11-28 | `.venv\Scripts\python.exe -m pytest -q tests\integration\web\test_layout.py` с тремя целевыми селекторами справки и статистики | **red**: 3 failed | Отсутствовали подробная справка и агрегаты preview |
| 2026-11-28 | `.venv\Scripts\python.exe -m pytest -q tests\integration\web\test_layout.py tests\integration\web\test_app.py tests\integration\web\test_security.py tests\unit\domain\test_tagging.py tests\integration\adapters\storage\test_repository.py::test_context_apply_is_idempotent_and_block_preserves_manual_origin`; `.venv\Scripts\python.exe -m ruff check src\telegram_knowledge_base\web\app.py tests\integration\web\test_layout.py`; `.venv\Scripts\python.exe -m ruff format --check src\telegram_knowledge_base\web\app.py tests\integration\web\test_layout.py`; `.venv\Scripts\python.exe -m mypy src` | **green**: 30 passed; Ruff/mypy pass | Статистика по двум источникам, точные границы порогов, пустой preview и существующие security/apply-контракты; один существующий warning Starlette |
| 2026-11-28 | Browser smoke, отдельная синтетическая база на loopback | **pass**: 1280/900/375 px | Закрытая справка 22/22/22 px, preview 22/22/44 px, таблица 159×249 px; Enter открывает блоки, горизонтальной прокрутки нет. При смене 35%→95% старый preview не меняется до анализа; переименование → повторный анализ → apply назначили тег четырём тестовым постам. Для нестандартного порта эмулирован `Origin: null` с действительным CSRF |
| 2026-11-28 | Пять целевых тестов разделения, сохранения кандидатов, устаревшего движка, перехода к правилам и численного примера | **red**: 4 failed, 1 passed | Не было отдельной вкладки, перенаправления и защиты pending proposals; вычисленный пример уже соответствовал движку |
| 2026-11-28 | `.venv\Scripts\python.exe -m pytest -q tests\integration\web\test_layout.py tests\integration\web\test_app.py tests\integration\web\test_security.py tests\unit\adapters\tagging\test_local_engine.py tests\integration\adapters\storage\test_repository.py::test_context_apply_is_idempotent_and_block_preserves_manual_origin` | **green**: 41 passed | Офлайн-тесты разделённых сценариев, точные пороги, навигация, CSRF/auth и сохранение pending; существующий warning Starlette |
| 2026-11-28 | Browser smoke, отдельная синтетическая база на loopback | **pass**: 1280/900/375 px | Нет горизонтальной прокрутки с открытыми справкой и правилами; списки редкости/уверенности 200×43/112×43 px, вкладки 1/1/3 строки. Enter открывает справку и правила; подготовка сохраняет pending и источник, apply назначил тег двум тестовым постам; создание/отключение/удаление правила сохраняет открытый редактор. Cookies синтетического localhost удалены |
| 2026-11-28 | Четыре точечных теста независимого поиска, сохранности preview, миграции и совместимости CLI | **red**: 3 failed, 1 passed | Поиск названий вычислял четыре назначения и скрывал прежний preview; схема 6 не различала типы запусков; CLI-контракт уже проходил |
| 2026-11-28 | Точечный HTML-контракт вкладок | **red**: 1 failed | Форма названий ещё содержала скрытый параметр порога назначений |
| 2026-11-28 | Web/layout/security, engine/domain, storage/database и CLI integration tests | **green**: 110 passed | Раздельные операции, пустой и применённый preview, два источника, миграция 6→7 и совместимый CLI; существующий warning Starlette |
| 2026-11-28 | `.venv\Scripts\python.exe -m pytest -q`; `.venv\Scripts\python.exe -m ruff check .`; `.venv\Scripts\python.exe -m ruff format --check .`; `.venv\Scripts\python.exe -m mypy src` | **green**: 223 passed; Ruff/mypy pass | Полный offline-набор после миграции и разделения анализа; один существующий warning Starlette |
| 2026-11-28 | Browser smoke, отдельная синтетическая база на loopback | **pass**: 1280/900/375 px | Справки открываются Enter; открытые блоки без горизонтальной прокрутки, вкладки 1/1/3 строки. Ширина справки базы 896/853/336 px, предложений и назначений — 896/816/299 px. Поиск названий сохранил старый preview; явный apply назначил тег одному тестовому посту и не изменил предложение. Источник сохранён; тестовая база и cookies удалены |
| 2026-11-28 | `sk-skill-creator\scripts\validate-user-skills.ps1` | **pass**: 21 skills, `RESULT: OK` | `sk-ui-web-interface` дополнен ограничением по смыслу вкладки и закрытой контекстной справкой для интерактивных отчётов |

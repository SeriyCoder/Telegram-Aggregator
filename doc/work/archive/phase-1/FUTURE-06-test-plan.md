# Test Plan — FUTURE-06 Планировщик обработки папки экспортов

| Field | Value |
| --- | --- |
| item | FUTURE-06 |
| memo | `doc/work/active/FUTURE-06-memo.md` |
| created | 2026-12-02 |
| state | green |

## Test Files

| Path | Runner | Covers |
| --- | --- | --- |
| `tests/unit/application/test_jobs.py` | pytest | Цикл «импорт → хештеги → анализ → preview/автотеги», режимы, исключения, выбор, пакетная обработка, лимит 50, отмена, ошибки источника, отметки времени (fake clock) |
| `tests/unit/application/test_importing.py` | pytest | `excluded_source_ids` / `selected_source_ids` у импорта папки: без сохранения и журнала, отдельный счётчик, исключённые не расходуют лимит 50 |
| `tests/unit/adapters/desktop/test_windows_schedule.py` | pytest | Аргументы `schtasks` для пяти частот, отключение без удаления, безопасная ошибка, состояния missing/ready/disabled/mismatch и следующий запуск по XML задания |
| `tests/integration/adapters/jobs/test_runner.py` | pytest | Общая блокировка `inbox-import.lock`, синхронный и фоновый запуск, сохранённая отмена, восстановление прерванного состояния |
| `tests/integration/adapters/storage/test_database.py` | pytest | Миграции 14→16 и 15→16 без потери публикаций/состояния задания; проверки текущей версии схемы обновлены на 16 |
| `tests/integration/adapters/storage/test_repository.py` | pytest | Настройки планировщика и валидация порогов, исключения после удаления источника, состояние задания и отмена |
| `tests/integration/web/test_app.py` | pytest + TestClient | Вкладка `/scheduler`, POST/redirect/GET выбранных значений, включение/отключение через fake-адаптер, запуск all/selected, busy, отмена, JSON-статус, предложение проверки без запуска по GET, выбор папки |
| `tests/integration/web/test_security.py` | pytest + TestClient | Auth/CSRF/Origin до любого OS-действия, отсутствие путей и сессий в странице/статусе |
| `tests/integration/test_entrypoint.py` | pytest | `jobs run`, `jobs run --scheduled` (выключено/включено), `--data-dir`, busy, `jobs status`, `jobs cancel`, без HTTP |

## Контракты, зафиксированные тестами

Реализация следует этим именам; при необходимости отклонения — запись в Deviations мемо.

- `domain/models.py`: `SchedulerFrequency` (StrEnum `QUARTER_HOUR="15m"`, `HOURLY="1h"`, `EVERY_6_HOURS="6h"`, `EVERY_12_HOURS="12h"`, `DAILY="24h"`; свойство `minutes`); `KnowledgeJobMode` (`PREVIEW="preview"`, `AUTOTAG="autotag"`); `SchedulerSettings(enabled, frequency, mode, minimum_confidence, minimum_suggestion_coverage)` с defaults выключено/1h/preview/0.65/0.05; `SchedulerExclusion(telegram_id, title | None)`; `KnowledgeJobState(job_id, origin=manual|scheduled, status, stage, started_at, updated_at, total_bytes, completed_bytes, total_files, completed_files, …счётчики imported_files, new_posts, sources_processed…)`; отчёт цикла со счётчиками `imported_files`, `excluded_files`, `error_files`, `remaining_files`, `new_posts`, `sources_processed`, `source_errors`, `applied_assignments`, `status` (`completed` / `completed_with_errors` / `cancelled`); `SourceCheckSummary(telegram_id, …, last_checked_at)`; `InboxImportReport.excluded_files`.
- `application/importing.py`: `import_export_inbox(..., excluded_source_ids=None, selected_source_ids=None)`; исключённые/невыбранные файлы не перечисляются в `files`, не сохраняются, не журналируются и не расходуют лимит.
- `application/jobs.py`: `run_knowledge_cycle(store, engine, inbox_dir, *, settings, extra_dirs=(), selected_source_ids=None, batch_until_exhausted=False, now, should_cancel=None)`; пустой выбор → `ValueError`; анализируются включённые неисключённые источники (scope `all`); перед каждым применением режим перечитывается из хранилища; применяется только preview этого цикла.
- Repository: `get_scheduler_settings`, `save_scheduler_settings` (ValueError на пороги вне [0, 1]), `set_schedule_enabled`, `list_scheduler_exclusions`, `set_scheduler_exclusions`, `get_knowledge_job_state`, `save_knowledge_job_state`, `request_knowledge_job_cancellation(job_id) -> bool`, `knowledge_job_cancellation_requested(job_id)`, `get_scheduler_check_times()` (`last_full_check_at`, `last_new_data_at`), `list_source_check_summaries()`.
- `adapters/jobs/runner.py`: `KnowledgeJobRunner(repository, engine, data_dir, now=...)` с `run_sync`, `start_background(selected_source_ids=None) -> job_id`, `join(timeout)`, `request_cancel() -> bool`, `recover_interrupted()`; `KnowledgeJobBusy`.
- `adapters/desktop/windows_schedule.py`: `WindowsTaskScheduler(run, python_executable, data_dir)` с `register(frequency)`, `disable()`, `status(frequency, now) -> ScheduleStatus(state, next_run_at)`; `ScheduleUnavailable`. Команда задания `"<pythonw>" -m telegram_knowledge_base jobs run --scheduled --data-dir "<dir>"`, без `/RU`, `/RP`, `/NP`, `/Z`.
- Web: `app.state.task_scheduler`, `app.state.knowledge_runner`, `app.state.folder_picker` заменяемы; маршруты `GET /scheduler`, `GET /scheduler/status`, `POST /scheduler/settings|enable|disable|run|cancel|import-directories/browse`.
- CLI: `jobs run [--scheduled] [--data-dir <абсолютный путь>]`, `jobs status`, `jobs cancel`; сообщение `Scheduled processing is disabled.`; busy → код 1 и «already running»; отчёт содержит `New posts: N`.
- Миграция 0015 использует `CREATE TABLE IF NOT EXISTS` и `INSERT OR IGNORE` строки настроек: существующий тест повторного прогона с версии 11 не удаляет новые таблицы. Миграция 0016 добавляет live-счётчики файлов/байтов и источник запуска к сохранённому заданию, сохраняя состояние версии 15.

## Happy Path

- Preview-цикл импортирует экспорт, готовит preview утверждённого тега и не назначает контекстные теги — `test_preview_cycle_imports_and_prepares_preview_without_context_assignments`.
- Автотеги применяют только preview текущего цикла, старый preview и предложения остаются нетронутыми, новые теги не создаются — `test_autotag_cycle_applies_only_its_own_preview_of_approved_tags`.
- Ручная пакетная проверка доводит 60 файлов до нуля, передаёт накопленный счётчик файлов/байтов и анализирует каждый источник один раз — `test_manual_full_cycle_drains_finite_backlog_and_tags_each_source_once`.
- Настройки сохраняются после POST/redirect/GET и перезапуска — `test_saved_scheduler_settings_survive_redirect_and_reload`, `test_scheduler_settings_persist_and_reject_invalid_thresholds`.
- Включение регистрирует задание с выбранной частотой и только затем разрешает запуск — `test_enable_registers_task_before_allowing_scheduled_runs`.
- Изменение частоты активного задания обновляет задание до повторного разрешения; ошибка оставляет расписание выключенным — `test_changing_enabled_schedule_frequency_re_registers_before_reenabling`, `test_failed_frequency_update_keeps_schedule_disabled_with_visible_error`.
- Плановый CLI-запуск использует зафиксированный каталог данных — `test_enabled_scheduled_run_uses_the_registered_data_directory`.
- Состояние цикла различает ручной и плановый запуск; live-прогресс сериализуется и безопасно возвращается защищённым status endpoint.

## Privacy and Credential Safety

| Check | Test name |
| --- | --- |
| Unauthenticated clients cannot access private content | `test_every_content_route_requires_authentication` (добавлены `/scheduler`, `/scheduler/status`), `test_scheduler_mutations_require_auth_csrf_and_origin_before_os_actions` |
| Credentials/session material are absent from responses, exceptions and logs | `test_scheduler_pages_do_not_expose_paths_or_telegram_session`, `test_scheduler_status_returns_only_safe_aggregates`, `test_failed_registration_raises_generic_error_without_command_output`, `test_source_failure_is_reported_without_stopping_other_sources`, `test_sync_cycle_records_safe_final_state`, `test_jobs_run_processes_exports_and_prints_only_safe_aggregates`, `test_scheduled_run_rejects_relative_data_directory_without_echo` |
| Session/configuration files are not web-served | `test_scheduler_pages_do_not_expose_paths_or_telegram_session` (нет пути базы, `knowledge.sqlite3`, `pythonw`, `.session`) |
| Simulated rate limits are respected without early retry or evasion | Не применимо: цикл не обращается к Telegram; CLI-задания не запускают HTTP — `_forbid_http` в тестах `jobs` |
| Tests use no live network or real Telegram session | Общий `prevent_network` из `tests/conftest.py`; Планировщик Windows, runner и диалог заменены fake-объектами; реальные задания не создаются |
| CSRF/Origin проверяются до вызова Планировщика Windows, runner и диалога | `test_scheduler_mutations_require_auth_csrf_and_origin_before_os_actions` |
| Задание Windows не хранит пароль и не повышает права | `test_register_builds_safe_schtasks_command_for_each_preset` |

## Edge And Degenerate Cases

| Case | Test name |
| --- | --- |
| Empty input: пустой выборочный набор не превращается в «все» | `test_empty_selection_is_refused_instead_of_processing_all`, `test_run_now_starts_all_or_exact_selection_without_changing_settings` |
| Single element: один выбранный канал при исключённом втором | `test_selected_check_processes_only_selected_allowed_sources`, `test_selected_sources_limit_import_to_exact_channels` |
| All values equal: пять одинаковых экспортов исключённого канала | `test_excluded_exports_do_not_consume_the_fifty_file_limit` |
| Maximum realistic size: 60 файлов — лимит 50 и пакетный остаток | `test_single_scheduled_cycle_keeps_the_fifty_file_limit`, `test_manual_full_cycle_drains_finite_backlog_and_tags_each_source_once` |
| No feasible solution: занятая блокировка, ошибка регистрации, недоступное задание | `test_cycle_refuses_to_start_while_import_lock_is_held`, `test_jobs_run_reports_busy_without_processing`, `test_run_now_reports_busy_without_starting_second_cycle`, `test_failed_registration_leaves_schedule_disabled_with_visible_error`, `test_status_reports_missing_task` |
| Переключение на preview во время цикла | `test_switching_to_preview_during_cycle_prevents_next_apply` |
| Запрос отмены виден при опросе статуса | `test_scheduler_status_exposes_requested_cancellation` |
| Отмена между источниками сохраняет готовое | `test_cancellation_stops_before_next_source_and_keeps_finished_work`, `test_cancel_request_is_stored_for_the_active_job`, `test_cancel_requests_stop_of_current_cycle_only` |
| Прерванный цикл не возобновляется | `test_interrupted_running_state_is_marked_without_resuming_work` |
| Несколько дней простоя, проверка без новых данных, выборочная проверка | `test_check_times_distinguish_full_selected_and_no_new_data_after_idle_days` |
| Исключение после удаления источника, заголовок неизвестен | `test_scheduler_exclusions_survive_source_deletion_with_unknown_title` |
| Изменённое или нечитаемое задание Windows | `test_status_reports_mismatch_for_changed_or_unreadable_task` |
| Отключение: сначала SQLite, затем Windows | `test_disable_clears_permission_before_disabling_windows_task` |
| Открытие после простоя без запуска по GET | `test_idle_scheduler_offers_manual_check_without_starting_on_get` |
| Невалидные частота, режим, пороги | `test_invalid_scheduler_settings_are_rejected_without_changes` |

## Deliberately Not Tested

| What | Why |
| --- | --- |
| Реальное создание задания в Планировщике Windows и вызов `schtasks.exe` | Не выполнялось: это меняет системный планировщик. Команды, состояния и ошибки регистрации проверены fake-адаптером; временное задание не оставлено |
| Пробуждение компьютера, поведение после перезагрузки/сна в самой Windows | Внешняя система; тесты проверяют только отсутствие флагов пробуждения/пароля и отсутствие догоняющего запуска в приложении |
| Измерения вёрстки 1280/900/375 px, polling `jobs-progress.js` и клавиатурный путь | Выполнено в реальном браузере на временной базе; числовые результаты записаны в Run Record |
| Точная формулировка всех справок и подсказок | Копирайтинг; тесты проверяют наличие ключевой фразы и закрытые по умолчанию `<details>` |
| Конкуренция двух процессов CLI одновременно | Покрыта через удерживаемую `AccountLock` той же блокировки; отдельный многопроцессный тест не добавляет доказательности |

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |
| 2026-12-02 | `.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider` | 73 failed, 403 passed | RED по ожидаемым причинам: нет `application.jobs`, `adapters.jobs`, `adapters.desktop.windows_schedule`, моделей `SchedulerFrequency`/`KnowledgeJobMode`/`KnowledgeJobState`, методов репозитория, kwargs импорта, маршрутов `/scheduler*` (404), команды `jobs`; 9 проверок версии схемы ждут 15 вместо 14; список защищённых маршрутов расширен. Синтаксических ошибок и ошибок фикстур нет |
| 2026-12-02 | `.venv\Scripts\python.exe -m ruff check .`; `ruff format --check .` | 5 × I001; формат чистый | I001 возникают только потому, что модули `application.jobs`, `adapters.jobs`, `adapters.desktop.windows_schedule` ещё не существуют и Ruff классифицирует их иначе; исчезнут после создания модулей |
| 2026-12-02 | `.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider` | GREEN: 480 passed | Полный офлайн-набор после реализации |
| 2026-12-02 | `.venv\Scripts\python.exe -m mypy src`; `.venv\Scripts\python.exe -m ruff check .`; `.venv\Scripts\python.exe -m ruff format --check .` | GREEN | mypy: 45 source files; Ruff: clean; format: 142 files |
| 2026-12-02 | Реальный браузер: временная база, страница `/scheduler`, synthetic export | GREEN | Импортирован 1 файл (1 364 байта), 2 публикации; polling показал завершённый цикл. POST/redirect/GET сохранил 6h + autotag + исключение, затем 12h + preview + снятое исключение. Расписание оставалось выключенным; временная база удалена |
| 2026-12-02 | Playwright: 1280×900, 900×900, 375×812; клавиатурный путь | GREEN | client/document width: 1265/1265, 885/885, 360/360; main: 1120, 885, 360 px; progress: 640, 640, 299 px; максимальная кнопка 42 px; нет горизонтальной прокрутки; 5/5 справок закрыты, Enter открывает справку. Реальное задание Windows не создавалось |
| 2026-12-02 | `.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider` | GREEN: 480 passed | Повторный полный офлайн-набор перед закрытием; 1 стороннее предупреждение Starlette/httpx |
| 2026-12-02 | `.venv\Scripts\python.exe -m mypy src`; `.venv\Scripts\python.exe -m ruff check .`; `.venv\Scripts\python.exe -m ruff format --check .` | GREEN | mypy: 45 source files; Ruff clean; 142 files already formatted |

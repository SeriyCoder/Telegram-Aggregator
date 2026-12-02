# Test Plan — FUTURE-22 Удаление источников и их данных

| Field | Value |
| --- | --- |
| item | FUTURE-22 |
| memo | `doc/work/active/FUTURE-22-memo.md` |
| created | 2026-12-02 |
| state | green |

## Test Files

| Path | Runner | Covers |
| --- | --- | --- |
| `tests/unit/application/test_sources.py` | pytest | Отклонение пустого выбора и неизвестных ID до обращения к удалению; дубликаты ID учитываются один раз |
| `tests/integration/adapters/storage/test_repository.py` | pytest | Счётчики preview; транзакционное удаление одного/нескольких источников; каскад данных, FTS5, повторный импорт того же hash и сохранность остальных данных |
| `tests/integration/web/test_app.py` | pytest | Preview без мутации, безопасные счётчики и подтверждённое удаление выбранных источников |
| `tests/integration/web/test_security.py` | pytest | Auth, CSRF и Origin для preview/confirm; приватный текст не раскрывается в ответе |
| `tests/integration/web/test_layout.py` | pytest | Доступный multi-select источников и явное подтверждение удаления на странице «Источники» |

## Happy Path

- Предварительно просмотреть один источник и несколько источников; проверить
  счётчики по каждому и суммарно, при этом база до подтверждения не меняется.
- Удалить выбранные источники одной операцией; проверить каскад связанных
  записей, актуальность FTS5 и возможность повторно импортировать прежний hash.
- Убедиться, что невыбранный источник, глобальный каталог тегов/правил,
  определения сборников и исходные файлы сохраняются.

## Privacy and Credential Safety (mandatory when tests.instructions.md requires it)

| Check | Test name |
| --- | --- |
| Unauthenticated clients cannot access private content | `test_source_deletion_routes_require_authentication` |
| Credentials/session material are absent from responses, exceptions and logs | `test_source_deletion_preview_is_read_only_and_shows_impact` verifies private post text is absent; no credentials/session fields are introduced |
| Session/configuration paths are not web-served | Existing `test_content_routes_do_not_serve_database_or_source_paths`; deletion adds no file-serving route |
| Simulated rate limits are respected without early retry or evasion | Не применимо: удаление не обращается к Telegram и не меняет retry |
| Tests use no live network or real Telegram session | Обеспечивает autouse fixture `prevent_network`; данные — синтетические и SQLite во временном каталоге |

## Edge And Degenerate Cases

| Case | Test name |
| --- | --- |
| Empty input | `test_source_deletion_rejects_empty_selection_without_storage_mutation` |
| Single element | `test_source_deletion_cascades_and_preserves_unselected_data` |
| All values equal | `test_duplicate_source_ids_are_counted_and_deleted_once` |
| Maximum realistic size | Предельный размер выбора не задан; тестируется удаление нескольких синтетических источников, throughput-порог не вводится |
| No feasible solution | `test_unknown_source_id_aborts_bulk_deletion_without_partial_changes`; unauthorized/invalid CSRF requests also leave data unchanged |

## Deliberately Not Tested

| What | Why |
| --- | --- |
| Автоматическое восстановление или резервное копирование | Вне утверждённого scope; данные экспортов не удаляются, а приложение не создаёт неучтённые копии приватной базы |
| Удаление отдельных постов или глобальных тегов | Не является частью FUTURE-22 |
| Скорость массового удаления на предельном архиве | Нет согласованного throughput-порога или лимита количества источников |
| Telegram rate-limit и реальная Telegram-сессия | Операция работает только с локальной SQLite |

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |
| 2026-12-02 | `& '.venv\Scripts\python.exe' -m pytest tests\unit\application\test_sources.py tests\integration\adapters\storage\test_repository.py tests\integration\web\test_app.py tests\integration\web\test_security.py tests\integration\web\test_layout.py --tb=short` | RED: 11 failed, 122 passed, 1 warning | Все 11 новых тестов падают по ожидаемому отсутствующему поведению: нет use-case и storage методов удаления, новые web POST-маршруты отвечают 404, а на странице нет multi-select. 122 связанных существующих теста проходят; ошибок сбора/синтаксиса нет. Единственное предупреждение — Starlette/httpx deprecation. |
| 2026-12-02 | `& '.venv\Scripts\python.exe' -m ruff check tests\unit\application\test_sources.py tests\integration\adapters\storage\test_repository.py tests\integration\web\test_app.py tests\integration\web\test_security.py tests\integration\web\test_layout.py`; `& '.venv\Scripts\python.exe' -m ruff format --check tests\unit\application\test_sources.py tests\integration\adapters\storage\test_repository.py tests\integration\web\test_app.py tests\integration\web\test_security.py tests\integration\web\test_layout.py` | GREEN | Ruff check прошёл; пять тестовых файлов отформатированы. |
| 2026-12-02 | `& '.venv\Scripts\python.exe' -m pytest tests\unit\application\test_sources.py tests\integration\adapters\storage\test_repository.py tests\integration\web\test_app.py tests\integration\web\test_security.py tests\integration\web\test_layout.py --tb=short` | GREEN: 133 passed, 1 warning | Целевые application/storage/web/layout проверки прошли; единственное предупреждение — Starlette/httpx deprecation. |
| 2026-12-02 | `& '.venv\Scripts\python.exe' -m pytest tests\integration\web\test_app.py::test_source_deletion_requires_explicit_server_confirmation --tb=short` | GREEN: 1 passed, 1 warning | Дополнительно подтверждено, что прямой POST без обязательного подтверждения получает отказ и не удаляет источники. |
| 2026-12-02 | `& '.venv\Scripts\python.exe' -m pytest --tb=short` | GREEN: 347 passed, 1 warning | Полный офлайн-набор прошёл; единственное предупреждение — Starlette/httpx deprecation. |
| 2026-12-02 | `& '.venv\Scripts\python.exe' -m mypy src` | GREEN | Нет ошибок в 37 исходных файлах. |
| 2026-12-02 | `& '.venv\Scripts\python.exe' -m ruff check .`; `& '.venv\Scripts\python.exe' -m ruff format --check .` | GREEN | Lint прошёл; 119 файлов уже отформатированы. |
| 2026-12-02 | Браузерный smoke: отдельная локальная SQLite-база с синтетическими экспортами; setup, preview двух источников, отказ без подтверждения, подтверждённое удаление | GREEN | На окнах 1280×900, 900×900 и 375×812 горизонтальной прокрутки нет; ширина preview-панели 1088/853/336 px соответственно. Справка изначально свёрнута и открывается Enter; обязательный checkbox блокирует отправку без подтверждения; после подтверждения список пуст. В тестовой БД было 3 публикации, приватный текст в preview не отображался. Временная база и сервер удалены/остановлены. |

# Test Plan — UI-01 Версионирование статических файлов интерфейса

| Field | Value |
| --- | --- |
| item | UI-01 |
| memo | `doc/work/active/UI-01-memo.md` |
| created | 2026-12-04 |
| state | green |

## Test Files

| Path | Runner | Covers |
| --- | --- | --- |
| `tests/integration/web/test_layout.py` | pytest | Версионированные адреса всех пяти статических файлов, `Cache-Control: no-cache`, смена версии только при изменении содержимого |
| `tests/integration/web/test_security.py` | pytest | Заголовки безопасности и ревалидация 304 у статики, отсутствие локальных путей в ответе |

## Happy Path

- `test_ui01_every_static_asset_uses_a_content_versioned_url`: после входа
  страницы `/`, `/imports`, `/scheduler`, `/sources`, `/tags` подключают
  `app.css`, `app.js`, `import-progress.js`, `jobs-progress.js`,
  `sources-list.js` только по адресам `/static/<имя>?v=<12 hex>`; каждый
  такой адрес отвечает 200 с `Cache-Control: no-cache`.
- `test_ui01_static_version_changes_only_when_file_content_changes`: на копии
  каталога статики два запуска приложения дают одинаковые версии; после
  изменения `app.css` меняется только его версия, `app.js` сохраняет свою, а
  отдаётся новое содержимое.
- `test_udr06_source_list_exposes_filters_and_selected_counts` (изменение по
  memo): скрипт `sources-list.js` подключается по версионированному адресу,
  а не по голому `/static/sources-list.js`.

## Privacy and Credential Safety (mandatory when tests.instructions.md requires it)

| Check | Test name |
| --- | --- |
| Unauthenticated clients cannot access private content | Не меняется: статика публична и не содержит данных; существующие тесты анонимного доступа `test_security.py` |
| Credentials/session material are absent from responses, exceptions and logs | `test_ui01_static_assets_keep_security_headers_and_revalidate` (нет «OneDrive» и имени пакета в ответе) |
| Session/configuration files are not web-served | Существующий `test_content_routes_do_not_serve_database_or_source_paths` (обход `/static/../`) остаётся зелёным |
| Simulated rate limits are respected without early retry or evasion | Не применимо: Telegram не затрагивается |
| Tests use no live network or real Telegram session | Все тесты используют `TestClient` с `OfflineEventLoop` |

## Edge And Degenerate Cases

| Case | Test name |
| --- | --- |
| Адрес без версии по-прежнему работает | `test_ui01_static_assets_keep_security_headers_and_revalidate` |
| Повторный запрос с ETag возвращает 304 без тела | `test_ui01_static_assets_keep_security_headers_and_revalidate` |
| Неизменённый файл сохраняет версию между запусками | `test_ui01_static_version_changes_only_when_file_content_changes` |
| CSP и `nosniff` сохраняются для статики | `test_ui01_static_assets_keep_security_headers_and_revalidate` |

## Deliberately Not Tested

| What | Why |
| --- | --- |
| Поведение конкретного браузера при `no-cache` | Проверяется вручную в браузере на шаге реализации |
| Изменение файла статики во время работы сервера | Версии вычисляются при запуске; правка требует перезапуска (`restart_gui.cmd`), как описано в memo |

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |
| 2026-12-04 | `python -B -m pytest -q -p no:cacheprovider tests/integration/web/test_layout.py tests/integration/web/test_security.py` | 4 failed, 67 passed, 3 deselected | RED по ожидаемой причине: шаблоны подключают статику без `?v=`; заглушка `_STATIC_DIR` без поведения |
| 2026-12-04 | `python -B -m pytest -q -p no:cacheprovider --tb=short`; `mypy src`; `ruff check`; `ruff format --check` | 565 passed, 26 deselected; mypy, ruff зелёные | GREEN после реализации `static_url` и `no-cache` |

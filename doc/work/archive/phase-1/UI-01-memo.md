# Memo — UI-01 Обновлённые CSS/JS после перезапуска GUI

| Field | Value |
| --- | --- |
| item | UI-01 |
| epic | UI |
| phase | Phase 1 - MVP |
| kind | behaviour |
| status | closed |
| created | 2026-12-04 |
| closed | 2026-12-04 |

## Problem

Шаблоны подключают статику по неизменным адресам (`/static/app.css`,
`/static/app.js`, `/static/sources-list.js`, `/static/import-progress.js`,
`/static/jobs-progress.js`), а ответы `/static` не содержат `Cache-Control`.
Браузер вправе эвристически кэшировать файл по `Last-Modified` и после
перезапуска GUI (в том числе через `restart_gui.cmd`) показывает новую HTML-
разметку со старым `app.css` или скриптом. Это подтверждено при браузерных
проверках UDR-01, UDR-06 и UDR-15 и при жалобе пользователя, что после
перезапуска «не видно разницы». Нужна гарантия, что после изменения файла
статики браузер загружает новую версию без ручной очистки кэша.

## Scope

**In scope**

- Адрес каждого файла статики в шаблонах получает версию — короткий хеш
  содержимого файла, вычисленный при запуске приложения
  (`/static/app.css?v=<хеш>`). Изменился файл — изменился адрес.
- Ответы `/static` получают `Cache-Control: no-cache`: браузер может хранить
  файл, но перед использованием перепроверяет его по `ETag`/`Last-Modified`
  (неизменный файл отдаётся ответом 304 без тела).
- Один помощник шаблонов для всех пяти подключений; адрес без версии
  продолжает работать.

**Out of scope** (at least two)

- Изменение loopback-адреса, аутентификации, CSP, CSRF или Origin-проверок.
- Сборщик фронтенда, переименование файлов по хешу, service worker или CDN.
- Кэширование HTML-страниц (они и так формируются на каждый запрос).
- Отслеживание изменений файлов во время работы без перезапуска (при обычной
  установке файлы меняются только при обновлении и перезапуске).

## Approach

При создании приложения для каждого файла каталога `web/static` вычисляется
SHA-256 содержимого; первые 12 шестнадцатеричных символов становятся версией.
В окружение Jinja добавляется глобальная функция `static_url(имя)`, которая
возвращает `/static/<имя>?v=<версия>`; для неизвестного имени — адрес без
версии. Все пять подключений в `base.html`, `imports.html`, `scheduler.html`
и `sources.html` используют её. Монтирование `/static` оборачивается так, чтобы
к каждому ответу добавлялся `Cache-Control: no-cache`; существующие проверки
безопасности (CSP, `nosniff`, отказ в выдаче файлов вне каталога) не меняются.
Это раздел спецификации о защищённом GUI (MVP-04): статика остаётся частью
приложения и доступна только по loopback.

**Rejected alternative:** `Cache-Control: no-store` для статики — надёжно, но
заставляет перекачивать CSS/JS на каждой странице и не решает уже
закэшированный эвристически старый файл так же явно, как новый адрес.

## Data / Schema Delta

| Entity / field | Change | Version or migration impact |
| --- | --- | --- |
| — | Нет изменений данных | Нет |

## Interface Delta

- Шаблоны: адреса статики вида `/static/<файл>?v=<12 hex>`.
- HTTP: ответы `/static/*` содержат `Cache-Control: no-cache`.
- Внутренний помощник `static_url` в окружении шаблонов.

## Privacy and Credential Safety

| Question | Answer |
| --- | --- |
| Is any Telegram credential or session material introduced, moved or exposed? | Нет: хешируются только файлы приложения из `web/static`. |
| Can an unauthenticated client reach any content-bearing route or file? | Нет: статика уже публична на loopback и не содержит пользовательских данных; ресурсы `resources/*.csv` и выход за каталог по-прежнему недоступны. |
| Does the change alter where local data or session files are stored? | Нет. |
| Could an error, log, template or response reveal secrets or private content? | Нет: версия — хеш публичного файла приложения, не пути пользователя. |
| Does the change affect rate-limit handling or remote connectivity? | Нет. |
| How it is proven by tests | Существующие проверки `/static/../…` и CSV остаются зелёными; новый тест подтверждает, что ответ статики сохраняет CSP и `nosniff` и не раскрывает путь установки. |

## Files

| Path | Change |
| --- | --- |
| `src/telegram_knowledge_base/web/app.py` | Версии файлов статики, помощник `static_url`, `Cache-Control: no-cache` для `/static`. |
| `src/telegram_knowledge_base/web/templates/base.html` | `app.css`, `app.js` через `static_url`. |
| `src/telegram_knowledge_base/web/templates/imports.html` | `import-progress.js` через `static_url`. |
| `src/telegram_knowledge_base/web/templates/scheduler.html` | `jobs-progress.js` через `static_url`. |
| `src/telegram_knowledge_base/web/templates/sources.html` | `sources-list.js` через `static_url`. |
| `tests/integration/web/test_layout.py` | Версионированные адреса на всех страницах; версия меняется вместе с содержимым; ожидание точного `src` для `sources-list.js` учитывает версию. |
| `tests/integration/web/test_security.py` | Заголовки ответа статики. |
| `README.md`, `doc/spec/telegram-knowledge-base.md` | Обновление стилей после перезапуска без очистки кэша. |

## Definition of Done

- [x] Tests written first and seen red
- [x] Mandatory privacy and credential safety tests present where applicable
- [x] Suite, type check and lint green
- [x] Domain Risk hard rules respected
- [x] Spec and project brief synced
- [x] Браузер: после изменения `app.css` и перезапуска временного сервера
  страница применяет новое правило без очистки кэша; повторная загрузка
  неизменного файла отвечает 304
- [x] Deviations recorded

## Open Questions

1. Чем версионировать — хешем содержимого или версией пакета? —
   **Recommendation:** хешем содержимого: меняется ровно тогда, когда меняется
   файл, и работает при запуске из исходников без смены версии пакета.
2. Нужно ли дополнительно `no-cache`, если адрес уже версионирован? —
   **Recommendation:** да: страницы, уже открытые со старым адресом, и
   любые будущие подключения без помощника всё равно перепроверят файл;
   стоимость — один ответ 304 без тела.
3. Пересчитывать хеш на каждый запрос? — **Recommendation:** нет, один раз при
   запуске: файлы приложения меняются только при обновлении, а обновление
   всегда сопровождается перезапуском (`restart_gui.cmd`).

## Deviations

Рекомендации по UI-01 одобрены пользователем заранее 2026-12-04 («approved, na
polnosju samostojatelnouju raboto do isplonenija UI-01»); memo переводится в
`approved` в том же автономном цикле.

| Step | Deviation | Reason |
| --- | --- | --- |
| 3-implement | `Cache-Control: no-cache` добавляется в существующем middleware `security_headers` по префиксу пути `/static/`, а не обёрткой `StaticFiles`. | Тот же результат меньшим кодом: middleware уже обрабатывает каждый ответ, включая 304 и 404 статики. |
| 2-tests | Тест версионированных адресов дополнительно обходит `/tags`. | Расширение покрытия; поведение не меняется. |
| 3-implement | Браузерная проверка: временный сервер `127.0.0.1:18978` с копией статики. Исходный `app.css?v=a72adf53ae1f` — 200, `Cache-Control: no-cache`, повтор с `If-None-Match` — 304. После добавления правила и перезапуска обычный переход загрузил `app.css?v=9b43505d170b`, правило применилось (`outline: solid rgb(255, 0, 128)`), горизонтальной прокрутки нет. | Проверка Definition of Done; временные данные и скрипт удалены. |
| 4-close | Таблица Files совпадает с изменёнными файлами; в `app.py` добавлена заглушка `_STATIC_DIR` уже на шаге тестов (без поведения). Повторный прогон: 565 passed, 26 deselected; mypy, ruff check и format зелёные. | Сверка при закрытии. |

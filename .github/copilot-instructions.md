# Telegram Knowledge Base — Project Brief

## Start Here

1. Read [STATUS.md](../doc/work/STATUS.md).
2. If `active_memo` is set, read that memo.

## What This Is

Локальная персональная база знаний для публикаций из выбранных пользователем
Telegram-каналов: сбор, простая фильтрация, поиск и закладки через
адаптивный веб-интерфейс. Это не бот для публикаций, не сервис массового
скрейпинга и не облачный продукт. Локальная основа MVP-01 создана; MVP-02
реализует импорт публикаций каналов из официального JSON-экспорта Telegram
Desktop (команда `import`), MVP-05 узко добавляет исходные посты канала из
экспорта связанной группы обсуждения, не сохраняя комментарии и участников.
MVP-03 добавляет локальные пользовательские теги, буквальные правила
отбора/автотегирования, закладки и FTS5-поиск без AI, сети и вывода текста в
CLI. Прямой API-доступ остаётся заблокированным — он требует поддержки
спонсированных сообщений и вынесен в отдельный будущий пункт. Веб-интерфейс
MVP-04 запускается только на localhost через `scripts/start_gui.ps1`:
аутентификация, лента, поиск, теги, правила, закладки и источники; LAN, CDN и
публичный deployment не включаются. FUTURE-04 добавляет единый каталог тегов,
локальные контекстные предложения, preview/apply и независимое provenance
ручного, правилового и контекстного назначения; анализ не использует сеть,
скачиваемую модель, Telegram-сессию или scheduler. FUTURE-10 расширяет
каталог поиском, метаданными, локальным импортом предложений и проверяемыми
основаниями, не назначая теги постам автоматически. FUTURE-06 запускает
локальную обработку экспортов, которые пользователь обновляет самостоятельно,
по явному ручному действию или выключенному по умолчанию заданию Windows; новых
сообщений из Telegram приложение не получает. Целевой продукт —
устанавливаемое приложение для одного Windows-компьютера; телефон, мобильная
версия и удалённый доступ вне текущего плана (порядок работ — в backlog).

## Repository Map

| Path | Read this when… |
| --- | --- |
| `README.md` | You need installation, local run or validation commands |
| `doc/spec/telegram-knowledge-base.md` | You need required behaviour or acceptance checks |
| `doc/backlog.md` | You need the next item or want to file a new one |
| `doc/work/STATUS.md` | You need the current item and stage |
| `doc/work/README.md` | You need the loop, file naming or lifecycle |
| `doc/work/templates/` | You are writing a memo, test plan or audit |
| `doc/work/active/` | You are continuing the item in flight |
| `doc/work/archive/` | You need the reasoning behind a closed item |
| `doc/work/audits/` | You need past drift findings |
| `doc/reference/` | You need approved input data, e.g. the 3-level tag taxonomy for FUTURE-25 |
| `.github/skills/` | You are running a loop step — complete step definitions and `/` commands |
| `.github/instructions/` | You need path-scoped rules |
| `src/telegram_knowledge_base/` | You are changing application layers: domain, use cases, adapters or web |
| `src/telegram_knowledge_base/adapters/desktop/` | You are changing local Windows desktop integrations such as native folder dialogs and scheduled tasks |
| `src/telegram_knowledge_base/adapters/jobs/` | You are changing the serialized local knowledge-processing runner |
| `src/telegram_knowledge_base/adapters/tagging/` | You are changing the local offline contextual tag engine |
| `src/telegram_knowledge_base/resources/` | You are changing bundled local taxonomy and dictionary CSV data |
| `src/telegram_knowledge_base/web/templates/` | You are changing server-rendered pages or fragments |
| `tests/` | You are adding offline unit or integration tests |
| `data/` (planned, local runtime data) | You are handling the local database or other persistent user data |

## The Loop

| Step | Command |
| --- | --- |
| Memo | `/1-memo <ID>` |
| Tests (red) | `/2-tests` |
| Implement (green) | `/3-implement` |
| Close | `/4-close` |
| Audit | `/5-audit` |

## Non-Negotiable

1. **Privacy and Credential Safety** — Telegram credentials, session material and collected content stay local and are never exposed to unauthenticated clients.
2. Collection is read-only; do not send messages, automate channel discovery or bypass Telegram access and rate limits.
3. Keep Telegram, filtering, storage and web delivery in separate layers; web handlers never receive the Telegram session.
4. Network-dependent tests are forbidden; replace external services with test adapters.
5. The MVP GUI is loopback-only. Do not add LAN binding, a tunnel provider or public deployment without a separate approved backlog item.
6. The GUI command starts an authenticated loopback-only server on `127.0.0.1:8765`. The default CLI initialization command remains local and does not start HTTP.

## Environment

PowerShell 5.1: chain with `;`, never `&&`. Git belongs to the user — never run
it; suggest commands as text.

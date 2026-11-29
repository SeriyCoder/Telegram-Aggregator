# Memo — FUTURE-07 Удобный вход на доверенном компьютере

| Field | Value |
| --- | --- |
| item | FUTURE-07 |
| epic | FUTURE |
| phase | Phase 1 - MVP |
| kind | behaviour |
| status | approved |
| created | 2026-11-29 |
| approved | 2026-11-29 |
| closed | 2026-11-29 |

## Problem

Сейчас вход в локальный GUI требует повторно вводить пароль после окончания
12-часовой сессии, а восстановить доступ без ручного вмешательства в SQLite
нельзя; нужен ограниченный opt-in режим доверенного браузера и безопасный
локальный сброс пароля, не затрагивающий базу знаний.

## Scope

**In scope**

- Необязательный checkbox «Запомнить этот браузер» на форме входа. Без него
  сохраняется текущий срок сессии 12 часов; при явном выборе срок увеличивается
  до 30 дней и отражается как в серверной записи, так и в cookie.
- Отзыв активной сессии через существующий выход; локальный сброс пароля
  отзывает все сессии, заменяет только password verifier и сохраняет публикации,
  теги, закладки, правила, источники и историю импортов.
- Отдельный double-click Windows launcher для сброса пароля: пароль и повтор
  вводятся скрыто в локальной консоли, не передаются в аргументах процесса,
  переменных окружения, launcher или исходном коде.
- Сброс выполняется при остановленном GUI и под существующей блокировкой
  web-сервера; пароль остаётся минимум 12 символов, verifier формируется
  существующим password-hashing адаптером.
- Content routes остаются защищёнными; не добавляются постоянные bypass,
  публичный reset route или передача пароля по сети.
- Инструкция и спецификация описывают вход, remembered-срок и локальный reset.

**Out of scope**

- Удалённый доступ, LAN binding, multi-user режим и восстановление через email.
- Хранение пароля, токена или секрета в launcher, конфигурации, CLI-аргументах
  либо окружении.
- Просмотр и управление списком устройств/браузеров; идентификация браузера по
  fingerprint, IP-адресу или иным характеристикам.
- Сброс базы данных, экспорт/импорт пароля или изменение данных предметной
  области при смене verifier.

## Approach

В разделе спецификации о localhost-аутентификации вход остаётся
однопользовательским и локальным. Явно выбранный checkbox задаёт TTL 30 дней для
того же opaque случайного session token; обычный вход сохраняет действующие
12 часов. В обоих случаях SQLite хранит только hash токена и срок действия,
cookie остаётся `HttpOnly` и `SameSite=Strict`, а выход удаляет только текущую
запись сессии.

Команда локального reset принимает пароль через скрытый интерактивный ввод и
подтверждение, вызывает существующую проверку минимальной длины и password
hashing. Перед изменением она получает lock `web-server.lock`, чтобы не
перезаписывать auth-данные работающего GUI; операция транзакционно заменяет
verifier и удаляет все web-сессии. Новая миграция не требуется: `web_sessions`
уже хранит expiry, а `web_auth` — один verifier. README уточняет, что
непосредственный reset выполняется только на компьютере с закрытым GUI, и
обновляет устаревшую ссылку на версию схемы 8.

**Rejected alternative:** хранить пароль или долгоживущий session token в
launcher/настройках удобнее, но это превращает файл или локальный профиль в
повторно используемый секрет и нарушает границу конфиденциальности.

## Data / Schema Delta

| Entity / field | Change | Version or migration impact |
| --- | --- | --- |
| `web_sessions.expires_at` | TTL задаётся для каждой создаваемой сессии; отдельный флаг remembered не нужен | Без миграции: поле уже существует |
| `web_auth.verifier` и `web_sessions` | Локальный reset заменяет verifier и удаляет сессии в одной транзакции | Существующие публикации и связанные данные не меняются |

## Interface Delta

- Login: необязательный checkbox «Запомнить этот браузер»; unchecked оставляет
  текущие 12 часов, checked задаёт 30 дней.
- CLI: `reset-password` без парольных аргументов; скрытый ввод и подтверждение.
- Windows: `scripts/reset_password.cmd` для запуска двойным щелчком; требует
  установленное локальное окружение и закрытый GUI.
- Web: существующий `/logout` отзывает текущую сессию; reset отзывает все
  сессии. Новые content routes не добавляются.

## Privacy and Credential Safety

| Question | Answer |
| --- | --- |
| Is any Telegram credential or session material introduced, moved or exposed? | Нет: меняется только локальная web-аутентификация; Telegram credential/session не затрагиваются. |
| Can an unauthenticated client reach any content-bearing route or file? | Нет: content routes остаются за текущей проверкой opaque session; reset доступен только локальной консоли при остановленном GUI. |
| Does the change alter where local data or session files are stored? | Нет: используется текущая SQLite внутри проверенного `data_dir`; plaintext секреты и новые файлы с учетными данными не создаются. |
| Could an error, log, template or response reveal secrets or private content? | Нет: формы и консоль не возвращают пароль; CLI, process arguments, environment и logs содержат только безопасный результат операции. |
| Does the change affect rate-limit handling or remote connectivity? | Нет: действие локальное, без сетевых вызовов и изменения bind `127.0.0.1`. |
| How it is proven by tests | Тесты проверяют оба TTL, hash-only session storage, отзыв текущей и всех сессий, недоступность content routes без входа, отсутствие пароля в выводе/логах/аргументах и сохранность posts/tags/bookmarks/rules после reset; anti-network fixture остаётся включён. |

## Files

| Path | Change |
| --- | --- |
| `src/telegram_knowledge_base/application/auth.py` | Срок remembered-сессии и use case сброса verifier с отзывом всех сессий |
| `src/telegram_knowledge_base/application/ports.py` | TTL сессии и атомарная операция замены verifier/отзыва сессий |
| `src/telegram_knowledge_base/adapters/storage/repository.py` | Поддержка заданного expiry и транзакционный локальный reset |
| `src/telegram_knowledge_base/__main__.py` | `reset-password`, интерактивный ввод без секретов в аргументах |
| `src/telegram_knowledge_base/web/app.py` | Checkbox и согласованный срок cookie/session |
| `src/telegram_knowledge_base/web/templates/login.html` | Явный opt-in «Запомнить этот браузер» |
| `src/telegram_knowledge_base/web/static/app.css` | Компактное отображение checkbox согласно существующим стилям формы |
| `scripts/reset_password.cmd` | Новый launcher для двойного щелчка |
| `tests/unit/application/test_auth.py` | Проверки reset и сроков сессии на application boundary |
| `tests/integration/adapters/storage/test_repository.py` | Атомарность reset, expiry и сохранение пользовательских данных |
| `tests/integration/test_entrypoint.py` | CLI reset, prompt и отсутствие вывода секретов |
| `tests/integration/web/test_app.py` | Remember checkbox и сроки cookie/session |
| `tests/integration/web/test_security.py` | Auth/content-route границы и защита ошибок reset |
| `README.md` | Инструкция запоминания браузера и локального сброса; актуальная schema version |
| `doc/spec/telegram-knowledge-base.md` | Требования к доверенной сессии, отзыву и восстановлению |

## Definition of Done

- [x] Tests written first and seen red
- [x] Mandatory privacy and credential safety tests present where applicable
- [x] Suite, type check and lint green
- [x] Domain Risk hard rules respected
- [x] Spec and project brief synced
- [x] Deviations recorded

## Decisions

1. **Запоминание браузера:** утверждено — обычная сессия действует 12 часов;
   срок 30 дней включается только явным выбором checkbox.
2. **Отзыв сессий:** утверждено — «Выйти» отзывает текущую сессию, локальный
   сброс пароля отзывает все сессии; отдельная страница устройств не нужна.

## Deviations

| Step | Deviation | Reason |
| --- | --- | --- |
| `/3-implement` | Добавлены scoped CSS-правила для checkbox и отказ от reset без интерактивной консоли | Общие стили растягивают form input на всю ширину; отказ без TTY предотвращает fallback `getpass`, при котором ввод может отображаться |
| `/4-close` | `.github/copilot-instructions.md` не изменён. | Добавлен launcher в существующий каталог `scripts/`, новых каталогов репозитория нет; Repository Map не требует обновления. |

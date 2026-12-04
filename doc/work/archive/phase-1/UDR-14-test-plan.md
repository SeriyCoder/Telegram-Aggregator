# Test Plan — UDR-14 Постоянные правила внутри ленты

| Field | Value |
| --- | --- |
| item | UDR-14 |
| memo | `doc/work/active/UDR-14-memo.md` |
| created | 2026-12-04 |
| state | green |

## Test Files

| Path | Runner | Covers |
| --- | --- | --- |
| `tests/integration/web/test_layout.py` | pytest | Навигация, закрытое управление и видимые активные правила. |
| `tests/integration/web/test_app.py` | pytest | CRUD, сохранение фильтра, точные составы снимка и обновлённого сборника, импорт и безопасные ошибки. |
| `tests/integration/web/test_security.py` | pytest | Аутентификация, CSRF и Origin для всех трёх действий правил. |

## Happy Path

- Создание, отключение, включение и удаление правила возвращают к открытому
  разделу, сохраняя поиск и выбранный источник ленты.
- Проверка множества ID публикаций различает неизменный снимок и следующий
  пересчёт сборника; новая публикация сохраняется при включённом исключении.

## Privacy and Credential Safety

| Check | Test name |
| --- | --- |
| Неавторизованный доступ и POST запрещены | `test_every_content_route_requires_authentication`, `test_udr14_rule_mutations_keep_auth_csrf_and_origin_protection`. |
| Учётные данные не отражаются в ответах и логах | Существующий `test_login_setup_and_errors_do_not_echo_sentinel_secrets`; `test_udr14_invalid_rule_shows_safe_error_without_mutation`. |
| Файлы сессии и конфигурации не обслуживаются | Существующий `test_content_routes_do_not_serve_database_or_source_paths`; статические пути не меняются. |
| Rate limit и повторы | Не относятся: Telegram и сетевой доступ не меняются. |
| Нет живой сети и сессии Telegram | Offline TestClient, SQLite и синтетические записи; браузер с изолированной базой. |

## Edge And Degenerate Cases

| Case | Test name |
| --- | --- |
| Пустая фраза и неверный тип | `test_udr14_invalid_rule_shows_safe_error_without_mutation`. |
| Одно правило | `test_udr14_rule_crud_preserves_feed_filter_and_snapshot_semantics`. |
| Совпадающие/несколько правил | Существующий `test_filter_include_rules_are_or_and_exclude_is_applied_after`. |
| Много правил | Нет изменения лимита или алгоритма обработки; адаптивная проверка в браузере. |
| Отсутствие результата | Неподходящие публикации и неавторизованный запрос проверяются функциональными и security тестами. |

## Deliberately Not Tested

| What | Why |
| --- | --- |
| Фильтрация до сохранения | Явно вне объёма; тест подтверждает, что публикация сохраняется. |
| Настоящий Telegram и Windows scheduler | Изменение полностью локально; внешние вызовы запрещены. |

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |
| 2026-12-04 | `.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --tb=no` | red | 4 failed, 518 passed, 26 deselected. Старый пункт меню и редирект остаются, неверный тип и пустая фраза вызывают ValueError вместо безопасной ошибки. Security-проверка проходит. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --tb=short` | green | 522 passed, 26 deselected; type check и оба Ruff check зелёные. |
| 2026-12-04 | Изолированный браузер | green | Создание, отключение, включение и удаление меняют состав ленты и сохраняют поиск. Управление открывается клавишей Enter. Раскрытый раздел: 1049×253, 813×253 и 306×492 px при ширине окна 1280, 900 и 375 px; горизонтального переполнения нет. Отдельно в Edge при настоящем масштабе 200% синтетический снимок и форма помещаются без видимой горизонтальной прокрутки; масштаб возвращён к 100%. |
| 2026-12-04 | `/4-close`: полный pytest, mypy, Ruff check и format check | green | 522 passed, 26 deselected; проверки типов, lint и форматирования прошли. |

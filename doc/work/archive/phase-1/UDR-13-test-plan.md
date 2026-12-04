# Test Plan — UDR-13 Стабильная навигация и статус проверки

| Field | Value |
| --- | --- |
| item | UDR-13 |
| memo | `doc/work/active/UDR-13-memo.md` |
| created | 2026-12-04 |
| state | green |

## Test Files

| Path | Runner | Covers |
| --- | --- | --- |
| `tests/integration/web/test_layout.py` | pytest | Текущий раздел на основных и вложенных страницах, текущая вкладка тегов. |
| `tests/integration/web/test_app.py` | pytest | Обе ветви существующего индикатора на защищённых страницах. |
| `tests/integration/web/test_security.py` | pytest | Страницы и индикатор недоступны без входа. |

## Happy Path

- Все основные адреса и вложенные страницы отмечают ровно одну текущую ссылку.
- Старая и свежая проверки дают одинаковое сообщение на всех страницах.

## Privacy and Credential Safety

| Check | Test name |
| --- | --- |
| Контент и статус недоступны без входа | `test_udr13_scheduler_status_does_not_expose_protected_pages_without_login`, существующий `test_every_content_route_requires_authentication`. |
| Секреты не появляются в ответах и логах | Существующий `test_login_setup_and_errors_do_not_echo_sentinel_secrets`; индикатор содержит только вычисленный признак. |
| Локальные файлы не обслуживаются | Существующий `test_content_routes_do_not_serve_database_or_source_paths`. |
| Rate limit | Не применяется: Telegram и повторные запросы не меняются. |
| Без сети и сессии Telegram | Offline TestClient, временная база и синтетические данные. |

## Edge And Degenerate Cases

| Case | Test name |
| --- | --- |
| Проверки ещё не было | `test_udr13_scheduler_check_status_is_consistent_across_protected_pages`. |
| Свежая проверка | Тот же тест с записью успешной проверки. |
| Вложенные страницы и совместимый адрес | `test_udr13_current_section_and_subnavigation_are_semantically_identified`. |
| Нет доступа | `test_udr13_scheduler_status_does_not_expose_protected_pages_without_login`. |

## Deliberately Not Tested

| What | Why |
| --- | --- |
| Настоящий Telegram и Windows scheduler | Работа внешних интеграций не меняется. |

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |
| 2026-12-04 | `.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --tb=short` | red | 2 failed, 523 passed, 26 deselected: нет текущей ссылки `aria-current` и общего индикатора; проверка приватности проходит. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --tb=short` | green | 525 passed, 26 deselected; предупреждение Starlette о переходе с `httpx` на `httpx2`. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -B -m mypy src` | green | 46 файлов, ошибок нет. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -B -m ruff check --no-cache .` | green | Замечаний нет. |
| 2026-12-04 | `.\.venv\Scripts\python.exe -B -m ruff format --check --no-cache .` | green | 166 файлов соответствуют формату. |

## Браузерная проверка

Синтетические read-only снимки всех шести разделов в обоих состояниях
индикатора («Требуется проверка» и «Проверка актуальна»), 12 страниц на
каждую ширину:

| Viewport | Координаты 7 ссылок одинаковы на всех 12 страницах | Высота шапки | Горизонтальное переполнение | Прокрутка до конца |
| --- | --- | --- | --- | --- |
| 1280 px | да; «Лента» 537,13 61×34 … «Выйти» 1120,13 65×34 | 84 px | нет | работает |
| 900 px | да; «Лента» 221,13 … «Выйти» 804,13 | 84 px | нет | работает |
| 375 px | да; три строки ссылок, «Лента» 16,45 … «Выйти» 16,118 | 190 px | нет | работает |

Каждая страница отмечает ровно один текущий пункт своего раздела. Индикатор
при 1280 px — отдельная строка, 126×20 px при старой и 127×20 px при свежей
проверке; основные ссылки не сдвигаются. Текущий пункт выделен фоном
`rgb(52,68,95)` и рамкой `rgb(157,188,245)`; вес шрифта 600 у всех ссылок, поэтому
выделение не меняет ширину. Tab переводит фокус на «Лента» с жёлтой рамкой
`rgb(253,176,34)` 2.67 px. Ранее в Edge при масштабе 200% (около 375 CSS px)
координаты совпали между страницами и фокус был виден. Временные серверы
остановлены, синтетические данные и скрипт удалены.

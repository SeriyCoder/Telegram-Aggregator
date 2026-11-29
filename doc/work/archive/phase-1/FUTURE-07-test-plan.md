# План тестирования — FUTURE-07 Удобный вход на доверенном компьютере

| Поле | Значение |
| --- | --- |
| item | FUTURE-07 |
| memo | `doc/work/archive/phase-1/FUTURE-07-memo.md` |
| created | 2026-11-29 |
| state | green |

## Почему нет новых тестов

Не применимо: memo имеет `kind: behaviour` и меняет аутентификацию,
хранилище, CLI и веб-интерфейс. Для этих изменений добавляются реальные
падающие тесты.

## Файлы тестов

| Путь | Runner | Покрытие |
| --- | --- | --- |
| `tests/unit/application/test_auth.py` | pytest | TTL обычной и доверенной сессии; смена пароля и отзыв всех сессий |
| `tests/integration/adapters/storage/test_repository.py` | pytest | Заданный срок хранения, атомарный reset, сохранность данных базы знаний |
| `tests/integration/test_entrypoint.py` | pytest | Локальная команда reset, скрытый ввод, подтверждение, lock и отсутствие секрета в выводе |
| `tests/integration/web/test_app.py` | pytest | Checkbox и согласованные сроки cookie и серверной сессии |
| `tests/integration/web/test_security.py` | pytest | Локальные файлы не обслуживаются вебом; доступ к private content требует входа |

## Основные сценарии

- Обычный вход задаёт срок 12 часов; opt-in «Запомнить этот браузер» — 30 дней
  и для cookie, и для записи в SQLite.
- Локальный reset заменяет verifier, отзывает все web-сессии и оставляет
  источники, публикации, теги, правила, закладки и историю импортов.
- CLI запрашивает пароль дважды через скрытый ввод; совпавший пароль принимается,
  несовпавший отклоняется без изменения состояния.
- Reset использует `web-server.lock`; при занятом lock пароль не запрашивается,
  verifier и сессии остаются без изменений.
- CLI отказывается от reset без интерактивной консоли, чтобы пароль не мог
  перейти в режим ввода с возможным отображением символов.
- Выход по-прежнему отзывает только текущую сессию.

## Privacy and Credential Safety

| Проверка | Тест |
| --- | --- |
| Неавторизованный клиент не читает private content | `test_every_content_route_requires_authentication` |
| Пароли и session material отсутствуют в ответах, ошибках и выводе CLI | `test_login_setup_and_errors_do_not_echo_sentinel_secrets`; `test_password_reset_is_local_and_never_echoes_the_password`; `test_password_reset_rejects_mismatched_confirmation_without_changes`; `test_password_reset_refuses_noninteractive_input` |
| Локальные файлы и исходники не отдаются вебом | `test_content_routes_do_not_serve_database_or_source_paths` |
| Лимиты Telegram соблюдаются | Неприменимо: Telegram-вызовы и retry-поведение не меняются |
| Нет live network и настоящей Telegram-сессии | Общая autouse-фикстура `prevent_network` в `tests/conftest.py`; новые тесты работают с локальной SQLite и synthetic значениями |

## Граничные и вырожденные случаи

| Случай | Тест |
| --- | --- |
| Пустой ввод | `test_invalid_reset_password_does_not_change_verifier_or_sessions` |
| Один элемент | `test_password_reset_preserves_knowledge_data` проверяет отзыв единственной сессии |
| Одинаковые значения | Не применимо: сравниваются пароль и его подтверждение, а не набор значений |
| Максимальный размер | Не применимо: поведение не обрабатывает коллекции пользовательского размера |
| Нет допустимого решения | `test_password_reset_rejects_mismatched_confirmation_without_changes`; `test_password_reset_requires_the_web_server_lock` |

## Намеренно не тестируется

| Что | Причина |
| --- | --- |
| Управление списком устройств/браузеров | Исключено из scope; идентификаторы устройств не собираются |
| Удалённое восстановление пароля | Нет email, сетевого reset endpoint или удалённого доступа |
| Изменение Telegram rate limits | FUTURE-07 не обращается к Telegram |

## Запись запуска

| Дата | Команда | Результат | Примечания |
| --- | --- | --- | --- |
| 2026-11-29 | `.\.venv\Scripts\python.exe -m pytest` | RED: 13 failed, 242 passed | Все 13 новых проверок падают на отсутствующем поведении FUTURE-07; 242 существующих теста проходят. Ошибок сбора/синтаксиса нет. |
| 2026-11-29 | `.\.venv\Scripts\python.exe -m pytest -q` | GREEN: 256 passed | Полный набор, включая добавленную проверку отказа от интерактивного сброса без TTY; одно предупреждение Starlette/httpx. |
| 2026-11-29 | `.\.venv\Scripts\python.exe -m mypy src` | GREEN | `Success: no issues found in 36 source files`. |
| 2026-11-29 | `.\.venv\Scripts\python.exe -m ruff check .` | GREEN | Все проверки lint пройдены. |
| 2026-11-29 | `.\.venv\Scripts\python.exe -m ruff format --check .` | GREEN | 105 файлов уже отформатированы. |
| 2026-11-29 | `.\.venv\Scripts\python.exe -m pytest -q` | GREEN: 256 passed | Повторный close-gate; одно предупреждение Starlette/httpx. |
| 2026-11-29 | `.\.venv\Scripts\python.exe -m mypy src` | GREEN | Повторный close-gate: 36 source-файлов без ошибок. |
| 2026-11-29 | `.\.venv\Scripts\python.exe -m ruff check .` | GREEN | Повторный close-gate: ошибок lint нет. |
| 2026-11-29 | `.\.venv\Scripts\python.exe -m ruff format --check .` | GREEN | Повторный close-gate: 105 файлов отформатированы. |

# Test Plan — FUTURE-13 Совместная работа нескольких источников

| Field | Value |
| --- | --- |
| item | FUTURE-13 |
| memo | `doc/work/active/FUTURE-13-memo.md` |
| created | 2026-12-02 |
| state | not-applicable |

## Why No New Tests (kind: research only)

Утверждённое memo `kind: research`: пункт проверяет уже реализованный
сквозной сценарий и создаёт только документы. Изменения в `src/` и `tests/`
запрещены этим пунктом; новые падающие тесты не выражали бы новый контракт и
были бы искусственными. Полный suite записывается как baseline до локальной
проверки.

## Run Record

| Date | Command | Result | Notes |
| --- | --- | --- | --- |
| 2026-12-02 | `.\.venv\Scripts\python.exe -m pytest -q` | Baseline: GREEN, 306 passed, 1 warning (26.97 s) | Полный существующий офлайн-suite прошёл до исследования. Единственное предупреждение — существующее Starlette deprecation warning для `httpx`; новых тестов не добавляли. |
| 2026-12-02 | In-process synthetic scenario: Telegram JSON parser/import, temporary SQLite, authenticated ASGI TestClient | GREEN | Три синтетических экспорта: импорт добавил 2/1/2 поста, повторные импорты — 0; перекрывающийся ID сохранил первую версию, одинаковый ID в двух источниках остался двумя записями. Проверены точные FTS/source/date результаты, ручной tag boundary, auth redirect, выбор обоих источников в форме, отдельные previews, изолированное apply и повторное применение без дублей. Целевые пары контекстного тега: source A — ID 7 и 9, source B — ID 7. Использовалась временная база; проверка не выводила содержимое постов. |
| 2026-12-02 | Local parser/import check for the two approved exports, temporary SQLite | GREEN with limitation | Оба файла поддерживаются parser; импортировано 108 и 15 399 публикаций из разных источников, повтор добавил 0. Между этими наборами общих числовых ID нет. Среди трёх остальных валидных JSON-кандидатов в указанной папке не найден экспорт первого источника: более раннее перекрытие реальных экспортов не подтверждено. Рабочая база не открывалась; временная SQLite удалена. |
| 2026-12-02 | `.\.venv\Scripts\python.exe -m pytest -q`; `.\.venv\Scripts\python.exe -m mypy src`; `.\.venv\Scripts\python.exe -m ruff check .`; `.\.venv\Scripts\python.exe -m ruff format --check .` | GREEN: 306 passed, 1 warning (37.86 s); mypy 36 files; Ruff clean; 111 files formatted | Полный research gate после локальных прогонов; единственное предупреждение — существующее Starlette deprecation warning для `httpx`. |
| 2026-12-02 | Close gate: `.\.venv\Scripts\python.exe -B -m pytest -q`; `.\.venv\Scripts\python.exe -B -m mypy src`; `.\.venv\Scripts\python.exe -B -m ruff check .`; `.\.venv\Scripts\python.exe -B -m ruff format --check .` | GREEN: 306 passed, 1 warning (17.85 s); mypy 36 files; Ruff clean; 111 files already formatted | Полный повторный gate перед закрытием; bytecode generation disabled. Единственное предупреждение — существующее Starlette deprecation warning для `httpx`. |

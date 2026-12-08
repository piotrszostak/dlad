# PROGRESS.md — stan prac (prowadzi koordynator)

Folder biblioteki: `/home/ps/sync/downloads/fonoteka/` (domyślny w `app/config.py` i w `dlad install`).
Środowisko deweloperskie: `.venv/` (Python 3.14 z Archa; kod zgodny z 3.12), `pytest-asyncio` jako zależność deweloperska.

## Stan zadań

| Zadanie | Stan |
|---|---|
| T00 Szkielet i kontrakty | gotowe |

## T00 Szkielet i kontrakty — gotowe
- Zrobione: struktura z `PROMPT.md`, `pyproject.toml`, `models.py` (kontrakty 4.1 + serializacja `to_dict`/`from_dict`), `config.py` (XDG, TOML), `db.py` (WAL, migracje, `PRAGMA user_version`), `001_core.sql`, atrapy modułów z sygnaturami, atrapy routerów (501), `main.py` z automatyczną rejestracją routerów i hookami `startup`/`shutdown`, szkielet `static/` z mechanizmem z 4.8, `conftest.py` (izolowane XDG, `database`, `sine_files`), `test_isolation.py`.
- Doprecyzowania kontraktu (względem szkicu w ZADANIA.md):
  - `Source.COVERARTARCHIVE` (źródło okładek T18),
  - `models.BasicTags` — dokładny zestaw pól zapisywanych do plików (T05, T13),
  - `models.ERROR_MESSAGES_PL` / `ERROR_CODES` / `BRAKE_CODES`, `error_dict()`; dodatkowe kody `unavailable`, `folder_denied`, `network`, `cancelled`, `worker_crashed`, `unknown`,
  - szablony nazw jako stałe w `models.py` (serwer nie importuje `naming.py`),
  - kształty payloadów procesów roboczych i pomocniczego opisane w docstringu `app/pool.py`,
  - `GET /api/events` w `app/api/events.py` (właściciel T08); dodatkowo `GET /jobs/{id}` i `GET /queue` (stan kolejki i hamulca, T13),
  - router może mieć `async def startup()/shutdown()` wołane przez `main.py`; `pool.startup()/shutdown()` wołane zawsze,
  - `preview.store_preview` / `load_preview` gotowe w T00 (T13 czyta podgląd z bazy).

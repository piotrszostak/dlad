# PROGRESS.md — stan prac (prowadzi koordynator)

Folder biblioteki: `/home/ps/sync/downloads/fonoteka/` (domyślny w `app/config.py` i w `dlad install`).
Środowisko deweloperskie: `.venv/` (Python 3.14 z Archa; kod zgodny z 3.12), `pytest-asyncio` jako zależność deweloperska.

## Stan zadań

| Zadanie | Stan |
|---|---|
| T00 Szkielet i kontrakty | gotowe |
| T06 ReplayGain | gotowe (scalone) |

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

## T06 ReplayGain — gotowe
- Zrobione: `app/replaygain.py`: `measure_track` (ffmpeg `ebur128=peak=true:framelog=quiet`, parsowanie bloku „Summary:” → LUFS i szczyt rzeczywisty liniowo), `measure_album` (wszystkie pliki sklejone filtrem `concat` w jednym `filter_complex`; szczyt albumu = największy szczyt utworu), `tag_values` (mp3/m4a: `REPLAYGAIN_*_GAIN` „x.xx dB” względem −18 LUFS, `*_PEAK` „0.xxxxxx”; opus: `R128_*_GAIN` int Q7.8 = round((−23 − L) × 256), przycięte do int16), `apply` (zapis przez `tagging.write_replaygain`, tagi albumowe tylko dla `ALBUM`). ffmpeg przez `subprocess` z listą argumentów i limitem 600 s; błąd → `MeasurementError` z komunikatem po polsku. 16 testów w `tests/test_replaygain.py` (ok. 1 s).
- Test „output gain”: test zmienia pole output gain w nagłówku OpusHead (+6 dB) i przelicza CRC pierwszej strony Ogg (poprawność CRC sprawdzona osobnym testem na pliku z ffmpeg). Zmierzona głośność rośnie o 6 dB, czyli dekoder ffmpeg n9.1 stosuje output gain, a R128 spada o 6 dB (nie o 12), więc nie jest liczony podwójnie.
- Odchylenia od specyfikacji i dlaczego: (1) przed `concat` każde wejście przechodzi przez `aformat=sample_rates=48000:channel_layouts=stereo`, żeby dało się skleić pliki o różnych parametrach; upmix mono→stereo nie zmienia głośności ebur128 (sprawdzone), pliki wielokanałowe byłyby zmiksowane do stereo. Upmix obniża szczyt na kanał, więc szczyt albumu pochodzi z osobnych pomiarów utworów (`measure_album` dekoduje każdy plik jeszcze raz; dla audio to szybkie). (2) Cisza (≤ −70 LUFS, podłoga filtra) dostaje wzmocnienie 0 zamiast +52 dB. (3) Podsumowanie ebur128 podaje LUFS i szczyt z dokładnością 0,1 dB, więc wartości „x.xx dB” mają w praktyce dokładność 0,1 dB.
- Otwarte sprawy / potrzeby od innych zadań: T05 — `write_replaygain` musi przyjąć klucze `REPLAYGAIN_TRACK_GAIN/PEAK`, `REPLAYGAIN_ALBUM_GAIN/PEAK` (tekst) i `R128_TRACK_GAIN`/`R128_ALBUM_GAIN` (int); w testach T06 jest atrapa. T13 — `apply` nie mierzy albumu sam: dla `ALBUM` wywołujący przekazuje `album=measure_album(paths)`, inaczej tagów albumowych nie będzie. `measure_album([])` rzuca `ValueError`. Uwaga dla koordynatora: `ruff format .` w katalogu głównym przeformatowuje bloki kodu w `ZADANIA.md` (przywróciłem plik); warto wykluczyć `*.md` w konfiguracji ruff.
- Jak sprawdzić ręcznie: `python -c "from app import replaygain as r; print(r.measure_track('plik.opus'))"` i porównać z `ffmpeg -i plik.opus -af ebur128=peak=true -f null -`; po scaleniu z T05 wywołać `apply` na kilku plikach i odczytać tagi (`ffprobe -show_format`).

# PROGRESS.md — stan prac (prowadzi koordynator)

Folder biblioteki: `/home/ps/sync/downloads/fonoteka/` (domyślny w `app/config.py` i w `dlad install`).
Środowisko deweloperskie: `.venv/` (Python 3.14 z Archa; kod zgodny z 3.12), `pytest-asyncio` jako zależność deweloperska.

## Stan zadań

| Zadanie | Stan |
|---|---|
| T00 Szkielet i kontrakty | gotowe |
| T06 ReplayGain | gotowe (scalone) |
| T01 Ścieżki | gotowe (scalone) |
| T05 Tagowanie | gotowe (scalone) |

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

## T01 Ścieżki i folder tymczasowy — gotowe
- Zrobione: `app/paths.py` według sygnatur z T00. Dozwolone foldery = `allowed_roots` z konfiguracji plus folder danych. `ensure_allowed` wymaga ścieżki bezwzględnej, rozwiązuje ją (pętle dowiązań i bajt NUL to błąd) i odrzuca wszystko poza dozwolonymi folderami, także dowiązania do `/etc`. `safe_join` odrzuca ścieżki bezwzględne (`/`, `\`, `~`, `C:`), każde `..` (także z `\`) i wynik spoza wskazanego folderu. `atomic_move`: `rename`, a przy `EXDEV` kopia pod nazwą `.dlad-<uuid>.dlad-part` w folderze docelowym, `fsync`, `os.replace`, usunięcie źródła; po błędzie sprząta plik tymczasowy, źródło zostaje. `safe_copy` tą samą drogą. `safe_unlink` sprawdza folder, a nie cel dowiązania (usuwa samo dowiązanie). `safe_rmtree` tylko dla `<dozwolony folder>/.dlad-tmp/<id>` i `<dane>/tmp/<id>`, nigdy dla dowiązania. `is_removable_or_slow`: `/run/media`, `/media`, systemy plików z `SLOW_FILESYSTEMS`, flaga `removable` z sysfs (przez `/sys/dev/block/<major:minor>`, dla partycji z dysku nadrzędnego); punkt montowania z `/proc/self/mountinfo` (najgłębszy pasujący). `tmp_dir_for` sprawdza `job_id` i tworzy folder. `free_space` przez `statvfs` najbliższego istniejącego folderu. `cleanup_orphan_tmp` liczy wiek po najnowszym `mtime` w całym folderze, pomija aktywne zadania i dowiązania, usuwa pusty `.dlad-tmp`.
- Odchylenia od specyfikacji i dlaczego: brak zmian w kontrakcie. Źródła danych o montowaniach to stałe modułu `MOUNTINFO_PATH` i `SYS_DEV_BLOCK` (testy je podmieniają), bo sygnatura `is_removable_or_slow(path)` nie ma parametru. Założenia własne: `tmp_dir_for` dostaje dowolny folder w dozwolonym folderze i zakłada `.dlad-tmp` w jego dozwolonym folderze głównym (najgłębszym pasującym); gdy nie da się go utworzyć (np. tylko do odczytu), używa folderu danych. `job_id`: `[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}`. `safe_join` nie przepuszcza dowiązania do innego dozwolonego folderu (wynik musi być pod `root`), `ensure_allowed` je przepuszcza. `free_space` nie ogranicza ścieżki do dozwolonych folderów (tylko odczyt).
- Otwarte sprawy / potrzeby od innych zadań: `ruff format .` (bez ścieżek) przeformatowuje bloki Pythona w `ZADANIA.md`; warto wykluczyć `*.md` w `[tool.ruff]` (`extend-exclude`) albo formatować tylko `app tests`. T13: przy `PathError` pokazywać `message_pl`, `detail` tylko w logu.
- Jak sprawdzić ręcznie: `python -c "from app import paths; print(paths.is_removable_or_slow('/run/media/x'), paths.tmp_dir_for(paths.allowed_roots()[0], 'test'))"`, potem usunąć folder przez `paths.safe_rmtree(...)`. Pendrive: podłączyć, dodać przez `dlad folder add`, sprawdzić, że `tmp_dir_for` zwraca folder w danych aplikacji.

## T05 Tagowanie i okładka — gotowe
- Zrobione: `app/tagging.py` — `basic_tags_for`, `write_tags`, `write_replaygain`, `read_tags`, `write_cover_file` dla opus (Vorbis comments, okładka jako `METADATA_BLOCK_PICTURE`), m4a (atomy MP4: ©nam ©ART ©alb aART trkn disk ©day cpil covr) i mp3 (ID3v2.4: TIT2 TPE1 TALB TPE2 TRCK „n/N” TPOS TDRC=rok TCMP APIC). `write_tags` czyści wszystkie tagi (w mp3 także ID3v1 i APEv2) i zostawia tylko pola podstawowe, okładkę i istniejący ReplayGain. Płyta tylko przy `total_discs > 1`, kompilacja tylko dla składanek („Various Artists”). `cover.jpg` tylko dla `ALBUM`, przez `paths.ensure_allowed` + plik tymczasowy w folderze albumu + `paths.atomic_move(overwrite=True)`. Dodatkowa funkcja publiczna `first_artist()`. 37 testów w `tests/test_tagging.py`.
- Odchylenia od specyfikacji i dlaczego:
  - (założenie) Pierwszy wykonawca: podział na „feat.”, „ft.”, „featuring” (także w nawiasie), „,” i „;”. Nie dzielę na „&”, „and”, „x”, bo to często część nazwy zespołu („Simon & Garfunkel”). Ta sama zasada dla wykonawcy albumu w `ALBUM`/`PLAYLIST` („A, B” → „A”).
  - (założenie) opus dostaje tylko `R128_TRACK_GAIN`/`R128_ALBUM_GAIN`; `REPLAYGAIN_*` w opus jest usuwane (RFC 7845 5.2.1: SHOULD NOT). `write_replaygain` rzuca `ValueError` przy kluczach spoza listy formatu (opus: R128_*, mp3/m4a: REPLAYGAIN_*), żeby błąd w T06 był widoczny od razu.
  - (założenie) ReplayGain zapisany przez inny program małymi literami (np. `replaygain_track_gain`) jest zachowywany i przepisywany wielkimi literami.
  - (założenie) `PLAYLIST` bierze wyłącznie `track.release`; bez niego album i wykonawca albumu są puste (te pola nie trafiają do pliku). `ALBUM` bierze `release`, a gdy brak — `track.release`. `SINGLE`: bez roku i numerów.
  - (założenie) `write_tags`, `write_replaygain` i `read_tags` też sprawdzają ścieżkę przez `paths.ensure_allowed` (zasada 3), więc plik musi leżeć w dozwolonym folderze albo w folderze danych (folder tymczasowy zadania z `tmp_dir_for` to spełnia).
  - Wymiary obrazu w FLAC Picture (opus) zostają 0 — odtwarzacze ich nie potrzebują.
- Otwarte sprawy / potrzeby od innych zadań:
  - T01: `ensure_allowed` musi przyjmować jeszcze nieistniejący folder albumu wewnątrz dozwolonego folderu (`write_cover_file` tworzy go po sprawdzeniu). Testy podstawiają prostą atrapę `paths.*` tylko wtedy, gdy oryginał rzuca `NotImplementedError`; po scaleniu T01 działają na prawdziwym module.
  - T03 (naming): może użyć `tagging.first_artist`, żeby folder `Wykonawca/Single` i tag albumu miały tego samego wykonawcę (tagging nie importuje yt_dlp).
  - `ruff format --check .` zgłasza `ZADANIA.md` (blok kodu w Markdown) — stan sprzed T05, poza zakresem.
- Jak sprawdzić ręcznie: zapisać tagi funkcją `tagging.write_tags` na pliku w bibliotece, potem `ffprobe -hide_banner plik` (albo `mid3v2 -l plik.mp3`) — widać tylko pola podstawowe, okładkę i ReplayGain.

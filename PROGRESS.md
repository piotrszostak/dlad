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
| T02 Sieć | gotowe (scalone) |
| T07 Skrypt dlad (natywny) | gotowe (scalone) |
| T03 Nazewnictwo | gotowe (scalone) |
| T04 Pula procesów | gotowe (scalone) |
| T08 API: bezpieczeństwo, SSE, ustawienia | gotowe (scalone) |
| T11 Deezer i okładki | gotowe (scalone) |
| T12 MusicBrainz | gotowe (scalone) |
| T09 Pobieranie yt-dlp | gotowe (scalone) |
| T10 YouTube Music i linki | gotowe (scalone) |
| T15 UI: szkielet i Pobierz | gotowe (scalone) |
| T16 UI: Kolejka i Ustawienia | gotowe (scalone) |
| T13 Kolejka i finalizacja | gotowe (scalone) |
| T14 Podgląd i łączenie metadanych | gotowe (scalone) |

## Stan na 2026-12-09 — przerwa (limit)

- Scalone w main: T00–T13, T15, T16 (fale 0–2 całe, z fali 3 T13 i T16). `pytest -q`: 577 passed.
- T14 dokończone i scalone 2026-12-09. Do sprawdzenia w T17: OK Computer daje w MB „niepewne” (4 utwory różnią się o > 3 s od YT Music) — zbadać, czy porównanie długości jest poprawne.
- Następne kroki: dokończyć T14 → T17 (integracja M2, przełączenie CLI na preview.py) → pokaz M2. M1 (CLI) działa: T13 pobrał prawdziwy album (10 × opus, tagi, okładka, ReplayGain) do folderu tymczasowego.
- Naprawione 2026-12-09: `db.init()` śledzi zastosowane migracje w tabeli `schema_migrations` (niższy numer scalony później też się wykona). Stare bazy: migracje ≤ user_version uznane za zastosowane.
- Otwarte z raportów: T24 doda `pot.enabled` do `/system/status`; T15 — brak ikon kopiuj/w górę/log w icons.svg; okładki w tabeli `covers` nie wygasają.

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

## T02 Sieć: pobieranie, limity, pamięć podręczna, SSRF — gotowe
- Zrobione: `app/fetch.py` według sygnatur z T00. Wspólny klient httpx z User-Agentem `dlad/<wersja>` (MusicBrainz: `dlad/<wersja> ( <kontakt> )`, bez kontaktu sama nazwa i wersja). Limity na hosta z kolejką FIFO zamiast odrzucania: MusicBrainz 1/s, iTunes 20/min, Deezer 50/5 s, coverartarchive.org, archive.org, PyPI i pozostałe 10/s. Odpowiedzi 429/503 ponawiane najwyżej 2 razy (z `Retry-After`, do 10 s). Pamięć podręczna z kluczem sha256(metoda + URL + posortowane parametry): JSON w tabeli `http_cache` (migracja `002_http_cache.sql`), obrazy jako pliki w `cache_dir/http/`; TTL według rodzaju, `kind="none"` bez zapisu; brak tabeli nie psuje pobierania. `fetch_untrusted_image`: tylko http/https bez loginu w adresie, jedno rozwiązanie DNS, wszystkie adresy muszą być publiczne (prywatne, loopback, link-local, CGNAT, multicast, zarezerwowane, IPv6 lokalne, IPv4 zapisane jako IPv6 w tym 6to4/NAT64/Teredo), połączenie do sprawdzonego IP z `Host` i `sni_hostname`, najwyżej 3 przekierowania z ponowną kontrolą, limit 20 MB liczony w trakcie, łącznie 15 s, bez proxy ze zmiennych środowiska. `verify_uploaded_image`: rozmiar, dozwolone formaty (JPEG, PNG, WEBP, GIF, BMP), limit pikseli, ponowny zapis jako JPEG (przezroczystość na białym tle).
- Odchylenia od specyfikacji i dlaczego: kontrakt bez zmian. Dodatkowe publiczne funkcje w `app/fetch.py` (dopisane, nie zmienione): `set_clock`, `set_resolver`, `set_transport` (podmiana w testach), `is_public_ip`, `cache_key`, `purge_expired` (sprzątanie wygasłych wpisów i plików), `RATE_LIMITS`. Limit MusicBrainz jest wspólny dla procesu serwera, a nie dla wszystkich procesów; wystarcza, dopóki MusicBrainz odpytuje tylko serwer. `get_bytes` (zaufane źródła) nie ogranicza listy hostów, tylko schemat http/https i rozmiar.
- Otwarte sprawy / potrzeby od innych zadań: T08 powinien wywołać `fetch.aclose()` przy zamykaniu aplikacji, a ktoś (np. T13 lub T20) okresowo `fetch.purge_expired()`. Klient i limity są tworzone osobno dla każdej pętli asyncio. Połączenie z `sni_hostname` sprawdzone w dokumentacji i kodzie httpcore 1.0.9 oraz ręcznie przez lokalny serwer HTTP (nagłówek `Host` dochodzi poprawnie), ale nie na prawdziwym serwerze HTTPS (testy bez sieci).
- Jak sprawdzić ręcznie: w działającej aplikacji wkleić adres obrazka `http://127.0.0.1/…` lub `http://169.254.169.254/` → komunikat o sieci lokalnej; wkleić publiczny adres JPEG/PNG → okładka jako JPEG. `sqlite3 dlad.sqlite3 'select kind,url,expires_at from http_cache'` po podglądzie albumu pokazuje wpisy.

## T07 Skrypt dlad: tryb natywny — gotowe
- Zrobione: skrypt `dlad` (bash, `shellcheck` bez ostrzeżeń) z poleceniami `install native|container`, `up`, `down`, `logs`, `update`, `doctor`, `folder add|remove|list`, `autostart on|off`, `pot` (komunikat „jeszcze niedostępne”), `uninstall`; szablon `packaging/dlad.service`; testy `tests/test_dlad_script.py` (20 scenariuszy na atrapach w PATH, HOME/XDG w tmp, bez sieci i bez dotykania systemu).
  - `install native`: sprawdza `python3` (≥ 3.12), `ffmpeg`/`ffprobe`, `deno`; przy braku pokazuje `sudo pacman -S --needed …` i kończy, nie uruchamia sudo ani pacman. Pyta o folder biblioteki (domyślnie z konfiguracji albo `/home/ps/sync/downloads/fonoteka`, tworzy go, gdy nie istnieje) i o opcjonalny e-mail do MusicBrainz. Tworzy venv w `${XDG_DATA_HOME:-~/.local/share}/dlad/venv`, instaluje zależności odczytane z `[project] dependencies` w `pyproject.toml` (`--only-binary=:all:`; przy niepowodzeniu ostrzeżenie i druga próba z `--prefer-binary`). Generuje `~/.config/systemd/user/dlad.service` (uvicorn `app.main:app` na 127.0.0.1 i porcie z konfiguracji, `WorkingDirectory` = folder skryptu, `XDG_DATA_HOME`/`XDG_CONFIG_HOME` przekazane do usługi) i robi `daemon-reload`. Dodaje dowiązanie `~/.local/bin/dlad`.
  - Konfiguracja TOML: skrypt zapisuje klucze `mode`, `port`, `library`, `mb_contact`, `folders` (ścieżki w cudzysłowach z ucieczką `\` i `"`; znaki sterujące odrzucane), inne linie i tabele zostawia bez zmian. Czyta też tablicę `folders` zapisaną w jednej linii.
  - `folder add`: sprawdza istnienie, czy to folder i prawo zapisu, zapisuje ścieżkę po `realpath`, pomija duplikaty i folder biblioteki, restartuje `dlad.service`, gdy działa. `folder remove` działa też dla odłączonego pendrive'a.
  - `doctor`: wersje yt-dlp, yt-dlp-ejs, ytmusicapi (z venv przez `importlib.metadata`), ffmpeg, Deno (≥ 2.3.0), zapisywalność folderu danych, biblioteki i folderów dodatkowych; [OK] zielone / [BŁĄD] czerwone (kolor tylko na terminalu, `NO_COLOR` wyłącza), kod wyjścia 1 przy problemach.
  - `up` przepisuje usługę, gdy zmienił się port, startuje ją, czeka do 15 s na port (`DLAD_START_TIMEOUT`) i otwiera `xdg-open http://127.0.0.1:<port>/`. `logs` = `journalctl --user -u dlad.service` (domyślnie `-n 200 -f`, własne opcje przekazywane dalej). `update` = pip jak przy instalacji + restart działającej usługi.
  - `uninstall`: wyłącza i usuwa usługę, venv i dowiązanie; osobno pyta o dane i konfigurację (domyślnie „nie”); muzyki nie rusza.
  - Tryb kontenerowy: `install container` i polecenia przy `mode = "container"` kończą się komunikatem „jeszcze niedostępne” (T23); `folder add/remove` w tym trybie zapisuje listę i ostrzega, że restart kontenera jeszcze nie działa.
- Odchylenia od specyfikacji i dlaczego:
  - Brak pakietów: skrypt tylko pokazuje polecenie i prosi o ponowne `dlad install native` (zamiast pytać „uruchomić?”), żeby nigdy sam nie wołać sudo.
  - Założenie: `--prefer-binary` jako zapasowa próba przy instalacji zależności („`--only-binary` tam, gdzie się da”). Dla aktualizacji samego yt-dlp przez aplikację (T22) obowiązuje nadal tylko `--only-binary`.
  - Dodatkowo dowiązanie `~/.local/bin/dlad` (usuwane przy `uninstall`), żeby polecenie `dlad` działało z dowolnego miejsca.
- Otwarte sprawy / potrzeby od innych zadań:
  - T23: gałęzie `container` w `dlad` (funkcje `cmd_*` i `restart_app`) do wypełnienia.
  - T24: `cmd_pot` do wypełnienia; nowe klucze konfiguracji (np. `pot`) skrypt zachowuje przy zapisie.
  - T22 (aktualizacja z UI w trybie natywnym): venv jest w `<dane>/venv`, usługa uruchamia `<dane>/venv/bin/python`, więc `sys.executable -m pip` trafi we właściwe środowisko.
- Jak sprawdzić ręcznie:
  1. `./dlad install native` → przy braku pakietów pokazuje polecenie pacman; po instalacji pakietów pyta o folder i e-mail, tworzy venv, `~/.config/systemd/user/dlad.service`.
  2. `dlad doctor` → zielone [OK] przy wszystkich pozycjach.
  3. `dlad up` → otwiera przeglądarkę pod `http://127.0.0.1:8765/`; `dlad logs`, `dlad down`.
  4. `dlad folder add /run/media/$USER/PENDRIVE`, `dlad folder list`, `dlad folder remove …`; sprawdzić `~/.config/dlad/config.toml`.
  5. `dlad autostart on` → `systemctl --user is-enabled dlad` = enabled.
  6. `dlad uninstall`, odpowiedź „n” → `~/.local/share/dlad` zostaje.

## T03 Nazewnictwo — gotowe
- Zrobione: `app/naming.py` według kontraktu 4.3: `build_paths` (układy ALBUM z szablonem, SINGLE `Wykonawca/Single/Tytuł`, PLAYLIST `Playlisty/<nazwa>/NN - Wykonawca - Tytuł`), `preview_template` (album 1-płytowy, 2-płytowy, bez roku; bez rozszerzenia), `sanitize_component`, pomocnicza `first_artist`. Szablon liczy `YoutubeDL.evaluate_outtmpl`; wartości pól czyszczone przed wstawieniem przez `yt_dlp.utils.sanitize_filename` (`/` → `⧸`, `:` → `：` itd.), człony dodatkowo przez `sanitize_path(force=True)` + własne: zarezerwowane nazwy Windows (CON, NUL, COM1…, także `CON.txt` → `CON_.txt`), obcięcie kropek i spacji na końcu oraz kropek na początku, `.`/`..`/puste człony usuwane. Limity 255 bajtów na człon i 200 znaków na ścieżkę (z rozszerzeniem i ` (n)`); skracanie pól kolejno: tytuł, album, folder wykonawcy (najpierw każde do 20 znaków, potem do 1), numer i rozszerzenie zawsze zostają; ostateczność — twarde przycięcie z problemem „ścieżka za długa”. `folder_override` (ścieżka katalogu, może mieć `/`) i `name_override` (bez rozszerzenia; `.ext` na końcu zdejmowane) przechodzą to samo czyszczenie i limity. Kolizje z `existing` i między utworami tej samej listy; polityka `number` dobiera wolne ` (2)`, ` (3)`… z ponownym dopasowaniem do limitów. Testy: 46 w `tests/test_naming.py`, fixtures w `tests/fixtures/naming/`, ręczny skrypt `tests/record/naming.py`.
- Odchylenia od specyfikacji i dlaczego:
  - Kontraktowy `TEMPLATE_WITH_YEAR` (`%(release_year& ({})|)s`) nie działa w czystym yt-dlp: klucz pola w szablonie to wyrażenie `[^)]*`, więc `)` w zamienniku daje `KeyError`. Obejście w `naming.py`: przed wyliczeniem nawiasy wewnątrz `%(...)` (z liczeniem zagnieżdżeń) zamieniane na znaki z obszaru prywatnego Unicode, po wyliczeniu przywracane. Kontrakt bez zmian.
  - yt-dlp nie ma reguły zarezerwowanych nazw Windows, mimo opisu w PROMPT.md — dopisana w `naming.py`. Końcowe kropki/spacje są usuwane (yt-dlp zamieniłby je na `#`), bo „Demo...” → „Demo” czytelniejsze niż „Demo..#”.
  - Założenia: kolizje porównywane bez rozróżniania wielkości liter (NFC + casefold, `\` = `/`), bo biblioteka może trafić na Windows/macOS i to chroni przed „Beatles”/„beatles”. Kolizja wewnątrz jednej listy też jest kolizją. Po nadaniu numeru `collision=False`, a w `problems` jest „plik już istnieje, dodano numer (n)”. Brak `track_number` w albumie → pozycja w `release.tracks`, potem w liście. `release_year`/`disc_number` ≤ 0 traktowane jak brak. ALBUM bez `release` (i bez `track.release`) → układ singla z problemem. Nieznane pola w szablonie dają pusty tekst (puste człony znikają). `first_artist` rozdziela tylko „feat./ft./featuring” i „, ” — „Simon & Garfunkel” zostaje w całości, ale „Tyler, the Creator” zostanie ucięty do „Tyler”.
- Otwarte sprawy / potrzeby od innych zadań:
  - Koordynator: rozważyć poprawkę kontraktu lub dopisek w ZADANIA.md, że szablony z `)` w zamienniku działają tylko przez `naming.py` (np. nie wolno ich podawać wprost do opcji `outtmpl` w procesie roboczym T09).
  - T13/T14: `existing` powinno zawierać ścieżki względne z rozszerzeniem; `name_override` to nazwa pliku bez rozszerzenia, `folder_override` to cała ścieżka katalogu (np. `Kult/Kalambur`).
  - T16: `preview_template` rzuca `ValueError("Błędny szablon nazwy: …")` dla złego szablonu.
- Jak sprawdzić ręcznie: `.venv/bin/python -c "from app.naming import preview_template; from app.models import TEMPLATE_WITH_YEAR; print(preview_template(TEMPLATE_WITH_YEAR))"`; trudne tytuły z sieci: `.venv/bin/python tests/record/naming.py <URL>` i `pytest tests/test_naming.py`.

## T04 Pula procesów i proces roboczy — gotowe
- Zrobione: `WorkerPool` w `app/pool.py` według kontraktu 4.2: każde zadanie w świeżym procesie `spawn` z `os.setsid()`, wynik i zdarzenia przez `Pipe` czytany w pętli asyncio (`add_reader`), limit `max_workers` (semafor); `cancel()` = SIGTERM do grupy, po 3 s SIGKILL do grupy (zawsze, bo dzieci mogą przeżyć lidera), także dla zadań jeszcze czekających w kolejce; dławienie postępu po stronie serwera (najwyżej 4/s na `track_key`, zmiana etapu od razu, ostatni stan nigdy nie ginie); stały proces pomocniczy uruchamiany w `start()`, odtwarzany po awarii, po zabiciu między wywołaniami i po przekroczeniu czasu (60 s); `recycle()` czeka na trwające zadania, potem wymienia pomocniczy (nowe zadania od razu wybierają wersję przy starcie procesu); `versions()` pyta proces pomocniczy; `startup()`/`shutdown()` łapią i logują błędy. `app/worker/entry.py`: `select_ytdlp` (najnowszy `pylib/<wersja>` vs bazowa, wersje czytane z `version.py` bez importu, nowsza wygrywa, przy remisie bazowa; błąd importu pary → bazowa + ostrzeżenie po polsku, wysyłane do zadania jako zdarzenie `log`), wyłączenie wtyczek (`yt_dlp.globals.plugin_dirs.value = []`, odpowiednik `--no-plugin-dirs`, sprawdzone w źródle yt-dlp 2026.12.06, data w komentarzu), `run_task`, `run_helper` (dict → dataclassy przez `models.from_dict`, `existing` lista → zbiór, wynik przez `to_dict`), `task_main`, `helper_main`.
- Odchylenia od specyfikacji i dlaczego:
  - Cele procesów (`_task_bootstrap`, `_helper_bootstrap`) są w `pool.py`, a `app.worker.entry` importuje dopiero proces potomny — dzięki temu serwer w ogóle nie importuje `app.worker`.
  - Atrapy zadań w testach: nazwa `kind`/`fn` w postaci `tests.<moduł>:<funkcja>` działa tylko przy zmiennej środowiskowej `DLAD_TEST_TASKS=1` (sprawdzane w procesie potomnym); bez niej to zwykły nieznany rodzaj (`unknown`). Wybrałem to zamiast podmiany `TASKS`, bo procesy `spawn` nie widzą zmian w pamięci serwera.
  - `WorkerPool.__init__` ma dodatkowe opcjonalne argumenty `pylib_dir` (domyślnie `config.pylib_dir`) i `helper_timeout`; metody kontraktu bez zmian.
  - Funkcja zadania może rzucić wyjątek z atrybutem `error_code` (kod z `models.ERROR_CODES`), żeby wybrać kod błędu; inne wyjątki → `unknown`, zabity proces → `worker_crashed`, anulowany → `cancelled`. Opisane w docstringu `pool.py`.
  - Wewnętrzna funkcja pomocnicza `_versions` (używana przez `versions()`); wynik zawiera też pole `warning`.
- Otwarte sprawy / potrzeby od innych zadań:
  - T09: wyjątki z kodem błędu najprościej zgłaszać przez atrybut `error_code` (patrz wyżej).
  - T24: miejsce na włączenie jednej wtyczki oznaczone `# == T24: PO token plugin ==` w `_disable_plugin_dirs` (entry.py).
  - Para z `pylib` musi zawierać `yt_dlp_ejs`; jego brak traktuję jak błąd importu (powrót do bazowej).
- Jak sprawdzić ręcznie: uruchomić serwer i w Pythonie `await pool.get_pool().versions()` — `source: "base"`; po położeniu pary w `~/.local/share/dlad/pylib/<nowsza wersja>/` i `recycle()` — `source: "pylib"`. Anulowanie: zadanie z ffmpeg w toku, `cancel(job_id)`, `ps -eo pid,pgid,cmd` nie pokazuje procesów z tej grupy.

## T08 API: szkielet, bezpieczeństwo HTTP, SSE, ustawienia — gotowe
- Zrobione:
  - `app/security.py`: czysty middleware ASGI (nie psuje strumieni SSE). Host tylko `localhost`/`127.0.0.1` z portem z `config.port` (DLAD_PORT), inaczej 400 `bad_host`. Każda metoda poza GET/HEAD wymaga Origin z tej samej listy (403 `bad_origin`) i tokenu z ciasteczka `dlad_csrf` zgodnego z `X-CSRF-Token` (`hmac.compare_digest`, 403 `csrf`). Ciasteczko (`Path=/; SameSite=Strict`, bez HttpOnly) ustawiane przy GET / gdy brak lub nieprawidłowe. Nagłówki na każdej odpowiedzi (także błędach): CSP z `security.CSP`, nosniff, `Referrer-Policy: no-referrer`, dodatkowo `X-Frame-Options: DENY`. Websockety odrzucane (aplikacja ich nie ma).
  - `app/events.py`: szyna 4.4 — najwyżej 4 zdarzenia/s na temat (okno przesuwne 1 s), oczekujące zdarzenie na (temat, typ) zastępowane nowszym, wypuszczane przez timer pętli; `job.state`, `*.done`, `*.error` nigdy nie gubione — najpierw opróżniają kolejkę oczekujących tematu (kolejność zachowana), potem idą od razu, nawet ponad limit. Zegar i planista wstrzykiwane (testy na sztucznym zegarze). `subscribe()` zwraca obiekt `Subscription` (iterator asynchroniczny, rejestrowany od razu, wzorce z `*` na końcu, np. `job:*`). `publish_threadsafe` przez `call_soon_threadsafe`. Dodane `set_bus()` dla testów.
  - `app/api/events.py`: `GET /api/events?topics=a,b` (StreamingResponse `text/event-stream`), walidacja tematów (400 `bad_topics`, brak parametru 422), `retry: 3000`, heartbeat `: ping` co 15 s, koniec przy rozłączeniu i zamknięcie subskrypcji.
  - `app/settings.py`: ustawienia w tabeli `settings` (JSON na klucz, domyślne z `DEFAULT_SETTINGS`) z walidacją każdego klucza; zestawy: wbudowane żyją w kodzie, dopóki ich nie edytujesz (GET nic nie zapisuje), można je edytować, nie można usunąć; usunięcie zestawu domyślnego przywraca `album-opus`; `resolve_job_options` (dziedziczenie szablonu, target_root tylko z `config.allowed_roots`, sponsorblock bool → kategorie z ustawień albo lista, scalanie `ydl_extra`); `validate_ydl_extra` (biała lista z kontrolą typów i zakresów, `extractor_args` tylko `{"youtube": {"player_client": [str]}}`, komentarz ze źródłem yt-dlp 2026.12.06); cookies: walidacja formatu Netscape, limit 1 MB, zapis atomowy z 0600, usuwanie.
  - `app/api/settings.py`: GET/PUT `/settings`, `POST /settings/template-preview` (pula → 503 po polsku, błąd pomocnika → 400), GET/POST/PUT/DELETE `/presets`, POST/DELETE `/settings/cookies` (odpowiedź tylko `{"present": bool}`).
  - `app/api/system.py`: `GET /system/status` — tryb, port, wersja, foldery (istnienie, zapisywalność), folder danych, `pool.versions()` (null gdy rzuca, limit 10 s), ffmpeg `-version`, deno `--version` (min 2.3.0), ytmusicapi (`importlib.metadata`), status cookies; programy przez `subprocess.run` z listą argumentów i limitem czasu, w wątku, wynik buforowany 30 s.
  - `tests/api_client.py`: `api_client()` — TestClient z `base_url` na porcie z configu, zgodnym Origin, ciasteczkiem i nagłówkiem CSRF; `base_url()`.
- Odchylenia od specyfikacji i dlaczego:
  - Format SSE: każde zdarzenie to nienazwana wiadomość (`onmessage`), `data` = JSON `{"topic","type","data"}` (dataclassy przez `models.to_dict`). Kontrakt nie określał formatu; tak frontend obsługuje wszystkie typy jednym słuchaczem.
  - `subscribe()` zwraca `Subscription` (iterator asynchroniczny z `close()/aclose()`) zamiast generatora — zgodne z `AsyncIterator[dict]`, ale rejestruje się od razu, więc nie gubi zdarzeń między subskrypcją a pierwszym odczytem.
  - Dodatkowe publiczne funkcje w moich plikach (bez zmiany kontraktu): `settings.validate_template`, `check_target_root`, `validate_preset_data`, `is_builtin`, `save_cookies`, `delete_cookies`, `validate_cookies_text`; `events.set_bus`, `is_lossless`, `topic_matches`; `security.check_request`, `allowed_hosts`, `allowed_origins`, `new_token`.
  - Operacje na `cookies.txt` bez `app/paths.py` — plik leży w folderze danych (CLAUDE.md zasada 3 dotyczy ścieżek spoza niego), a `paths.py` (T01) jest jeszcze atrapą.
- Otwarte sprawy / potrzeby od innych zadań:
  - T15/T16: SSE czytać przez `EventSource.onmessage` i `JSON.parse(e.data)`; status narzędzi i cookies z `GET /api/system/status`; zapisy wymagają odwiedzenia `/` (ciasteczko) — `api.js` już wysyła `X-CSRF-Token`.
  - T13: `resolve_job_options` zwraca klucze z kontraktu; `rate_limit_bps` i `retries` z ustawień globalnych trzeba wziąć z `get_settings()`.
  - Testy innych zadań: zapytania zmieniające stan przez `tests/api_client.py`.
- Jak sprawdzić ręcznie:
  - `DLAD_PORT=8765 uvicorn app.main:app --port 8765`, `curl -i http://127.0.0.1:8765/` → `set-cookie: dlad_csrf=…`, CSP; `curl -i -H 'Host: evil:8765' http://127.0.0.1:8765/` → 400.
  - `curl -N 'http://127.0.0.1:8765/api/events?topics=queue'` → `retry: 3000`, potem `: ping` co 15 s.
  - `curl http://127.0.0.1:8765/api/system/status` → wersje ffmpeg/deno/ytmusicapi, foldery, `cookies.present`.

## T11 Deezer i okładki: podstawa — gotowe
- Zrobione:
  - `app/metadata/deezer.py`: `search_albums` (1 zapytanie), `get_album` (2 zapytania: `/album/{id}` dla roku, wykonawcy i `cover_xl` oraz `/album/{id}/tracks?limit=500` dla numerów płyt i utworów), `find_album` / `find_best` (razem ≤ 3 zapytania, ocena kandydatów po tytule, wykonawcy i liczbie utworów). Wynik `ReleaseMeta` i `ReleaseCandidate` z różnicami po polsku („2 utwory więcej”, „inny tytuł albumu: …”). Wykonawca albumu: główny wykonawca; „Various Artists” (id 5080, Deezer podaje nazwę lokalnie, np. „Różni wykonawcy”) → „Various Artists” i znacznik kompilacji. `disc_number` tylko przy więcej niż jednej płycie. Odpowiedź błędu Deezera (HTTP 200 z `{"error": …}`) daje `DeezerError` (podklasa `FetchError`, status 404 dla „no data”) i jest usuwana z pamięci podręcznej HTTP.
  - `app/covers.py` + migracja `005_covers.sql` (tabela `covers`): `register_remote` (przez `fetch.get_bytes`, kind „cover”), `register_bytes`, `full_image`, `thumb_image` (dodatkowa), `get_candidate`, `square_jpeg` (EXIF, przycięcie do środka, JPEG, bez powiększania). Id = 32 znaki sha256 adresu źródła (albo bajtów dla `register_bytes`). Pliki w `<cache_dir>/covers/xx/<id>.jpg` i `<id>.thumb.webp`, zapis atomowy przez `paths.atomic_move`.
  - `app/api/covers.py`: `GET /api/covers/{id}/thumb` (image/webp) i `/full` (image/jpeg), `Cache-Control: private, max-age=604800`, nieznane lub złe id → 404, błąd pobrania → 502 z `message_pl`. Brakujący plik jest pobierany ponownie lub odbudowywany (tylko pamięć podręczna).
  - Fixtures nagrane raz skryptem `tests/record/deezer.py` (2026-12-09): The Wall (2 płyty, 26 utworów), OK Computer, Shrek 2 (Various Artists), puste wyszukiwanie. Usunięte podpisane linki `preview` i `share`.
- Odchylenia od specyfikacji i dlaczego:
  - Utwory z Deezera nie mają filmu: `key = "deezer:<id utworu>"`, `video_id = ""`.
  - `/album/{id}` ma osadzoną listę utworów bez `disk_number`/`track_position` i uciętą do 25 pozycji, dlatego lista utworów idzie osobnym zapytaniem (`limit=500`), a nie stronami.
  - Wyniki wyszukiwania nie mają daty wydania ani liczby płyt: kandydaci z `search_albums` mają `release_year=None` i `total_discs=1`; pełne dane daje `find_best` / `to_candidate`.
  - Miniatura jest kwadratowa (przycięta do środka jak okładka do osadzenia), 300×300 lub mniej, gdy obraz jest mniejszy. Pełny obraz zawsze JPEG: JPEG ze źródła zostaje bez zmian, inne formaty przechodzą przez `fetch.verify_uploaded_image`.
  - `square_jpeg` sprawdza `src` i `dst` przez `paths.ensure_allowed` (muszą leżeć w dozwolonych folderach lub w folderze danych).
  - Okładka Deezera to `cover_xl` (1000×1000); zamawianie większego rozmiaru zmianą adresu zostawiam T18.
- Otwarte sprawy / potrzeby od innych zadań:
  - Kontrakt: `ReleaseMeta` nie ma pola na identyfikator albumu u źródła (dla Deezera). Obejście: `deezer.find_best()` zwraca parę `(ReleaseCandidate z ref, ReleaseMeta)`; T14 powinien używać jej zamiast `find_album`, jeśli potrzebuje `ref`.
  - Wpisy w `covers` i pliki nie wygasają (pamięć podręczna HTTP ma TTL, okładki nie); sprzątanie można dodać później.
  - `DeezerError` przy błędzie usuwa wpis z tabeli `http_cache` (T02) po kluczu `fetch.cache_key`, bo `get_json` zapisuje każdą odpowiedź 200, także błąd limitu.
- Jak sprawdzić ręcznie:
  - `python -c "import asyncio; from app.metadata import deezer; print(asyncio.run(deezer.find_album('Pink Floyd', 'The Wall', 26)))"` (po `db.init()`; wymaga sieci).
  - `await covers.register_remote(<cover_xl>, Source.DEEZER)`, potem w przeglądarce `http://127.0.0.1:8765/api/covers/<id>/thumb` i `/full`.

## T12 MusicBrainz i ocena dopasowania — gotowe
- Zrobione: `match_release` (wyszukanie wydania zapytaniem Lucene `release:"…" AND artist:"…"`, wstępny wybór po wykonawcy, tytule i liczbie utworów, pobranie najwyżej 3 kandydatów z `inc=recordings+artist-credits+release-groups+media`, zatrzymanie na pierwszym pewnym, więc zwykle 2 zapytania); zapytanie o wydania grupy tylko, gdy w wynikach nie ma wydania z tą samą liczbą utworów (potem najwyżej 2 pobrania, razem ≤ 4); licznik `RequestBudget` z twardą blokadą powyżej 4; ocena pewne / niepewne / brak z odjęciem `sponsorblock_cut_s`; kandydaci z polskimi różnicami („2 utwory więcej”, „inny rok (2020)”, „inny wykonawca”, „inna długość: 1 utwór (ponad 3 s)”); mapowanie na `ReleaseMeta` (rok z daty, `disc_number` tylko przy > 1 płycie, wykonawca albumu = pierwszy z artist-credit, Various Artists po MBID → kompilacja); `fetch_release(mbid)` jednym zapytaniem (z kontrolą formatu MBID). Wszystkie zapytania przez `fetch.get_json` (wyszukiwanie `kind="search"`, reszta `"metadata"`); User-Agent MusicBrainz i limit 1/s ustawia sam `fetch.py` dla musicbrainz.org.
- Odchylenia od specyfikacji i dlaczego:
  - Tytuły porównywane bez dopisków wydania na końcu (nawiasy lub „ - …” ze słowami deluxe, edition, expanded, remaster(ed), anniversary, bonus, special, reissue, version, wydanie, edycja). Wersję deluxe nadal odróżnia liczba utworów. W wyszukiwaniu idzie tytuł bez dopisku, żeby znaleźć wszystkie wydania grupy. (założenie)
  - Rok nie blokuje pewnego dopasowania (reguła z PROMPT.md go nie wymienia); jest tylko w różnicach kandydata. Liczba płyt też nie blokuje (YT Music nie zna podziału na płyty). (założenie)
  - Brak długości po którejkolwiek stronie = nie pewne („brak długości: N utworów”). (założenie)
  - Ten sam tytuł, ale inny wykonawca: `uncertain` z kandydatami z wyników wyszukiwania (bez pobierania, 1 zapytanie), zwracany `ReleaseMeta` = `None`. Brak tytułu w wynikach: `not_found`. (założenie)
  - Przy `uncertain` bez wydania o tej samej liczbie utworów pobierany jest tylko najlepszy kandydat (żeby zwrócić „najlepszego kandydata” z docstringu i oszczędzić zapytania).
  - Utwory z MusicBrainz mają klucz `mb:<recording id>` i pusty `video_id`; łączenie z utworami YouTube po kolejności i długości robi T14.
- Otwarte sprawy / potrzeby od innych zadań:
  - Kontrakt: `MatchResult.chosen` przy wyniku innym niż „pewne” powinien wskazywać źródło referencji, a `ReleaseMeta` go nie ma. Obejście w moim pliku: opcjonalny argument `match_release(reference, *, fallback_source=Source.YTMUSIC, budget=None)`; T14 powinien podawać `Source.DEEZER`, gdy referencja pochodzi z Deezera.
  - `FetchError` z `fetch.py` przechodzi dalej; T14 traktuje to jako „MusicBrainz zakończony błędem”.
  - Fixtures są przygotowane ręcznie na wzór prawdziwych odpowiedzi (fikcyjne albumy, identyfikatory z uuid5); `tests/record/musicbrainz.py` nagrywa prawdziwe odpowiedzi, ale nie był uruchamiany.
- Jak sprawdzić ręcznie: `python -c` z `asyncio.run(musicbrainz.match_release(ReleaseMeta(...)))` dla znanego albumu (np. z wyniku YT Music) przy działającej bazie danych; w logach najwyżej 4 zapytania do musicbrainz.org, odstęp ≥ 1 s.

## T09 Pobieranie przez yt-dlp — gotowe
- Zrobione: `app/worker/download.py`: `build_ydl_opts` (selektory z `FORMAT_SELECTORS`, `FFmpegExtractAudio` z `preferredcodec` opus/m4a = samo przepakowanie przy zgodnym kodeku, mp3 z `preferredquality "0"` = V0; plik tylko w `tmp_dir` jako `<bezpieczny track_key>.<ext>`; ponawianie `retries`/`fragment_retries`/`extractor_retries` z `retry_sleep_functions` 1, 2, 4 … 60 s; `ratelimit`; `cookiefile`; `js_runtimes` z Deno, także z `~/.deno/bin`), `classify_error` (bot_check, http_403, geo, login_required, no_js_runtime, no_ffmpeg, no_space, rate_limited, unavailable, network, unknown), `redact` (adresy skracane do domeny i ID), hooki postępu i przetwarzania → zdarzenia `progress`, ostrzeżenia yt-dlp → zdarzenia `log`, `download_track` (wynik `path`, `reencoded`, `duration_s`, `acodec`; użycie `info_path` młodszego niż 4 h przez `process_ie_result`, a gdy nie zadziała, ekstrakcja od nowa; sprawdzenie ffmpeg/ffprobe przed pobraniem). `app/worker/extract.py`: `extract_flat` (`extract_flat="in_playlist"`), `extract_full` (info po `sanitize_info` zapisane atomowo w `cache_dir/ytdlp-info/<Extractor>-<id>.info.json`, zwraca `info_path`, `fetched_at`). Sekcje dla T19: `# == T19: sponsorblock ==` w `build_ydl_opts`, `download_chapters` i `channel_list` jako atrapy.
- Odchylenia od specyfikacji i dlaczego: `classify_error` ma dodatkowy opcjonalny argument `warnings` (brak Deno to w yt-dlp tylko ostrzeżenie, a błąd, który po nim przychodzi, to „Requested format is not available”); sygnatura z kontraktu działa bez zmian. `reencoded` jest `true` także dla mp3 (kodek źródła nigdy nie jest mp3), ale zdarzenie `log` o kodowaniu wysyłane jest tylko dla opus i m4a, bo dla mp3 kodowanie jest oczekiwane. Błąd ścieżki `tmp_dir`/`cache_dir` poza dozwolonymi folderami → kod `folder_denied`. Fixtures list formatów przygotowane ręcznie na wzór danych yt-dlp (bez sieci); skrypt `tests/record/ytdlp.py` pozwala je nagrać.
- Otwarte sprawy / potrzeby od innych zadań: Świeżość `info_path` liczona z czasu modyfikacji pliku (kilka sekund po `fetched_at`). `ydl_extra` jest dodatkowo filtrowane w procesie roboczym (zakazane klucze odrzucane), ale białą listę z kontrolą typów musi i tak zapewnić strona serwera (ustawienia). T19: SponsorBlock dopisuje postprocesory w oznaczonej sekcji przed `FFmpegExtractAudio`.
- Jak sprawdzić ręcznie: w procesie roboczym `pool.run("download_track", {...format: "opus"...})` dla linku YouTube Music → w `tmp_dir` jeden plik `.opus`, `reencoded: false`; z `format: "mp3"` → `.mp3` V0; bez ffmpeg w PATH → błąd `no_ffmpeg` z polskim komunikatem.

## T10 YouTube Music: rozpoznawanie linków, podgląd albumu, oficjalne audio — gotowe
- Zrobione:
  - `app/links.py`: `classify` dla `youtube.com`, `www.`, `m.`, `music.youtube.com`, `youtu.be`; odrzuca obce domeny, inne porty, `user@host`, schematy inne niż http(s) (polski komunikat w `LinkError.message_pl`). Typy: album YT Music (`browse/MPREb_…`, `list=OLAK5uy_…` także na youtube.com), playlista (`list=PL…/RD…/…`, `watch?list=` bez `v=`, `browse/VL…`), film (`watch?v=`, `youtu.be/`, `shorts/`, `live/`, `embed/`, music watch), kanał (`/channel/UC…`, `/@handle`, `/c/…`, `/user/…`, `music.youtube.com/channel/…`, `browse/UC…`, z opcjonalną zakładką typu `/videos`). Znormalizowany URL bez `si=`, `t=`, `index=` itd. Identyfikatory sprawdzane wyrażeniami regularnymi.
  - `app/metadata/ytmusic.py`: `album()` (browse id albo OLAK → `get_album_browse_id`) → `ReleaseMeta` z utworami OFFICIAL, numerami, długościami, rokiem, okładką w największym rozmiarze; wykonawca albumu = pierwszy z listy, „Various Artists” + `compilation` dla składanek (także gdy album nie ma wykonawcy, a utwory mają różnych). `find_official()`: wyszukiwanie `filter="songs"`, dopasowanie wykonawcy (wielkość liter, diakrytyki, „feat.”, „, ”, „&”, przyrostki „- Topic”/„VEVO”), tytułu (bez nawiasów, „feat.”, „- Remastered”) i długości ±3 s; odrzuca live/unplugged, remix, sped up/slowed/nightcore, cover/tribute, karaoke, instrumental, acoustic, demo i lyric video, chyba że są w oryginalnym tytule. `track_release()`: `get_watch_playlist` → album (też z `counterpart`) → `get_album`; dla teledysków bez albumu zapasowe wyszukanie utworu (wykonawca i tytuł muszą się zgadzać). `max_thumbnail_url()`. Wywołania ytmusicapi w `asyncio.to_thread`, wyniki w tabeli `http_cache` (metadane 30 dni, wyszukiwanie 1 dzień). Błędy ytmusicapi → `YTMusicError(message_pl)`.
  - Fixtures nagrane raz skryptem `tests/record/ytmusic.py` (OK Computer, Revival z gośćmi, składanka „90s Hits / Top 100 Songs”, wyszukiwanie „Nirvana Come As You Are”, watch playlist teledysku); dwa ręczne na wzór prawdziwych: wyszukiwanie „Eminem Walk On Water” (wersje live, sped up, remix, cover) i watch playlist utworu z albumem.
- Odchylenia od specyfikacji i dlaczego:
  - `watch?v=X&list=PL…` → film (obecność `v=` decyduje); `playlist_id` zostaje w `ParsedLink` jako informacja.
  - Kanały `/c/<nazwa>` i `/user/<nazwa>` mają `channel_id` = `"c/<nazwa>"` / `"user/<nazwa>"` (kontrakt przewiduje tylko UC… i @handle).
  - Okładka: parametr rozmiaru przepisywany na `=w3000-h3000` (reszta parametrów bez zmian). Sprawdzone 2026-12-09: serwer zwraca oryginał (1400×1400), nie powiększa; `w1200` dałoby mniej niż oryginał.
  - Zasada wersji jest symetryczna: oryginał z „(Live)” wymaga wyniku live (studyjny jest pomijany). Wyjątek: „lyrics” w oryginale nie wymaga lyric video.
  - YouTube Music nie podaje podziału na płyty: `total_discs = 1`, `disc_number = None` (podział dokłada Deezer/MusicBrainz).
  - `track_release()` zwraca `ReleaseMeta` z `tracks` zawierającym tylko ten jeden utwór (z jego numerem), żeby podgląd długiej playlisty nie niósł całych albumów.
  - `find_official()` nie zna ID wklejonego filmu, więc `original_video_id` ustawia wywołujący (T14). Brak długości wejściowej daje `uncertain`. Błąd sieci → `not_found` z powodem „YouTube Music nie odpowiedział poprawnie.”.
- Otwarte sprawy / potrzeby od innych zadań:
  - Pamięć podręczna: `ytmusic.py` używa `fetch.cache_key`, `fetch._cache_get` i `fetch._cache_put` (prywatne funkcje T02) z kluczem `ytmusicapi:<metoda>`. Przydałoby się publiczne API pamięci podręcznej w `app/fetch.py` (np. `cache_get_json`/`cache_put_json`) — decyzja koordynatora.
  - Wyjątek `YTMusicError` (z `message_pl`) nie jest w kontrakcie; T14 powinien go łapać przy `album()`.
  - Testy w `tests/test_ytmusic.py` podmieniają klienta przez `ytmusic.set_client(...)`.
- Jak sprawdzić ręcznie:
  - `python -c "from app.links import classify; print(classify('https://youtu.be/dQw4w9WgXcQ?si=x'))"`
  - Z siecią: `python -c "import asyncio; from app import db; db.init(); from app.links import classify; from app.metadata import ytmusic; print(asyncio.run(ytmusic.album(classify('https://music.youtube.com/browse/MPREb_yXhSI4FCUo6'))).album)"`
  - Ponowne nagranie fixtures: `python tests/record/ytmusic.py` (nadpisuje tylko pliki nagrywane, ręczne zostają).

## T15 UI: szkielet, ekran Pobierz i podgląd — gotowe
- Zrobione:
  - Szkielet: ciemny motyw z jednym kolorem akcentu (`style.css`), wąski pasek boczny (Pobierz, Kolejka, Biblioteka, Ustawienia) z ikonkami Lucide w `icons.svg` (`<symbol>`, `currentColor`, licencja ISC w komentarzu). Aktywna pozycja jest jaśniejsza, bez tła. Licznik przy Kolejce = `active + queued` z `GET /api/queue` i SSE `queue.changed`, ukryty przy 0 albo gdy kolejka odpowiada 501.
  - Router ekranów na hashu (`#/download` …). Ekran rejestruje się przez `ui.registerScreen(id, {render(container, ctx), onShow?})`. `render` wywołuje się raz, potem ekran jest tylko ukrywany, więc stan i subskrypcje SSE przetrwają przejście na inny ekran. Gdy moduł nie istnieje, pozycja menu pokazuje „Wkrótce”.
  - Mechanizm 4.8: `MODULES` w `app.js` (brak pliku jest cichy w JS), `registerSlot/renderSlots/hasSlot`, `loadCss`. Slot `app.banner` jest renderowany w `#banner`.
  - `api.js`: `request/get/post/put/patch/del` z `X-CSRF-Token` z ciasteczka `dlad_csrf`, `errorCode/errorMessage` (rozumie `{"detail": {...}}`). Klient SSE: jedno `EventSource` na `/api/events?topics=a,b`, czyta `onmessage` z kopertą `{topic, type, data}`, ma `subscribe(topic, fn)` (także wzorce `preview:*`/`job:*`) i łączy się ponownie z narastającym odstępem (1–15 s).
  - `ui.js`: `el`, `icon`, `button`, `buttonRow`, `toggle`, `tile`, `collapsible` (`<details>`), `modal` (`<dialog>`), `lazyList` (IntersectionObserver + kursor), `inlineEdit`, `toast`, `img` (tylko adresy tej samej domeny, `loading=lazy`).
  - Ekran Pobierz (`download.js`, `css/download.css`):
    - Pole linków: wklejenie albo Enter uruchamia podgląd, każda linia to osobny podgląd, powtórzony link nie dubluje karty. Przełącznik „Pobieraj od razu” jest pamiętany w `localStorage`; bez zapisanej wartości bierze `download_immediately` z ustawień.
    - Karta podglądu: duża okładka (miniatura; po kliknięciu pełna w oknie), album, wykonawca i rok edytowane kliknięciem (`PATCH release`), stan źródeł jako znaczniki.
    - Panel „Do sprawdzenia” pokazuje się tylko przy nierozstrzygniętych sprawach i ma przyciski akcji (`PATCH issue`).
    - Lista utworów: docelowa nazwa pliku, wersja (oficjalne audio, film albo rozdział) z przełączaniem (`PATCH track_version`), pola wyboru (wszystkie, zakres z Shift, pojedyncze).
    - „Szczegóły”: folder albumu z podpowiedziami z `/library/folders` (501 wyłącza podpowiedzi), nazwy plików, oba pola z „Przywróć automatyczną”, porównanie źródeł z wyróżnieniem różnic, sloty `download.preview` i `download.details`.
    - Panel opcji przyklejony z boku: zestaw, format z podpowiedzią, folder docelowy (gdy jest więcej niż jeden zapisywalny folder z `/system/status`), „Pobierz” przyklejony na dole. Przycisk jest aktywny od chwili utworzenia podglądu.
    - Zmiana zestawu, formatu lub folderu wysyła `PATCH {format, template?, target_root}`, żeby przeliczyć ścieżki.
    - „Pobieraj od razu” wysyła `POST /api/jobs` po `preview.updated` z `auto_ready` i pustym panelem.
    - Odpowiedź 409 `is_channel` trafia do slotu `download.link`; gdy slot jest pusty, pojawia się komunikat, że kanały będą później.
    - Powiadomienia: zgoda pytana przy pierwszym pobraniu; `job.state` = `done` daje powiadomienie przeglądarki, gdy karta jest w tle, a w innym wypadku toast. Błąd zadania daje toast.
  - `tests/ui_mock.py`: atrapa API. Używa prawdziwego routera SSE i szyny zdarzeń z T08 i ma prawdziwe CSP oraz CSRF. Atrapa podglądu uzupełnia się w ~3 s (YT Music → Deezer → MusicBrainz) i ma 3 sprawy do sprawdzenia; link z „clean” daje podgląd bez spraw. Są też presety, ustawienia, status w formacie T08, kolejka i zadania, które kończą się po ~6 s, oraz okładki jako SVG.
  - `tests/test_static_budget.py`: budżet JS+CSS < 100 kB (teraz ok. 63 kB), zakaz `innerHTML`/`outerHTML`/`insertAdjacentHTML`/`document.write`/`setAttribute('style'`, brak skryptów i stylów inline w `index.html`, symbole w `icons.svg`, test atrapy (CSP, CSRF, 202, 409).
- Odchylenia od specyfikacji i dlaczego:
  - Font: zostaje stos systemowy (`system-ui` …). Nie trzeba dołączać pliku ani licencji, budżet jest mniejszy, a czytelność dobra.
  - Przy kilku podglądach panel opcji dotyczy aktywnej karty (wyróżnionej, wybieranej kliknięciem). Każda karta pamięta własny zestaw, format i folder.
  - Kontrolki wyboru utworów to natywne `<input type=checkbox>`. Zakaz dotyczy list rozwijanych `<select>`, a tych w interfejsie nie ma.
- Otwarte sprawy / potrzeby od innych zadań:
  - T14: przycisk akcji sprawy, którego `id` pasuje do `/manual|choose|pick|select/`, otwiera wybór. Dla `release_match` jest to lista `match.candidates`, a `value` = `ref`. Dla `cover_low_res` są to kafelki okładek, a `value` = id okładki. Pozostałe akcje wysyłają `value: null`. Warto potwierdzić te nazwy akcji w kontrakcie albo dodać do `IssueAction` pole w rodzaju `needs_value`.
  - T13: `POST /jobs` dostaje `target_root` = wybrany folder albo folder biblioteki, `preset_id`, `format` i `overrides: {}`. Licznik kolejki liczy `active + queued` (pole `queued` jest w docstringu `/queue`).
  - T20: format `GET /library/folders?q=` nie jest ustalony. UI przyjmuje listę napisów albo `{items: [...]}` z napisami lub obiektami `{path|name}`.
  - Brak modułu z listy `MODULES` jest cichy w JS, ale przeglądarka i tak wypisuje w konsoli „Failed to load resource: 404” dla każdego brakującego modułu (teraz 6). Usunąć to może tylko lista modułów od serwera albo dopisanie modułów przez T16/T21 i pozostałe zadania.
- Jak sprawdzić ręcznie:
  - `python tests/ui_mock.py` i otwórz http://127.0.0.1:8766.
  - Wklej link YouTube: podgląd pojawia się od razu, a źródła i sprawy dochodzą w ciągu ~3 s.
  - „Wybierz ręcznie” otwiera listę wydań; Shift+klik zaznacza zakres; kliknięcie w wykonawcę pozwala go edytować; zestaw albo format zmienia rozszerzenia w nazwach.
  - W „Szczegółach” zmień folder i użyj „Przywróć automatyczną”.
  - „Pobierz” dodaje licznik przy Kolejce, a po ~6 s pojawia się „Pobrano album”.
  - Włącz „Pobieraj od razu” i wklej `https://youtu.be/clean`: zadanie startuje samo. `https://www.youtube.com/@kanal` daje komunikat o kanałach.

## T16 UI: Kolejka i Ustawienia — gotowe
- Zrobione:
  - Ekran Kolejka (`queue.js`, `queue.css`): karty albumów (okładka `cover_thumb`, tytuł, wykonawca, format), pasek postępu albumu (`done / total`) i bieżącego utworu (z `job.progress`: tytuł, etap, prędkość), statusy po polsku łącznie z „anulowane”, błąd zadania, „Do sprawdzenia”, rozwijana lista utworów z błędami i przyczyną (stan rozwinięcia przeżywa odświeżenie karty), Anuluj / Ponów / Log (okno z tekstem `GET /jobs/{id}/log`), podział „W toku” oraz „Gotowe i błędy” z licznikami, przyciski zbiorcze (ponów nieudane, wyczyść gotowe, wyczyść błędy; nieaktywne, gdy nie ma czego), przełącznik „Start automatyczny” i „Start”, gdy wyłączony, pasek hamulca z przyczyną, odliczaniem i „Wznów teraz”. Na żywo przez SSE `job:*`, `queue`, `system`; nowe lub usunięte zadania doczytywane po `queue.changed` (z opóźnieniem 400 ms).
  - Ekran Ustawienia (`settings.js`, `settings.css`): foldery z zapisywalnością i poleceniem `dlad folder add <ścieżka>` z „Kopiuj”; domyślny zestaw, domyślny format, szablon nazwy (3 gotowe + własny) z podglądem na żywo (300 ms, błąd z serwera po polsku, zapis tylko poprawnego szablonu); zestawy (lista, edycja w oknie: nazwa, format, szablon „Z ustawień”/gotowy/własny z podglądem, folder docelowy z dozwolonych, SponsorBlock, ReplayGain, zaawansowane opcje yt-dlp jako edytor klucz–wartość z błędem walidacji z serwera; usuwanie z potwierdzeniem tylko dla niewbudowanych); kolejność źródeł okładek (w górę / w dół); ReplayGain; 8 kategorii SponsorBlock jako przełączniki; równoległość 1/2; limit prędkości w kB/s (puste = bez limitu); cookies (ostrzeżenie o sesji konta, wgranie pliku, status, „Usuń”); status narzędzi i wersji (zielony/czerwony); tokeny PO (status + `dlad pot on` z „Kopiuj”); slot `settings.sections`. Bez natywnych `<select>`, dane tylko przez `textContent`.
  - Atrapa API `tests/ui_mock_t16.py` (port 8767): importuje `tests/ui_mock.py` i podmienia/dodaje endpointy kolejki, zadań, ustawień, zestawów, podglądu szablonu, cookies i statusu; przykładowe zadania we wszystkich stanach, animowany postęp, hamulec aktywny 90 s po starcie (`POST /api/_mock/brake` włącza go ponownie). Walidacja ustawień, opcji yt-dlp i cookies to prawdziwe funkcje z `app/settings.py`.
- Odchylenia od specyfikacji i dlaczego:
  - `GET /system/status` nie ma pola o tokenach PO, więc ekran czyta opcjonalne `status.pot.enabled` i bez niego pokazuje „Wyłączone”.
  - `--cookies-from-browser` (tryb natywny) nie ma ustawienia w kontrakcie, więc ekran obsługuje tylko plik `cookies.txt`.
  - Założenie: własny szablon zapisuje się sam dopiero po udanym podglądzie; gdy proces pomocniczy nie odpowiada (503), szablon nie jest zapisywany, a ekran pokazuje komunikat.
  - Założenie: `GET /jobs` bez filtra, z doczytaniem kolejnych stron (najwyżej 10) i podziałem na sekcje po stronie UI.
- Otwarte sprawy / potrzeby od innych zadań:
  - **Budżet rozmiaru:** JS + CSS = 100 823 B z limitu 102 400 B (zostało ok. 1,5 kB). Moduły `library`, `covers`, `channel`, `update` (T18–T22) się nie zmieszczą: koordynator musi podnieść limit albo zdecydować o minifikacji.
  - T24: dodać do `GET /system/status` pole `pot: {"enabled": bool}` (ekran już je czyta).
  - T13: `system.brake` zgodnie z docstringiem `app/jobs.py` przychodzi w temacie `system`, a `queue.changed` niesie `brake`; ekran obsługuje oba. `DELETE /jobs?state=` czyści tylko `done` i `error`, więc anulowane zostają w „Gotowe i błędy”.
  - Brak ikon „kopiuj”, „strzałka w górę”, „log” w `icons.svg` (T15); użyty `chevron-down` obrócony w CSS i przyciski z samym tekstem.
- Jak sprawdzić ręcznie: `python tests/ui_mock_t16.py`, otworzyć http://127.0.0.1:8767/#/queue i #/settings. Kolejka: pasek hamulca z odliczaniem i „Wznów teraz”, karta „A Love Supreme” z ruchomymi paskami, rozwinięcie błędów w „In Rainbows”, „Log” (linia `<script>` widoczna jako zwykły tekst), Anuluj / Ponów, przyciski zbiorcze, wyłączenie „Start automatyczny” pokazuje „Start”. Ustawienia: wpisać własny szablon z `%(nope)s` (błąd po polsku), poprawny (podgląd i zapis), nowy zestaw z opcją `outtmpl` (błąd z serwera) i `retries` = 7 (zapis), usunięcie zestawu, kolejność okładek, wgranie pliku cookies.

## T13 Kolejka, archiwum, finalizacja, CLI — gotowe
- Zrobione:
  - `app/jobs.py`: `JobManager` według docstringu-kontraktu. Harmonogram bez pętli: `_kick()` po każdej zmianie (zgłoszenie, koniec zadania, koniec hamulca, start ręczny, przełącznik), `parallel_albums` albumów naraz, w albumie `parallel_tracks` utworów (semafor). Start automatyczny z ustawienia `queue_autostart`; przy wyłączonym `POST /queue/start` zwalnia zadania czekające w tej chwili. Album: archiwum (video_id, chapter_index -1, format) — plik jest → `SKIPPED`, pliku brak → pobiera ponownie z wpisem w logu; kontrola miejsca w folderze docelowym i tymczasowym (długość × 160 kb/s × 1,2, brak długości = 300 s) → błąd `no_space`; pobieranie przez `pool.run("download_track")` (URL music.youtube.com dla OFFICIAL, www.youtube.com dla VIDEO; `info_path` z podglądu tylko, gdy < 4 h i nazwa pliku zawiera ID tego filmu; cookies, `retries`, `rate_limit_bps` z ustawień, `sponsorblock`/`ydl_extra` ze spec); zdarzenia `job.progress` i postęp utworu w pamięci; błąd utworu nie zatrzymuje albumu. Hamulec (`BRAKE_CODES`): wszystkie trwające zadania przerwane, nieukończone utwory wracają do `QUEUED`, zadania do kolejki, `system.brake` z przyczyną i czasem, po 600 s albo `POST /queue/resume` start od nowa (pobrane utwory zostają). Anulowanie: `pool.cancel`, `CANCELLED`, folder tymczasowy usunięty.
  - Finalizacja: `PROCESSING` → `preview.wait_settled` (przy `NotImplementedError` aktualny podgląd) → `naming.build_paths` w procesie pomocniczym dwa razy (najpierw bez `existing`, potem z listą plików z folderów docelowych) → kolizja przy „pomiń” = `SKIPPED` z komunikatem → `TAGGING`: okładka `covers.full_image` + `square_jpeg` do tmp, `basic_tags_for` + `write_tags`, ReplayGain (`measure_track` każdy, `measure_album` dla ALBUM, `apply`) → `paths.atomic_move` (`overwrite` przy polityce „nadpisz”) → `cover.jpg` tylko dla ALBUM (w każdym folderze z plikami albumu) → archiwum, `library_albums` (jeden wpis na folder, `formats` bez duplikatów, `mb_release_id` dla ALBUM, `origin='dlad'`, `needs_review`/`review_reasons`), `library_tracks` → usunięcie tmp i pustego `.dlad-tmp`. mutagen, ffmpeg, Pillow i przenoszenie w `asyncio.to_thread`. Co najmniej jeden udany + błędy → `DONE` z „Do sprawdzenia”; wszystkie nieudane → `ERROR` (kod pierwszego błędu).
  - Wznawianie: przy starcie zadania `DOWNLOADING/PROCESSING/TAGGING` → `QUEUED`, utwory `DOWNLOADING` → `QUEUED`; `DONE`/`SKIPPED` zostają, `DOWNLOADED`/`TAGGED` z istniejącym `tmp_path` nie są pobierane drugi raz (bez pliku → pobierane). Przy starcie: `cleanup_orphan_tmp(7, active_job_ids=…)`, usuwanie logów > 30 dni, `fetch.purge_expired()` teraz i co dobę.
  - Log zadania: `logs_dir/<id>.log` (ścieżki przez `paths.ensure_allowed`), każda linia przez `jobs.redact` (adresy → domena + ID filmu, `Cookie:`/`Authorization:` ukryte); ścieżka cookies nigdy nie trafia do logu.
  - `app/api/jobs.py`: wszystkie ścieżki z 4.5 + `GET /jobs/{id}`, `GET /queue`; `startup()/shutdown()` uruchamiają `JobManager`. `POST /jobs`: `format`/`target_root` z body idą jako nadpisania do `resolve_job_options` (walidacja folderu tam), wybrane utwory z podglądu (`selected` i niepusty `video_id`); odpowiedzi błędów `{"detail": {"code", "message_pl"}}` (404 nieznane zadanie/podgląd, 409 zły stan, 400 złe opcje/filtr/kursor, 422 zły format).
  - `app/cli.py`: `python -m app.cli download <url> [--format] [--preset]` — `db.init()`, pula, własny `JobManager(resume=False)`, `_build_preview(url, options)` (album YT Music → `ytmusic.album`, okładka `register_remote`, ścieżki przez helper, `store_preview`), potem `submit` + `start_queue` i wypisywanie zmian stanów po polsku; kod 0 = gotowe, 1 = błąd/anulowanie, 2 = zły link/opcje.
  - `app/migrations/003_jobs.sql`: tabela `job_meta` (tytuł, wykonawca, tekst do wyszukiwania, miniatura, folder, `needs_review`, `review_reasons`, tytuły utworów).
  - Testy: `tests/test_jobs.py` (21) i `tests/test_cli.py` (3), atrapa puli kopiująca pliki z `sine_files`, nazwy z prawdziwego `naming` przez `app.worker.entry.run_helper`.
- Odchylenia od specyfikacji i dlaczego:
  - Kontrakt bez zmian. Dodatki publiczne w moich plikach: `JobManager(resume=True)` (CLI używa `False`, żeby nie wznawiać cudzych zadań z bazy serwera), `JobManager.log_path()`, `jobs.JobError(code, message_pl)`, `jobs.current_preview()`, `jobs.redact()`.
  - Grupy stanów (założenie): `done` = gotowe + anulowane, `error` = błąd. Lista `active` rosnąco po dacie (kolejność w kolejce), pozostałe malejąco; kursor `"<created_at>:<id>"`. `q` szuka każdego słowa w tytule i wykonawcy bez rozróżniania wielkości liter (także polskie litery, przez `casefold` zapisany w `job_meta`).
  - `retry` ponawia utwory `ERROR` i nieukończone; dla zadania bez takich utworów 409. `retry-failed` obejmuje zadania `error` i `done` z nieudanymi utworami. Zadanie ponowione albo wstrzymane hamulcem startuje także przy wyłączonym starcie automatycznym.
  - „Do sprawdzenia” biblioteki: ponowne pobranie w tym samym formacie zastępuje przyczyny (np. udane ponowienie czyści flagę), inny format je dokłada.
  - Utwory-rozdziały (`AudioOrigin.CHAPTER`) dostają błąd „Pobieranie rozdziałów jeszcze nie działa.” — miejsce dla T19 oznaczone `# == T19: chapters ==` w `_prepare_tracks`.
  - Anulowanie w trakcie przenoszenia plików nie przerywa przenoszenia (zadanie kończy się jako gotowe), żeby nie zostawić pół albumu bez wpisów w archiwum.
  - Migracja 003 ma `CREATE TABLE IF NOT EXISTS`, a `JobManager.start()`/`submit()` tworzą tabelę, gdy jej brak: baza, która ma już `user_version = 5` (z 005 T11), pominęłaby 003 w `db.init()`.
- Otwarte sprawy / potrzeby od innych zadań:
  - Koordynator: `db.init()` stosuje tylko migracje o numerze większym niż `user_version`, więc numer przydzielony „w dziurę” (003 po 005) nie zadziała na istniejących bazach. U mnie jest obejście; T20 (004) i inne zadania z niższym numerem trafią na to samo — warto w `db.py` zapisywać listę zastosowanych migracji albo przydzielać rosnące numery.
  - T14: `get_preview` i `wait_settled` są wołane, `NotImplementedError` obsłużony. Klucze utworów muszą być stabilne między podglądem a finalizacją (utwór, którego klucza nie ma w podglądzie po `wait_settled`, nie jest finalizowany).
  - T16: zdarzenia: `job.state` (pełny słownik zadania) przy każdej zmianie stanu zadania lub utworu, `job.progress` (procent pobierania utworu, etapy `tag`/`replaygain`/`move`/`postprocess`), `queue.changed` (`status()`), `system.brake`. Pole `percent` utworu w `job.state` = ostatni znany procent pobierania.
  - T17: przełączyć `cli._build_preview` na `preview.create_preview` + `wait_settled`.
  - T20: `library_albums.folder_path`, `library_tracks.path` i `archive.path` są ścieżkami bezwzględnymi; `cover_path` = ścieżka `cover.jpg` albo NULL.
- Jak sprawdzić ręcznie:
  - `python -m app.cli download "https://music.youtube.com/browse/MPREb_ZczMnAn96f2"` z `XDG_DATA_HOME`/`XDG_CONFIG_HOME` w folderze tymczasowym i `library` w nim (sprawdzone 2026-12-09: Kult „Spokojnie”, 10 utworów opus w ok. 70 s, w folderze tylko 10 plików `.opus` i `cover.jpg`, tagi: TITLE, ARTIST, ALBUM, ALBUMARTIST, TRACKNUMBER, TRACKTOTAL, DATE, okładka, R128_TRACK_GAIN, R128_ALBUM_GAIN; log bez cookies, adresy skrócone do domeny i ID).
  - Serwer: `POST /api/jobs` z `preview_id`, potem `GET /api/jobs/{id}`, `GET /api/jobs/{id}/log`, `GET /api/queue`; SSE `GET /api/events?topics=queue,system,job:*`.

## T14 Podgląd przyrostowy, łączenie metadanych, „Do sprawdzenia” — gotowe
- Zrobione:
  - `POST /preview` (202 `{id}`, zły link → 400 `bad_link`, kanał → 409 `is_channel`), `GET /preview/{id}` (pamięć, potem baza), `PATCH /preview/{id}` z walidacją (400 z `message_pl`, 404 nieznany id). Każdy etap i każdy PATCH zapisuje podgląd (`store_preview`) i publikuje `preview.updated` na `preview:<id>`.
  - Album YT Music: pierwszy podgląd z ytmusicapi, potem w tle okładki (YT Music, Deezer `cover_xl`), Deezer (`find_best`), MusicBrainz (`match_release`); po każdym kroku łączenie, ścieżki, sprawy.
  - Playlista: `extract_flat` → układ PLAYLIST, `track_release` w tle (najwyżej 4 naraz) ustawia `track.release`, tytuł i wykonawcę z albumu; bez Deezera i MusicBrainz.
  - Film: `extract_full` (pierwszy podgląd jako SINGLE z filmu), potem `find_official`: pewne z albumem → ALBUM z jednym utworem (dalej Deezer/MB jak dla albumu), pewne bez albumu → SINGLE z oficjalnym audio, niepewne → sprawa `audio_match` (domyślnie film), brak → SINGLE z filmu.
  - `merge.merge`: tylko pola podstawowe, MB (gdy `match.chosen` = MB) → Deezer → YT Music; utwory łączone po pozycji i długości (±3 s), potem po tytule; z MB tytuły, wykonawcy, numery, płyty, `mb_recording_id`; z Deezera rok, numery i płyty; utwory YouTube bez odpowiednika zostają. Lista rozbieżności `{field, track_key, values, chosen}`.
  - Sprawy: `release_match` (`use:<ref>`, `keep`, `manual` z value = ref albo dict pól albumu), `mismatch:<pole>` (album, wykonawca albumu, rok, liczba utworów; `source:<źródło>`), `collision` (`skip`/`overwrite`/`number`), `duplicate` (SQL na `library_albums`: `mb_release_id` albo wykonawca+tytuł bez wielkości liter; `download`/`cancel`), `cover_low_res` (`keep`, `choose` z value = id okładki), `audio_match` (`use_official`/`keep_video`). Rozstrzygnięte sprawy zostają na liście z `resolved`.
  - Ścieżki: `naming.build_paths` przez `pool.helper` po każdej zmianie; dwa przebiegi: najpierw bez `existing`, potem z listą plików z folderów docelowych (przez `paths.safe_join`).
  - `auto_ready` = są utwory, żadne źródło nie czeka (dla playlist `track_release` nie blokuje), okładki zarejestrowane, wszystkie sprawy rozstrzygnięte i żadna nie ma „Anuluj”. `wait_settled` czeka na koniec wszystkich źródeł i okładek.
- Odchylenia od specyfikacji i dlaczego (założenia, do wpisania w `docs/decyzje.md` przez koordynatora):
  - Klucz utworu filmu to zawsze wklejony `video_id` (stały przy przełączaniu wersji); `video_id` = audio do pobrania, `original_video_id` = wklejony film. T13 powinien używać `full_info_path` tylko, gdy `track.video_id` == wklejony film.
  - Singiel (film bez albumu): bez Deezera i MusicBrainz (nie ma albumu do porównania), okładka z miniatury filmu (`i.ytimg.com`). Brak oficjalnego audio nie uruchamia `track_release` (audio filmu z tagami albumu byłoby niespójne).
  - Rozbieżności ważnych pól są sprawą `mismatch` dopiero po zakończeniu MusicBrainz i blokują „Pobieraj od razu” (zgodnie z PROMPT.md); rok różni się często (MB wydanie vs reedycja w Deezerze).
  - Wybór okładki: Deezer ≥ 600, potem największa ≥ 600 według krótszego boku, potem YT Music.
- Otwarte sprawy / potrzeby od innych zadań:
  - Kontrakt `Preview` nie ma pola na błąd całego podglądu ani na listę rozbieżności. Obejście: błąd → status źródła `error`, `sources[źródło] = {"error": …}` i komunikat w `match.reasons`; rozbieżności UI porównuje sam z `sources` (każde źródło ma pola podstawowe i listę utworów). `sources[USER]` = poprawki użytkownika. Po restarcie stan odtwarzany jest z `sources` i rozstrzygniętych spraw (szablon wraca do domyślnego, format z rozszerzenia ścieżek).
  - T12: na prawdziwym OK Computer MB zwraca „uncertain” (3 pobrane wydania mają 4 utwory różniące się > 3 s, dwa niepobrane kandydaty mają pustą listę różnic) — warto sprawdzić w T12/T17.
  - `library.find_duplicate` to wciąż atrapa; T14 używa własnego zapytania SQL.
- Jak sprawdzić ręcznie: wkleić link albumu YT Music i obserwować SSE `preview:<id>`; prawdziwe pomiary (świeża pamięć podręczna): OK Computer — pierwszy podgląd 0,95 s, Deezer 1,4 s, MusicBrainz 6,4 s; film „Don't You (Forget About Me)” — pierwszy podgląd 3,7 s (pełna ekstrakcja), oficjalne audio 5,1 s, MB 7,9 s.

## T17 Integracja M2 — gotowe
- Zrobione: CLI przez `preview.create_preview` + `wait_settled` (album, playlista, film; kanał i duplikat → kod 2); tolerancja długości MB i łączenia: max(3 s, 2%) (karta użytkownika); teledyski w albumach YT Music (videoType ≠ ATV) zastępowane oficjalnym audio, niepewne → sprawa `audio_match:<klucz>`; Deezer: zwykłe wyszukiwanie, gdy filtr `artist:` nic nie zwraca (Eminem – Revival); nagłówek karty pojedynczego filmu; `TESTY_RECZNE.md` (M1, M2).
- Sprawdzone na prawdziwej sieci: OK Computer (CLI i UI, MB pewne, 3 teledyski → oficjalne audio, równa głośność), Revival (UI, 19/19, Deezer ok), teledysk Paranoid Android („Do sprawdzenia” → oficjalne audio → automatyczne pobranie), „Pobieraj od razu” bez spraw, tagi tylko podstawowe.
- Pokaz M2 (2026-12-10): uwagi użytkownika do wyglądu wprowadzone (zestawy ukryte, „Pobieraj bez klikania”, ikony i dymki „i”, układ na telefonie); kroki M2 1–5 przechodzą na prawdziwej sieci w świeżej bibliotece próbnej. Poprawki z pokazu: licznik w Kolejce liczy pobrane utwory (podczas tagowania „19 / 19”, nie „0 / 19”); utwór z archiwum z innego folderu (singiel pobrany przed albumem) kopiowany do albumu zamiast pomijany; krótsza podpowiedź w polu linków.
- Odchylenia: `PROMPT.md` jest tylko do odczytu; zmiany reguł (tolerancja, zestawy, „Start automatyczny”, kopia z archiwum) zapisane w `docs/decyzje.md`.
- Otwarte sprawy:
  - Oficjalne audio z teledysku bierze album z `track_release`; dla Paranoid Android wyszedł singiel (6 utw.) zamiast OK Computer — preferować album.
  - Pliki statyczne bez `Cache-Control`: po aktualizacji przeglądarka trzyma stary JS (T24/T08).
  - ReplayGain mierzy każdy plik 3 razy, po kolei (~50 s na 19 utworów); szczyt albumu można wziąć z pomiarów utworów (T06).
  - Próg ±3 s dla teledysk → oficjalne audio (`ytmusic.py`) zostaje; Paranoid Android różni się o 5 s, więc pyta.
- Jak sprawdzić ręcznie: `TESTY_RECZNE.md`.

## T22 Aktualizacje yt-dlp — gotowe
- Zrobione:
  - `app/updates.py`: sprawdzanie PyPI (`fetch.get_json`, bez pamięci podręcznej) 30 s po starcie i potem co 24 h; para yt-dlp + yt-dlp-ejs z `requires_dist` (przypięcie `==` z extra `default`); odrzucanie wydań `dev`/`rc` i wycofanych; porównanie wersji liczbowe (`2026.12.06` = `2026.12.6`).
  - Instalacja w tle, `pip` z listą argumentów, limit 600 s, zawsze `--only-binary=:all:`, `--disable-pip-version-check`, `--no-input`. Natywnie `--upgrade "yt-dlp[default,secretstorage]==X"`; w kontenerze `--no-deps --target <data>/tmp/pylib-X-…` z `yt-dlp==X yt-dlp-ejs==Y`, potem `os.rename` do `pylib/X` (folder pojawia się w całości). Po instalacji `pool.recycle()`, w kontenerze sprzątanie `pylib` (zostaje najnowszy; dowiązania usuwane jako dowiązania), reset pamięci `GET /system/status`.
  - Stan w tabeli `update_state` (migracja `006`); instalacja przerwana restartem zgłaszana jako błąd.
  - API: `GET /system/update` (stan, tylko odczyt), `POST /system/update` z `{"action": "install"}` (domyślnie) albo `{"action": "check"}`; 409 `busy` / `no_update` / `up_to_date`.
  - UI (`update.js`, `update.css`): banner w slocie `app.banner` („Jest nowa wersja yt-dlp…”, „Aktualizuj”, ✕ ukrywa do następnej wersji, w `localStorage`), karta „Aktualizacje yt-dlp” w slocie `settings.sections` (zainstalowana, w kontenerze z dopiskiem skąd; najnowsza w PyPI; data sprawdzenia; „Aktualizuj yt-dlp”, „Sprawdź teraz”; dymek `ui.info`). Podczas instalacji kręciołek i odpytywanie co 3 s jako zapas dla SSE; toast po końcu.
- Odchylenia od specyfikacji i dlaczego:
  - (założenie) Natywnie instaluję wersję przypiętą (`==X`) i z extra `secretstorage` (jak `pyproject.toml`) zamiast gołego `-U "yt-dlp[default]"`: zainstalowana jest dokładnie wersja pokazana w UI, a `secretstorage` nie wypada z wymagań. Parę z yt-dlp-ejs i tak dobiera pip.
  - (założenie) Pierwsze sprawdzenie 30 s po starcie, nie od razu: start aplikacji i puli procesów nie czeka na sieć; banner przychodzi przez SSE.
- Otwarte sprawy / potrzeby od innych zadań:
  - Kontrakt 4.4 ma jeden typ zdarzenia `system.update_available`. Obejście: zdarzenie zawsze niesie pełny stan (`GET /system/update`), także o przebiegu instalacji (`status`: idle | installing | done | error). Koordynator może dopisać to do kontraktu.
  - `POST /system/update` z polem `action` (sprawdzenie na żądanie) — rozszerzenie wewnątrz własnej ścieżki; warto dopisać do 4.5.
  - Do `docs/decyzje.md` (nie mój plik) warto przenieść dwa założenia z punktu wyżej.
- Jak sprawdzić ręcznie:
  - Serwer na folderze próbnym (przepis w `TESTY_RECZNE.md`), w bazie `UPDATE update_state SET latest='2099.1.1'` i odświeżenie strony: banner nad ekranem i karta w Ustawieniach pokazują nową wersję; ✕ chowa banner do następnej wersji. „Sprawdź teraz” wraca do prawdziwej wersji z PyPI i pokazuje „Masz najnowszą wersję”.
  - Pełna aktualizacja (prawdziwy pip) tylko w trybie kontenerowym na folderze próbnym: po „Aktualizuj” w `pylib/` zostaje jeden folder z nową wersją, a w Narzędziach wersja yt-dlp zmienia się po zakończeniu trwających zadań.
  - Sprawdzone w podglądzie (komputer i 375 px, bez poziomego przewijania): banner, karta, ✕; prawdziwe zapytanie do PyPI rozpoznało parę 2026.12.6 + yt-dlp-ejs 0.9.0. Nie sprawdzono: kliknięcia „Aktualizuj” z prawdziwym pip (zakaz w zadaniu), testy to atrapa pip.

## T23 Tryb kontenerowy — gotowe
- Zrobione: `packaging/Containerfile` (python:3.12-slim, ffmpeg z apt, Deno z `denoland/deno:bin-2.9.9`, zależności z `pyproject.toml` przez `--only-binary=:all:`, `PYTHONDONTWRITEBYTECODE=1`, `DLAD_MODE=container`, uvicorn na `0.0.0.0:8765` w kontenerze); `packaging/compose.yaml` jeden dla `docker compose` i `podman compose` (`user: "${PUID}:${PGID}"`, `read_only`, `tmpfs: /tmp`, `cap_drop: [ALL]`, `no-new-privileges:true`, port tylko `127.0.0.1:${DLAD_PORT}:8765`, `DLAD_PORT`, `HOME` i `DENO_DIR` w folderze danych, montowania pod tymi samymi ścieżkami co na hoście). Gałąź kontenerowa w `dlad`: `install container`, `up`, `down`, `logs`, `update` (przebudowa `build --no-cache` i restart działającego kontenera), `doctor` (wersje z obrazu), `folder add|remove` (generuje `compose.override.yaml` w folderze konfiguracji i uruchamia działający kontener ponownie), `autostart on|off` (`restart: always`/`"no"` w override; Docker: sprawdza `docker.service` i pokazuje polecenie; Podman: `systemctl --user enable podman-restart.service`, bez linger), `uninstall` (kontener, obraz, override; o dane pyta osobno). Wykrywanie silnika (Docker, Podman, `docker` z podman-docker liczony jako Podman, wybór przez `DLAD_ENGINE`) i trybu bez roota (`docker info` SecurityOptions z `rootless`, `podman info` `.Host.Security.Rootless`); Podman z rootem i uruchomienie przez sudo są odrzucane. Testy `tests/test_compose.py` (23) na atrapach `docker`/`podman`.
- Odchylenia od specyfikacji i dlaczego:
  - Poza folderem danych i bibliotekami montowany jest też folder konfiguracji `~/.config/dlad` **tylko do odczytu**, bo `app/config.py` czyta stamtąd `config.toml` (biblioteka, lista folderów).
  - Dodatkowy plik `packaging/Containerfile.dockerignore` (spoza listy zadania): kontekst budowania to cały projekt, a obraz potrzebuje tylko `app/` i `pyproject.toml` (bez `.venv`, `.git`). Docker czyta go obok Containerfile; czy Podman/Buildah też — niesprawdzone, bez niego budowanie i tak działa, tylko wolniej.
  - Silnik i autostart zapisane w `config.toml` jako dodatkowe klucze `container_engine` i `container_restart` (aplikacja wkłada je do `Config.extra` i ignoruje); kontrakt bez zmian.
  - Folder z listy, którego nie ma (odłączony pendrive), jest pomijany w override z ostrzeżeniem, żeby kontener w ogóle wstał.
  - W `dlad` wydzielona wspólna funkcja `ask_install_settings` (pytania o bibliotekę i kontakt MusicBrainz) i `open_app`; zachowanie trybu natywnego bez zmian (testy T07 zielone). `install container` wyłącza usługę natywną `dlad.service`, jeśli jest zainstalowana, żeby nie zajmowała portu.
  - Zmieniony test T07 `test_install_container_not_available_yet` (sekcja `# == T23 ==` w `tests/test_dlad_script.py`), bo tryb kontenerowy już działa: teraz sprawdza komunikat o braku Dockera i Podmana.
- Otwarte sprawy / potrzeby od innych zadań:
  - T22: w kontenerze `pip install --target pylib/...` musi używać `sys.executable -m pip` (pip jest w obrazie, `PIP_NO_CACHE_DIR=1`, system plików obrazu tylko do odczytu, zapis tylko w folderze danych).
  - T25: README — instalacja w kontenerze, `DLAD_ENGINE`, `loginctl enable-linger` dla startu bez logowania, Podman z `docker-compose` wymaga `podman.socket`.
  - Na dystrybucjach z SELinux (Fedora) montowania mogą wymagać etykiet `:z`; na Archu nie dotyczy, nie dodane (opcja zmienia etykiety plików na hoście).
- Jak sprawdzić ręcznie: `TESTY_RECZNE.md` → „Tryb kontenerowy (T23)” (Docker z rootem, Docker bez roota, Podman bez roota). Obraz nie był budowany ani uruchamiany w trakcie zadania.

## T20 Biblioteka: backend — gotowe
- Zrobione: `app/library.py`, `app/api/library.py`, migracja `004_library.sql` (stan skanu, pamięć podręczna okładek siatki), `tests/test_library.py` (testy bez sieci).
  - Skan istniejącej kolekcji (mutagen przez `tagging.read_tags`): pomija `.dlad-tmp`, ukryte foldery i luźne pliki w korzeniu; działa przyrostowo, a `full` czyta wszystko od nowa; usuwa wpisy znikniętych plików i puste albumy. Startuje przy pierwszym uruchomieniu (hak `startup`) i na żądanie (`POST /library/scan`), w tle.
  - Lista z kursorem, wyszukiwaniem i filtrem „Do sprawdzenia” (`?filter=review`). Okładki w siatce pochodzą z `cover.jpg` albo z okładki osadzonej w pierwszym utworze i są rejestrowane w `covers.py`.
  - Podpowiedzi folderów i dokładnej pisowni wykonawcy (`beatles/X` → `The Beatles/X`).
  - Prawdziwe `find_duplicate`: najpierw ID MusicBrainz, potem wykonawca + tytuł bez wielkości liter, akcentów i interpunkcji („The X” = „X”).
  - Zmiana folderu: przenosi wszystkie pliki audio we wszystkich formatach i `cover.jpg`, wszystko albo nic. Człony nazwy idą przez `naming.sanitize_component`. Aktualizuje `library_tracks`, `archive` i `job_tracks.final_path`, sprząta puste foldery.
  - Odśwież metadane: najpierw różnice (album, utwory, stare i nowe nazwy) bez zmian na dysku, potem zastosowanie: tagi (z zachowaniem okładki i ReplayGain) i nazwy przez `naming.build_paths` z globalnym szablonem.
  - Sprawdź kompletność względem wydania w MusicBrainz: brakujące utwory z listą formatów, w których ich brak, i wpis „Brakuje N utworów…” w „Do sprawdzenia”. „Dobierz brakujące” (`{"fetch_missing": true}`) tworzy podgląd z linku, z którego album pobrano, z zaznaczonymi tylko brakującymi utworami.
  - Zmiana okładki: `cover.jpg` tylko dla albumu, osadzenie w każdym pliku.
  - Usuń z archiwum.
  - Odsłuch z `Range` (`FileResponse` ze Starlette: 206 i 416). Serwuje tylko pliki audio z dozwolonych folderów, bez dowiązań prowadzących na zewnątrz.
  - Otwórz folder: `gdbus … ShowFolders`, w zapasie `xdg-open`. Tylko w trybie natywnym; w kontenerowym odpowiedź 409 `container_mode`.
- Odchylenia od specyfikacji i dlaczego:
  - Odśwież metadane korzysta tylko z MusicBrainz, bo Deezer i YT Music wymagałyby linku źródłowego i całego potoku podglądu.
  - Album bez ID MusicBrainz dostaje je z pewnego dopasowania (`match_release`); przy niepewnym zwracane jest 409 `no_match`.
  - Albumy ze skanu nie mają linku źródłowego, więc „Dobierz brakujące” jest dla nich niedostępne (`can_fetch_missing: false`).
  - Postęp skanu widać tylko w `GET /library` (pole `scan`), bez nowego typu zdarzenia SSE, żeby nie zmieniać kontraktu 4.4.
- Otwarte sprawy / potrzeby od innych zadań:
  - `app/preview.py` (T14) ma własne `_find_duplicate`, które porównuje tylko bez wielkości liter. Warto przełączyć je na `library.find_duplicate`; plik nie należy do T20.
  - Kształty odpowiedzi dla T21 są opisane w docstringu `app/api/library.py` i w `app/library.py`.
  - Kopiuj ścieżkę w trybie kontenerowym: `folder_path` jest w `GET /library/{id}` (to ścieżka wewnątrz kontenera).
- Jak sprawdzić ręcznie:
  1. Ustaw XDG w folderze tymczasowym (przepis w `TESTY_RECZNE.md`) z kilkoma albumami w bibliotece i uruchom aplikację.
  2. `GET /api/library`: pole `scan.state = done`, albumy z okładkami.
  3. `GET /api/library/folders?q=beatles`.
  4. `POST /api/library/<id>/move {"folder": "X/Y"}`.
  5. `POST /api/library/<id>/completeness` dla albumu pobranego przez dlad.
  6. Odtwórz `audio_url` w przeglądarce; przewijanie wysyła zapytania Range.
  7. `POST /api/library/<id>/open`.

## T18 Okładki z kilku źródeł — gotowe
- Zrobione: `app/cover_sources.py` (Cover Art Archive po `mb_release_id`, iTunes, Deezer; rejestracja przez `covers.register_remote`; kolejność ze `cover_sources_order`; domyślny wybór: pierwsza ≥ 600×600 według kolejności źródeł, przy remisie kwadratowa i większa, a gdy żadna nie ma 600 px — największa), `app/metadata/itunes.py` (dokładnie 1 zapytanie, rozmiar `9999x9999bb`, czyli oryginał), API `POST /covers/search`, `/covers/from-url` (przez `fetch_untrusted_image`), `/covers/upload` (przez `verify_uploaded_image`); z `preview_id` okładka trafia do podglądu (wklejona i wgrana od razu zostaje wybrana). W `preview.py` (sekcja T18) po MusicBrainz szukane są okładki z CAA i iTunes; sprawa `cover_low_res` i `auto_ready` czekają na to wyszukiwanie. Frontend: siatka kafelków w slocie `download.details` (źródło, rozdzielczość, ramka zaznaczenia, podgląd w pełnym rozmiarze z „Użyj tej okładki” / „Zamknij”, kafelki „Wklej adres obrazka” i „Wgraj własny plik”) oraz eksporty `coverGrid` i `openCoverPicker` dla Biblioteki (T21). Testy w `tests/test_cover_sources.py`, fixtures iTunes nagrane `tests/record/itunes.py`.
- Odchylenia od specyfikacji i dlaczego:
  - Deezer daje `cover_xl` (1000×1000), a nie większy rozmiar z adresu: CDN Deezera skaluje do dowolnego zamówionego rozmiaru (1900 działa, 3000 → 403), więc rozdzielczość nie mówiłaby nic o oryginale.
  - Domyślna okładka w podglądzie idzie teraz według kolejności źródeł z Ustawień (CAA, iTunes, Deezer, YouTube), a nie „Deezer, gdy ≥ 600” z założenia T14 (docs/decyzje.md 2026-12-09). Do dopisania w `docs/decyzje.md` przez koordynatora.
  - Haki w `preview.py` są tylko w sekcji T18: podmieniają `_enrich_musicbrainz` (opakowanie) i `_pick_cover` przez ponowną definicję nazwy na poziomie modułu (`# noqa: F811`).
  - `cover_sources.search` ma dodatkowy, opcjonalny argument `sources` (podgląd pyta tylko CAA i iTunes, bo Deezer i YouTube rejestruje już T14). Kontrakt bez zmian dla dotychczasowych wywołań.
  - Okładki z CAA mają `Source.COVERARTARCHIVE` (jest w `models.py`).
- Otwarte sprawy / potrzeby od innych zadań:
  - **Poza listą plików**: dopisałem po jednej sekcji `# == T18: no cover search … ==` w fixture `world` w `tests/test_preview.py` i w fixture `fake` w `tests/test_cli.py` (podmiana `cover_sources.search` na pustą). Bez tego testy T14/T17 robiły prawdziwe zapytania do iTunes i CAA (i jeden test padał, gdy sieć była dostępna). Proszę o akceptację.
  - Testy nie blokują sieci globalnie; warto by `conftest.py` odcinał sieć (np. transport fetch.py), żeby takie wycieki wychodziły od razu.
  - T21: „Zmień okładkę” → `import('./covers.js')` i `openCoverPicker({artist, album, mbReleaseId, chosen, onChoose: (id) => api.post('/library/{id}/cover', …)})`. Wklejona/wgrana okładka bez `preview_id` jest tylko rejestrowana, wybór robi `onChoose`.
  - `register_remote` (kontrakt T11) pobiera pełny obraz od razu, żeby znać wymiary, więc „pełny obraz dopiero przy podglądzie” nie jest spełnione dosłownie; przeglądarka i tak dostaje tylko miniatury, a pełny obraz dopiero przy kliknięciu.
- Jak sprawdzić ręcznie: wkleić album z YT Music (np. Radiohead – OK Computer), rozwinąć „Szczegóły” → sekcja „Okładka”: kafelki YouTube Music, Deezer, iTunes (np. 4000×4000), Cover Art Archive (gdy MusicBrainz dopasował wydanie z okładką); domyślnie zaznaczona pierwsza ≥ 600 px według kolejności z Ustawień. Klik w kafelek → duży podgląd, „Użyj tej okładki” zmienia okładkę w nagłówku podglądu. „Wklej adres obrazka” z publicznym obrazkiem → nowy kafelek „Własna”, wybrany; adres `http://127.0.0.1/…` → komunikat błędu. „Wgraj własny plik” z PNG/JPG → nowy kafelek. Zmiana kolejności źródeł w Ustawieniach zmienia domyślny wybór w nowym podglądzie. Telefon 375 px: siatka 2 kolumny, bez przewijania w bok (`document.documentElement.scrollWidth` = 375), dymek „i” przy „Okładka” rozwija się pod nagłówkiem na całą szerokość.

# Przegląd bezpieczeństwa (T26)

Autor: niezależny recenzent (nie pisał kodu). Stan kodu: gałąź `main`, commit `f02405f`. Data: 2026-12-16.
Zakres: każdy punkt „Bezpieczeństwo” z `PROMPT.md`, każda twarda zasada z `CLAUDE.md`, furtka tokenów PO (T24).
Metoda: czytanie kodu z numerami linii oraz próby obejścia napisane jako testy w `tests/security/`
(bez sieci, bez zmian w kodzie aplikacji). Co jest podane jako „potwierdzone”, zostało pokazane testem
albo uruchomieniem; co „niepewne”, jest tak oznaczone.

## Wynik w skrócie

- Nie znalazłem luk krytycznych ani wysokich. Główne obrony działają: Host, Origin, CSRF, ścieżki, SSRF
  dla „Wklej adres obrazka”, biała lista opcji yt-dlp, `textContent`, CSP, cookies `0600`.
- Znalazłem **17 problemów**: 1 średni, 16 niskich. Każdy ma test `xfail(strict=True)` (dziś nie przechodzi;
  po naprawie test zacznie przechodzić i `strict` zmusi do zdjęcia znacznika `xfail`).
- Dodałem też ok. 500 przypadków testowych potwierdzających, że zabezpieczenia działają (regresja).
- Wynik `pytest -q`: wszystkie zielone, 37 testów `xfail` (po jednym lub kilka przypadków na znalezisko), 1370 zielonych.

| ID | Waga | Co | Gdzie |
|----|------|----|-------|
| S-13 | **średnia** | Serwer tokenów PO (obraz firm trzecich) jest w tej samej sieci co API dlad, które nie ma logowania | `packaging/compose.yaml` |
| S-01 | niska | Kontrola wtyczki pomija `__pycache__`: podrobiony `.pyc` uruchamia niesprawdzony kod | `app/pot.py:111` |
| S-02 | niska | Kontrola wtyczki ufa plikowi RECORD z tego samego folderu | `app/pot.py:70-114` |
| S-03 | niska | Strażnik wtyczek „otwiera się”, gdy yt-dlp zmieni swoje API wtyczek | `app/worker/entry.py:126-143` |
| S-04 | niska | Adresy okładek z Deezera i YouTube Music nie są filtrowane; pobranie zaufane idzie za przekierowaniami bez kontroli IP | `app/metadata/deezer.py:270`, `app/metadata/ytmusic.py:201`, `app/fetch.py:208` |
| S-05 | niska | Folder danych `0755`, baza `0644` | `app/db.py:44` |
| S-06 | niska | Wersja z odpowiedzi PyPI nie jest sprawdzana składniowo | `app/updates.py:117` |
| S-07 | niska | `safe_join` odrzuca poprawne nazwy zaczynające się od `~` (wykonawca „~A”) | `app/paths.py:109` |
| S-08 | niska | Dowiązanie `cover.jpg` daje HTTP 500 zamiast czytelnego błędu (zapis poza folder jest blokowany) | `app/library.py:688-716` |
| S-09 | niska | Redakcja logów nie obejmuje zapisu `{'Cookie': '…'}`, a `redact` w procesie roboczym nie czyści Cookie ani Authorization | `app/jobs.py:125`, `app/worker/download.py:146` |
| S-10 | niska | Wyrażenia z `$` przyjmują końcowy znak nowej linii | `app/settings.py:455` i inne |
| S-11 | niska | Proces roboczy ma tylko czarną listę opcji yt-dlp (`ffmpeg_location`, `proxy` przechodzą) | `app/worker/download.py:56,295` |
| S-12 | niska | Przypięcia serwera tokenów: 7-znakowy prefiks commita i tag obrazu zamiast skrótu | `app/pot.py:38,41`, `dlad:1238` |
| S-14 | niska | Kontener serwera tokenów bez `read_only` (już odnotowane w T24) | `packaging/compose.yaml:67` |
| S-15 | niska | Szerokość pola w szablonie (`%(album)50000s`) zawiesza proces nazewnictwa | `app/settings.py:135` |
| S-16 | niska | Id większe niż 2^63 w adresie daje HTTP 500 | `app/db.py:72` |
| S-17 | niska | Nazwa pliku złożona z samych kropek wyrzuca plik obok folderu albumu | `app/naming.py:253` |

## Znaleziska

Dla każdego: wpływ, jak odtworzyć (test), poprawka. Wszystkie testy są w `tests/security/`.

### S-13 (średnia): serwer tokenów PO ma dostęp do API dlad

- Co: w `packaging/compose.yaml` usługi `dlad` i `pot` nie mają `networks:`, więc dzielą domyślną sieć projektu.
  Wewnątrz kontenera dlad nasłuchuje na `0.0.0.0:8765`. Obraz `pot` to obraz firmy trzeciej, przypięty tylko tagiem
  (S-12). Kontener w tej samej sieci może wysłać do `http://dlad:8765` zapytania z własnym `Host: 127.0.0.1:8765`,
  `Origin: http://127.0.0.1:8765` i dowolnym, zgodnym ciasteczkiem i nagłówkiem CSRF (to „double submit”, token nie jest
  tajny wobec klienta, który sam go wybiera).
- Wpływ (tylko tryb kontenerowy z włączoną furtką PO): kto przejmie obraz `pot` (kompromitacja tagu, łańcuch dostaw),
  dostaje pełne API: nadpisanie i kasowanie cookies, kolejkowanie pobrań, przenoszenie albumów w bibliotece,
  zmiana ustawień. Odczytu zawartości cookies API nie daje.
- Odtworzenie: `tests/security/test_static_rules.py::test_token_server_is_on_a_network_the_dlad_api_is_not_on` (xfail).
- Poprawka: dać `pot` własną sieć (`networks: [tokens]`) i podłączyć do niej także `dlad` (żeby wtyczka dosięgała `pot`),
  ale zablokować ruch odwrotny: sieć `tokens` z `internal: true` nie rozwiąże problemu, bo `dlad` w niej jest.
  Realnie: albo (a) `dlad` nasłuchuje w kontenerze tylko na interfejsie sieci „front” (publikowany port), a `pot` jest w sieci
  „tokens”, w której `dlad` nie ma wpisu `aliases` i nie nasłuchuje (uvicorn `--host` na adres interfejsu „front”), albo
  (b) dodać do API token dostępu dla klientów spoza przeglądarki. Najprostsze: (a).

### S-01 (niska): podrobiony `.pyc` omija kontrolę wtyczki

- Co: `verify_plugin` pomija wszystko w `__pycache__` (`app/pot.py:111`) z założeniem, że Python nie importuje
  plików „sourceless”. To prawda tylko, gdy nie ma źródła. Gdy jest źródło (`getpot_bgutil.py`), Python
  woli `__pycache__/getpot_bgutil.cpython-XY.pyc`; `.pyc` typu „unchecked hash-based” jest ładowany bez porównania ze źródłem.
- Wpływ: kto potrafi zapisać w `<dane>/pot/plugin/…`, uruchamia kod w procesie roboczym mimo zdanej kontroli.
  Ten sam atakujący może jednak zapisać `pylib/<nowsza wersja>/yt_dlp` (S: zob. „Uwagi”), więc to głębsza obrona, nie nowa granica.
- Odtworzenie (potwierdzone, kod się wykonał): `test_plugins.py::test_forged_pyc_in_pycache_does_not_get_past_the_plugin_check`.
- Poprawka: odrzucać każdy plik w `__pycache__` (albo usuwać `__pycache__` przed startem i uruchamiać proces roboczy
  z `PYTHONDONTWRITEBYTECODE=1`, jak robi to Containerfile), albo sprawdzać też `.pyc`.

### S-02 (niska): RECORD jest „samopoświadczony”

- Co: kontrola porównuje pliki z `RECORD` z tego samego folderu. Przypięty jest tylko sha256 paczki wheel
  (`PLUGIN_SHA256`), sprawdzany raz przez pip. Kto podmieni plik i przepisze `RECORD`, przechodzi kontrolę.
- Odtworzenie: `test_plugins.py::test_plugin_with_replaced_files_and_rewritten_record_is_rejected`.
- Poprawka: przypiąć w `app/pot.py` skrót samego `RECORD` (jeden sha256) albo skróty plików wtyczki z wydania 2.0.2.

### S-03 (niska): strażnik wtyczek zawodzi „na otwarto”

- Co: `_disable_plugin_dirs` po cichu wraca, gdy brakuje `yt_dlp.globals` albo `plugin_dirs`
  (`app/worker/entry.py:138-141`). Aplikacja instaluje najnowszy yt-dlp na prośbę użytkownika; gdyby autorzy zmienili
  nazwę ustawienia, wtyczki z `~/.config/yt-dlp/plugins`, `PYTHONPATH` itd. zaczęłyby się ładować bez żadnego ostrzeżenia.
- Odtworzenie: `test_plugins.py::test_plugin_guard_fails_closed_when_ytdlp_changes_its_plugin_api`.
- Poprawka: przy braku ustawienia przerwać zadanie z błędem albo ustawić `YTDLP_NO_PLUGINS=1`
  (yt-dlp czyta tę zmienną w `plugins.py:load_plugins`, sprawdzone w 2026.12.12). Najlepiej ustawiać ją zawsze, gdy furtka jest wyłączona.

### S-04 (niska): okładki z metadanych bez filtra hosta i bez kontroli IP

- Co: ścieżka „Wklej adres obrazka” ma pełną ochronę SSRF (potwierdzone, patrz niżej). Inne okładki idą przez
  `covers.register_remote` → `fetch.get_bytes` (ścieżka „zaufana”), która:
  1. nie sprawdza IP i przy `follow_redirects=True` (`app/fetch.py:208`) idzie za przekierowaniami na dowolny adres (test z `MockTransport`:
     odpowiedź 302 z `coverartarchive.org` na `http://127.0.0.1:9/…` kończy się żądaniem do 127.0.0.1);
  2. dla Deezera w podglądzie bierze `cover_xl` bez filtra (`app/metadata/deezer.py:270`), choć `cover_sources.parse_deezer`
     filtruje hosty (`_https_on`); tak samo miniatury YouTube Music (`app/metadata/ytmusic.py:201-206`: filtr hosta dotyczy tylko zmiany rozmiaru).
- Wpływ: potrzebny jest wpływ na odpowiedź Deezera/YouTube (HTTPS) albo otwarte przekierowanie na dozwolonym hoście.
  Efekt to ślepe GET do sieci lokalnej; odpowiedź zostaje tylko, jeśli jest obrazem (i trafia do pamięci podręcznej okładek).
- Odtworzenie (5 testów xfail): `test_ssrf.py::test_trusted_fetch_does_not_follow_redirect_to_private_address`,
  `test_deezer_release_cover_url_is_limited_to_deezer_hosts`, `test_ytmusic_cover_url_is_limited_to_google_hosts`.
- Poprawka: jeden wspólny filtr hosta okładek (https + lista domen) w `covers.register_remote` dla każdego źródła,
  oraz w `_get_trusted` ręczne przekierowania z ponownym sprawdzeniem hosta (jak w `_fetch_untrusted`).

### S-05 (niska): prawa do folderu danych i bazy

- Co: `<dane>/dlad` ma `0755`, `dlad.sqlite3` (i pliki WAL) `0644`. Cookies mają `0600` (zgodnie ze specyfikacją),
  ale historia linków, ścieżki biblioteki i ustawienia są czytelne dla innych użytkowników systemu.
- Odtworzenie (potwierdzone): `test_secrets.py::test_data_folder_and_database_are_private`.
- Poprawka: `mkdir(mode=0o700)` + `chmod` folderu danych przy starcie; baza dziedziczy ochronę z folderu, albo `os.umask(0o077)` w `lifespan`.

### S-06 (niska): wersja z PyPI bez kontroli składni

- Co: `parse_release` przyjmuje każdy tekst z cyframi jako wersję. Trafia on do listy argumentów pip
  (`yt-dlp==<wersja>`) i do nazwy folderu `pylib/<wersja>`. Lista argumentów chroni przed powłoką, a `_pylib_entry`
  przed wyjściem z `pylib`, ale pip dostaje „wersję” z dodatkowymi opcjami jako jeden argument (pip odrzuci ją, ale to zła granica zaufania).
  Dziś blokuje je przypadkowo `_PRERELEASE` (wyszukuje litery a/b/c/…).
- Odtworzenie: `test_updates.py::test_parse_release_rejects_versions_that_are_not_plain_versions` (4 przypadki).
- Poprawka: `re.fullmatch(r"\d{4}\.\d{1,2}\.\d{1,2}(\.\d+)?", version)`.

### S-07 (niska, błąd funkcjonalny): nazwy zaczynające się od `~`

- Co: `safe_join` odrzuca każdą ścieżkę względną zaczynającą się od `~` (`app/paths.py:109`). Wykonawca „~A” albo tytuł „~Tilde”
  daje ścieżkę `~A/…`, którą `naming` poprawnie tworzy, a `safe_join` odrzuca: pobranie kończy się błędem „Ścieżka względna nie może być bezwzględna”.
- Odtworzenie: `test_paths.py::test_safe_join_accepts_a_legitimate_name_that_starts_with_tilde`.
- Poprawka: usunąć `~` z tej kontroli (`Path` nie rozwija `~`; `ensure_allowed` i tak sprawdza wynik po `resolve()`).

### S-08 (niska): HTTP 500 przy dowiązaniu `cover.jpg`

- Co: `set_cover` → `tagging.write_cover_file` → `atomic_move` rzuca `PathError` dla `cover.jpg` będącego dowiązaniem poza dozwolone foldery.
  Nie jest obsłużony (w odróżnieniu od `move_album`), więc API zwraca 500. Zapis poza biblioteką **jest** zablokowany (test `…does_not_write_through_a_symlinked_cover_jpg` przechodzi).
- Odtworzenie: `test_paths.py::test_set_cover_with_symlinked_cover_jpg_answers_with_a_clean_error`.
- Poprawka: złapać `paths.PathError` w `set_cover` i zwrócić `LibraryError("folder_denied", …)`.

### S-09 (niska): luki w redakcji logów

- Co: `jobs._COOKIE_RE` łapie `Cookie: x` i `cookie=x`, ale nie `{'Cookie': 'x'}` (cudzysłów między nazwą a dwukropkiem);
  `download.redact` (komunikaty z procesu roboczego trafiające do błędów w UI) skraca tylko adresy URL i w ogóle nie rusza Cookie ani Authorization.
  Dziś yt-dlp nie wypisuje takich nagłówków w trybie `quiet`, więc to zapas na przyszłość.
- Odtworzenie: `test_secrets.py::test_cookie_headers_in_other_spellings_are_redacted` (4 przypadki).
- Poprawka: jedna wspólna funkcja `redact` (np. w `app/redact.py` bez importu yt_dlp) z wyrażeniem
  `(?i)\b(cookie|set-cookie|authorization)\b["']?\s*[:=]\s*…`.

### S-10 (niska): `$` w wyrażeniach regularnych

- Co: `^…$` z `re.match` przyjmuje też wartość zakończoną `\n`. Potwierdzone dla `_PLAYER_CLIENT_RE`
  (`app/settings.py:455`: `"web\n"` przechodzi do opcji yt-dlp) i `_MBID_RE` (`app/cover_sources.py:50`). Podobny wzorzec jest w
  `app/security.py:30` (token CSRF) i `app/covers.py:31`. Skutku nie wykazałem (yt-dlp dostaje słownik, nie wiersz poleceń).
- Odtworzenie: `test_ytdlp_options.py::test_player_client_with_trailing_newline_is_rejected`, `test_release_id_with_trailing_newline_is_rejected`.
- Poprawka: `re.fullmatch` albo `\Z`.

### S-11 (niska): proces roboczy ma tylko czarną listę

- Co: `settings.validate_ydl_extra` to biała lista, ale `download.build_ydl_opts` odrzuca tylko klucze z `FORBIDDEN_OPTS`
  (`app/worker/download.py:56,295`). `ffmpeg_location` (program, który yt-dlp uruchomi), `proxy`, `http_headers`, `cachedir`
  przechodzą, jeśli trafią do ładunku (np. przez ręczną edycję bazy). Obie listy też się różnią (ustawienia zabraniają więcej).
- Odtworzenie: `test_ytdlp_options.py::test_worker_applies_the_same_whitelist_as_the_settings`.
- Poprawka: w procesie roboczym przepuszczać tylko klucze z białej listy (jedna stała dla obu miejsc, w module bez importu yt_dlp).

### S-12 (niska): słabe przypięcia serwera tokenów

- Co: `SERVER_COMMIT = "26475e9"` (7 znaków) sprawdzane jako prefiks w skrypcie `dlad:1238`. 28 bitów da się dobrać
  generowaniem commitów; kto kontroluje repozytorium (kompromitacja konta autora), może podstawić inny commit pod ten sam tag i prefiks.
  `SERVER_IMAGE` ma tag `2.0.2-deno` (zmienny), nie `@sha256:…`. Wtyczka (pip `--require-hashes`) jest przypięta dobrze.
  W `Containerfile` obrazy bazowe (`python:3.12-slim`, `denoland/deno:bin-2.9.9`) też są przypięte tagiem.
- Odtworzenie: `test_plugins.py::test_server_commit_pin_is_a_full_sha`, `test_server_image_pin_is_a_digest`.
- Poprawka: pełny 40-znakowy SHA i porównanie całego ciągu; obraz z `@sha256:`. `tests/test_pot.py` pilnuje zgodności przypięć z compose, więc zmiana jest mała.

### S-14 (niska): kontener `pot` bez `read_only`

- Co: odnotowane w `progress/T24.md`; `cap_drop: ALL`, `no-new-privileges` i brak opublikowanych portów są (potwierdzone).
- Odtworzenie: `test_static_rules.py::test_token_server_container_is_read_only`.
- Poprawka: `read_only: true` plus `tmpfs` na `/tmp` i na katalog pamięci podręcznej Deno (sprawdzić na prawdziwym obrazie).

### S-15 (niska): szerokość pola w szablonie blokuje nazewnictwo

- Co: `validate_template` sprawdza tylko długość (500) i bajt zerowy. Szablon `%(album)10000s/%(title)s` liczy się 5,6 s,
  `%(album)50000s/…` ponad 60 s (limit wywołania pomocnika, potem proces jest zabijany). Zmierzone: 1 000 → 0,1 s; 10 000 → 5,6 s; 50 000 → ponad 60 s;
  `%(title)999999s` ponad 20 s. Zapisany szablon (Ustawienia, zestaw, nadpisanie zadania) psuje potem każdy podgląd, dopóki go nie zmienisz.
  Wywołać to może tylko żądanie z poprawnym CSRF, czyli użytkownik albo jego przeglądarka.
- Odtworzenie: `test_ytdlp_options.py::test_template_with_huge_field_width_is_rejected_when_saved` (3 przypadki).
- Poprawka: w `validate_template` odrzucać szerokość/precyzję większą niż 255 (`%\(\w+\)[-+ #0]*\d{4,}`), albo ograniczyć w `naming`.

### S-16 (niska): id większe niż 2^63

- Co: `GET /api/library/99999999999999999999999999999999999999999` → `OverflowError: Python int too large to convert to SQLite INTEGER` → HTTP 500 (odpowiedź jest ogólna, bez śladu stosu; w logu jest ślad).
- Odtworzenie: `test_injection.py::test_oversized_integer_ids_are_a_clean_404`.
- Poprawka: w `app/db.py` przechwycić `OverflowError` albo ograniczyć parametry ścieżki (`Path(le=2**62)`).

### S-17 (niska): nazwa pliku z samych kropek

- Co: ręcznie edytowana nazwa `..`, `.opus` lub ` . ` staje się po czyszczeniu pustym składnikiem i plik ląduje jako `Artist/Album.opus`
  obok folderu albumu (przy płaskim szablonie w korzeniu biblioteki). Ścieżka zostaje w bibliotece, więc to nie jest ucieczka z folderu, tylko bałagan i możliwe kolizje.
- Odtworzenie: `test_paths.py::test_edited_file_name_made_only_of_dots_still_gets_a_file_name` (3 przypadki).
- Poprawka: w `naming._plan_for` traktować pustą po czyszczeniu nazwę jak brak nadpisania.

## Co sprawdziłem i działa (z testami regresji)

Wszystkie punkty `PROMPT.md` → „Bezpieczeństwo”, każdy z próbami obejścia:

- **Host** (`tests/security/test_access.py`): 17 wariantów odrzuconych (sufiksy, `@`, `#`, tabulator, port `08765`, `127.1`, `0x7f.1`,
  `2130706433`, `localhost.`, `[::1]`, nip.io). Porównanie dokładne z listą, bez dopasowania częściowego.
- **Origin i CSRF**: 12 wariantów `Origin` × 6 metod (w tym `OPTIONS`, `TRACE`), tokeny złej długości i z niedozwolonymi znakami,
  zdublowane ciasteczko, ciasteczko podrzucone przez inną usługę na `localhost` (ciasteczka ignorują port, ale `Origin` z innym portem jest odrzucany).
  WebSocket jest zamykany. Brak CORS (preflight dostaje 403 bez nagłówków `Access-Control-*`). `/docs` i `/openapi.json` wyłączone.
- **GET niczego nie zmienia**: test przechodzi po wszystkich trasach GET (poza SSE) ze zrzutem tabel bazy i drzewa plików; statyczny przegląd tras.
- **Nagłówki**: CSP z każdym wymaganym członem, bez `unsafe-inline`/`unsafe-eval`; `nosniff`, `no-referrer`, `X-Frame-Options` także na 404, 400, 403, plikach statycznych i FileResponse.
- **Port**: `--host 127.0.0.1` w jednostce systemd, publikacja `127.0.0.1:` w compose, serwer `pot` bez opublikowanych portów.
- **Ścieżki** (`test_paths.py`, 115 przypadków): `..`, ścieżki bezwzględne, `\`, `C:`, bajt zerowy, dowiązania do folderu poza i do innego dozwolonego folderu,
  dowiązania wiszące, dowiązanie do pliku (usuwane jest dowiązanie, nie cel), `safe_rmtree` tylko dla folderów tymczasowych.
  Zmiana folderu w Bibliotece: 16 wrogich nazw folderu, 9 wrogich `target_root`, przejście przez dowiązany folder, pliki-dowiązania w folderze albumu (pomijane),
  skan ignoruje dowiązania prowadzące poza bibliotekę. Odsłuchiwanie: ścieżka z bazy poza folderami, dowiązanie, plik nie-audio, folder danych: wszystko 403/404; `Range` z 5000 zakresów bez wzmocnienia.
  Edycja nazw: tytuły, wykonawcy, albumy, szablony, `folder_override` i `name_override` z `../`, `\`, `C:`, jedynie-kropkami, `%(…)s`, RTL: zawsze w bibliotece (poza S-07 i S-17).
- **SSRF** (`test_ssrf.py`): 23 adresy (loopback, link-local, metadane chmur, CGNAT, IPv4 jako IPv6 w pięciu zapisach, 6to4, NAT64, `fd00:ec2::254`, zapisy `127.1`, `0x7f.1`, `2130706433`, `0177.0.0.1`),
  schematy `file`, `ftp`, `gopher`, `data`, `javascript`, adres z loginem, przekierowania na adresy prywatne i na inne schematy (każdy skok sprawdzany),
  odpowiedź DNS z jednym adresem prywatnym, brak proxy ze zmiennych środowiska, połączenie z już sprawdzonym IP (nagłówek `Host` i SNI zostają). Różnice między `urlsplit` a `httpx` przy `\@` i `#@` nie dają obejścia filtra hosta okładek.
  Wgrywanie: bomba pikseli, SVG, HTML, PDF, plik poliglot (PNG + `<script>`): odrzucone albo zapisane na nowo jako czysty JPEG.
- **Opcje yt-dlp** (`test_ytdlp_options.py`): 26 zabronionych i niedozwolonych kluczy w zestawie, `extractor_args` tylko `youtube.player_client` (w tym próby `youtubepot-bgutilhttp`, `po_token`),
  typy (bool, NaN, inf, ujemne, tekst), nadpisania zadania, odrzucenie linków obcych domen i w stylu opcji (`--exec`, `-o`, `@evil`, cyrylica, `\@`), linki są składane od nowa z zatwierdzonych części.
  Proces roboczy zawsze ustawia własne `paths`, `outtmpl` i `postprocessors`.
- **XSS** (`test_static_rules.py`): w całym `app/static/js` brak `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `eval`, `new Function`, `setAttribute('style'|'on…')`, `srcdoc`, `window.open`,
  `postMessage`, dynamicznego `import()`, adresów absolutnych w `fetch`/`EventSource`. Każdy `href` to skrót `#/…` albo stała strona dokumentacji z `noopener noreferrer`. `index.html` bez kodu inline; CSS bez zewnętrznych adresów.
  Wszystkie dane z zewnątrz idą przez `el({text})` i `textContent`.
- **Polecenia** (`test_static_rules.py`, AST po 40+ plikach): brak `shell=True`, `os.system`, `os.popen`, `eval`, `exec`; każde `subprocess.*` ma `timeout`, komenda jest listą; sprawdziłem też argumenty
  `gdbus` (adres zakodowany procentowo, test z `'], ['file:///etc`), `xdg-open`, `ffmpeg` (ścieżki bezwzględne). `shellcheck` na `dlad`, `zbuduj`, `narzedzia/sprawdz` bez ostrzeżeń.
- **Sieć**: poza `app/fetch.py` żaden moduł nie importuje `httpx`, `requests`, `urllib.request`, `socket`… (poza wyjątkami z `CLAUDE.md`). `yt_dlp` importują tylko `app/worker/` i `app/naming.py`.
- **Cookies i sekrety** (`test_secrets.py`): plik `0600` także przy `umask 0`, zastąpienie zachowuje `0600`, dowiązanie `cookies.txt` jest podmieniane, a nie śledzone; błędne pliki nie są cytowane w błędach;
  wartość ciasteczka nie pojawia się w żadnej odpowiedzi GET API ani w logach; `GET /api/system/status` zwraca tylko `{"present": true}`; plik `info.json` z yt-dlp (może mieć pole `cookies`) jest `0600`.
  Adresy strumieni tracą parametry i podpisy w 8 zapisach (nawiasy, apostrofy, nowe linie, login w adresie).
- **Wtyczki yt-dlp** (`test_plugins.py`): `.pth`, `sitecustomize`, nieujęte w RECORD pliki w całym pakiecie, drugi folder wtyczki, dowiązanie jako korzeń, tylko dwa dozwolone adresy serwera
  (m.in. odrzucone `http://127.0.0.1:4416@evil`, `https://pot:4416`, dwa adresy w dwóch wierszach), dowiązana flaga ignorowana. Przegląd `YoutubeDL.__init__` w `entry.py`: podmiana jest idempotentna,
  nie zmienia słownika wywołującego, zachowuje `auto_init` i własny `base_url`; mimo to patrz S-03 (w szczególności: to uruchomienie nie zależy od wersji pylib, bo podmiana robi się po każdym imporcie). Istniejące testy `tests/test_pot.py` potwierdzają ładowanie tylko przypiętej wtyczki w osobnym interpreterze.
- **Aktualizacje** (`test_updates.py`): polecenie pip to lista z `--only-binary=:all:`, bez `--index-url`/`--extra-index-url`; `_pylib_entry` odrzuca `..`, `/`, ukośniki; czyszczenie `pylib` usuwa dowiązanie bez ruszania celu;
  wydania wstępne i wycofane są pomijane; haki testowe procesu roboczego wyłączone bez `DLAD_TEST_TASKS=1`.
- **SQL**: wszystkie zapytania parametryzowane; fragmenty budowane `f"…"` składają się wyłącznie z `?` albo własnych nazw kolumn. 20 ładunków w parametrach zapytania i ścieżki: brak błędów 5xx i zmian schematu (poza S-16).
- **Kontener**: `cap_drop: ALL`, `no-new-privileges`, `read_only` dla `dlad`, brak `privileged`, `network_mode` i gniazda Dockera, użytkownik inny niż root.

## Uwagi bez testu (ryzyka zaakceptowane albo wymagające decyzji)

1. **Brak logowania względem innych użytkowników systemu.** Każdy lokalny użytkownik może wysłać żądanie na `127.0.0.1:8765` z własnym `Host`, `Origin` i parą CSRF. To wynika ze specyfikacji
   (aplikacja jednoosobowa); na komputerze współdzielonym warto rozważyć gniazdo Unix albo token w pliku `0600`.
2. **Kod z folderu danych.** Proces roboczy ładuje `yt_dlp` z `<dane>/pylib/<nowsza wersja>` bez sprawdzenia sum, więc zapis w folderze danych daje wykonanie kodu (tak samo jak S-01/S-02). Granicą zaufania jest konto użytkownika.
3. **`pickle` w rurze serwer–proces roboczy** (`multiprocessing.Connection`): skompromitowany proces roboczy (np. błąd w yt-dlp lub ffmpeg przy złośliwym pliku) może wysłać do serwera dowolny obiekt. Rozdzielenie nie zmienia granicy użytkownika, ale „serwer nigdy nie importuje yt_dlp” da się tak obejść.
4. **ffmpeg bez `-protocol_whitelist`** na plikach pochodzących z sieci (`app/replaygain.py`, `app/worker/download.py`): playlisty HLS/concat w pliku mogłyby odwoływać się do innych zasobów. Praktyczne ryzyko małe (pliki pochodzą z serwerów YouTube); tanie zabezpieczenie: `-protocol_whitelist file` przy wejściach lokalnych.
5. **Zależności bez przypięcia i bez sum**: `pyproject.toml` i `Containerfile` instalują najnowsze wersje (`pip install -r` bez `--require-hashes`); wtyczka PO jest przypięta poprawnie, reszta nie. Aktualizacja yt-dlp z PyPI idzie przez TLS bez weryfikacji sum (nie da się przypiąć „najnowszej”).
6. **Serwer tokenów (Deno)**: `deno run --allow-env --allow-net` bez ograniczenia hostów. Można zawęzić `--allow-net` do domen Google/YouTube i `--allow-env` do używanych zmiennych.
7. **Foldery `library`/`folders` bez ograniczeń**: `dlad folder add /` albo `$HOME` jest dozwolone; aplikacja będzie wtedy skanować i przenosić pliki w całym drzewie (folder danych w `~/.local/share` jest ukryty, więc skan go omija). Ostrzeżenie w `dlad folder add` dla `/`, `$HOME`, folderów zawierających folder danych byłoby tanie.
8. **`GET /api/system/status`** zwraca bezwzględne ścieżki (biblioteka, dane); niegroźne przy ochronie Host/CORS.
9. **Uwaga o niepewnym**: czy `cookies` w `info.json` zawiera wartości z pliku cookies użytkownika, zależy od domeny adresu strumienia (kod yt-dlp `_calc_headers` zapisuje pasujące ciasteczka). Plik ma `0600`, więc nie ma wpływu na ocenę.

## Czego nie sprawdziłem

- Prawdziwych usług (YouTube, Deezer, MusicBrainz, PyPI), prawdziwego `pip install --require-hashes` dla wtyczki 2.0.2, `deno install`, `dlad-pot.service`, `podman compose --profile pot`:
  testy działają na atrapach, zgodnie z zasadą „bez sieci”. S-13 oparłem na lekturze `compose.yaml` i znanym zachowaniu domyślnej sieci projektu (nie uruchamiałem kontenerów).
- Zachowania przeglądarki (CORS, SameSite, CSP w praktyce): sprawdzałem nagłówki i logikę serwera, nie uruchamiałem strony w przeglądarce.
- Starszych wersji Pythona niż 3.14 (środowisko testowe); `ipaddress.is_global` różni się między wydaniami 3.12.x, więc test adresów warto powtórzyć w obrazie `python:3.12-slim`.
- Pełnej analizy skryptu `dlad` (1443 wierszy) poza obszarem `pot` i `folder`; `shellcheck` jest czysty.

## Jak uruchomić

```
.venv/bin/pytest -q tests/security            # cały przegląd
.venv/bin/pytest -q tests/security --runxfail # pokaż, co dokładnie dziś nie przechodzi
```

Po naprawie luki test `xfail(strict=True)` zacznie przechodzić i pytest zgłosi `XPASS(strict)`: wtedy usuń znacznik `xfail` z tego testu.

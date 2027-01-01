# CLAUDE.md: zasady pracy w projekcie dlad

Ten plik czyta każdy agent przed rozpoczęciem pracy. Specyfikacja jest w `PROMPT.md`, plan i kontrakty w `ZADANIA.md`, stan prac w `PROGRESS.md`.

@HANDOVER.md

## Ten projekt

dlad to lokalna aplikacja (serwer FastAPI + ekran w przeglądarce, port 8765) do pobierania muzyki z YouTube Music do biblioteki z tagami i okładkami; procesy robocze używają yt-dlp.

- Uruchom: panel podglądu z `.claude/launch.json` (uvicorn).
- Testuj jeden plik: `.venv/bin/pytest -q tests/test_<obszar>.py`.
- Formatuj: `.venv/bin/ruff format .`.
- Sprawdź wszystko (to samo robi bramka przed commitem): `narzedzia/sprawdz`.
- Katalogi: `app/` serwer i logika (`api/` routery, `worker/` procesy z yt-dlp, `metadata/` źródła metadanych, `migrations/` SQL, `static/` ekran: `js/`, `css/`), `tests/` testy z `fixtures/` i `record/`, `docs/decyzje.md` dziennik decyzji, `progress/` sekcje zadań.
- Zasady i pułapki tej aplikacji: sekcje niżej.

## Język i styl

- Kod, nazwy, komentarze w kodzie: po angielsku. Teksty widoczne dla użytkownika (UI, komunikaty, logi widoczne w UI, skrypt `dlad`) piszesz po polsku w `tr("…")` (Python: `app/i18n.py`, JS: `js/i18n.js`) i od razu dodajesz angielską wersję w `locales/en/<obszar>.json`; w `dlad` polski i angielski tekst stoją obok siebie w wywołaniu. Pilnuje tego `tests/test_i18n.py`. README po angielsku.
- Python 3.12 lub nowszy (kod musi działać na 3.12, więc bez składni i modułów z 3.13+), typowanie wszędzie (`from __future__ import annotations`), `dataclasses` lub Pydantic tam, gdzie wymaga tego FastAPI.
- Formatowanie i lint: `ruff format` i `ruff check` bez ostrzeżeń. Bash: `shellcheck` bez ostrzeżeń.
- Testy: `pytest`, bez sieci. Każde zadanie kończy się zielonym `pytest -q` dla całego repozytorium, nie tylko dla własnych testów.
- Zależności tylko z listy w `pyproject.toml`. Nowa zależność wymaga uzasadnienia w raporcie zadania i zgody koordynatora.

## Twarde zasady (naruszenie = zadanie niegotowe)

1. **`yt_dlp` importuje wyłącznie `app/worker/` i `app/naming.py`**, a te moduły działają tylko w procesach roboczych lub pomocniczym. Proces serwera nigdy. Pilnuje tego test `tests/test_isolation.py`.
2. **Bez `shell=True` i bez `os.system`.** Programy zewnętrzne (ffmpeg, ffprobe, gdbus, pip) tylko przez `subprocess` z listą argumentów i limitem czasu.
3. **Każda operacja na plikach użytkownika przez `app/paths.py`** (`safe_join`, `ensure_allowed`, `atomic_move`, `safe_unlink`). Nie używaj `open()`, `shutil.move`, `os.remove` na ścieżkach spoza folderu danych bez tej kontroli.
4. **Każde zapytanie sieciowe przez `app/fetch.py`** (limity, pamięć podręczna, User-Agent, ochrona SSRF). Wyjątki: yt-dlp w procesach roboczych (także zapytania do SponsorBlock), ytmusicapi, która ma własnego klienta HTTP, i `pip` uruchamiany przez `app/updates.py`.
5. **Dane z zewnątrz w UI tylko przez `textContent`** (albo `setAttribute` dla bezpiecznych atrybutów). Żadnego `innerHTML` z danymi. CSP blokuje style inline, więc dynamiczne style tylko przez `element.style.<właściwość>` albo klasy, nigdy `setAttribute('style', …)`.
6. **GET niczego nie zmienia** w stanie aplikacji (zapis do pamięci podręcznej się nie liczy). Każdy endpoint zmieniający stan to POST, PUT, PATCH lub DELETE i przechodzi przez middleware CSRF.
7. **Cookies i sekrety nigdy w logach ani w odpowiedziach API.** Adresy strumieni z YouTube w logach skracaj do domeny i ID.
8. **Nie zmieniaj kontraktów** (`app/models.py`, sekcja „Kontrakty” w `ZADANIA.md`, schemat `001_core.sql`) bez zgody koordynatora. Jeśli kontrakt nie wystarcza, opisz potrzebę w raporcie.
9. **Tylko muzyka, okładka i podstawowe tagi** (decyzja użytkownika). Pliki audio dostają wyłącznie tagi z listy w `PROMPT.md` → „Tagi i okładka” (plus okładka i ReplayGain); `tagging.py` usuwa resztę. Aplikacja nie zapisuje tekstów piosenek, `.lrc`, `.m3u8` ani innych plików obok muzyki; jedyny dodatkowy plik to `cover.jpg` w folderze albumu.

## Własność plików

- Każde zadanie w `ZADANIA.md` ma listę plików, które zmienia. Zmieniaj tylko je.
- Pliki wspólne mają właściciela; inni nie edytują ich, tylko dodają własne pliki:
  - routery: każde zadanie dodaje własny plik w `app/api/`; `main.py` rejestruje je automatycznie,
  - migracje: każde zadanie dodaje własny plik `app/migrations/0NN_<nazwa>.sql` z numerem przydzielonym w `ZADANIA.md`,
  - frontend: każdy ekran lub komponent to osobny moduł `app/static/js/<moduł>.js`; wspólne komponenty są w `app/static/js/ui.js` (właściciel: T15). Moduł dokłada elementy do cudzego ekranu tylko przez sloty z `ZADANIA.md` 4.8, a `app.js` ładuje moduły z listy, więc nikt nie edytuje `app.js` ani cudzego ekranu,
  - style: wspólne w `style.css` (właściciel: T15), style modułu we własnym pliku `app/static/css/<moduł>.css` ładowanym przez `ui.loadCss`.
- Zadanie zmienia plik innego zadania tylko wtedy, gdy `ZADANIA.md` wprost na to pozwala, i tylko w sekcji oznaczonej komentarzem `# == Txx: <opis> ==` (w JS `// == Txx ==`).
- Fixtures zadania w `tests/fixtures/<obszar>/`, skrypt do ich nagrania w `tests/record/<obszar>.py`.

## Git

- Każde zadanie na własnej gałęzi `task/Txx-<krótka-nazwa>` (najlepiej we własnym worktree).
- Małe commity z opisem po angielsku; ostatni commit zadania: `Txx: <podsumowanie>`.
- Nie scalaj do `main` sam; robi to koordynator po przeglądzie i zielonych testach.

## PROGRESS.md

Koordynator prowadzi `PROGRESS.md`. Agent nie edytuje go bezpośrednio, bo równoległe gałęzie dopisujące na końcu tego samego pliku zawsze kolidują przy scalaniu. Zamiast tego zapisuje swoją sekcję w `progress/Txx.md`, a koordynator przenosi ją do `PROGRESS.md` przy scalaniu. Treść sekcji:

```
## Txx <nazwa> — gotowe | częściowo | zablokowane
- Zrobione: …
- Odchylenia od specyfikacji i dlaczego: …
- Otwarte sprawy / potrzeby od innych zadań: …
- Jak sprawdzić ręcznie: …
```

## Raport końcowy agenta

Ostatnia wiadomość agenta to ta sama treść co sekcja w `progress/Txx.md` plus wynik `pytest -q` i `ruff check` (jedna linia każdy). Bez opisu kroków pracy.

## Weryfikacja przed użyciem opcji yt-dlp i zewnętrznych API

Opcje yt-dlp, parametry API (MusicBrainz, Deezer, iTunes, Cover Art Archive, PyPI) i adresy obrazów sprawdzaj w aktualnej dokumentacji przed użyciem. Wynik (adres dokumentacji, data) zapisz w komentarzu przy kodzie, który z tego korzysta.

## Pułapki

- `PROMPT.md` i `ZADANIA.md` są tylko do odczytu; zmianę reguły albo kontraktu zapisuj w `docs/decyzje.md` (z dopiskiem, którą regułę zmienia).
- Pliki statyczne mają `Cache-Control: no-cache`, więc zwykłe przeładowanie podglądu wczytuje nowe moduły JS. `fetch(url, {cache: 'reload'})` i przeładowanie tylko wtedy, gdy przeglądarka ma pamięć sprzed tej zmiany.
- Podgląd linku startuje po wklejeniu albo Enterze, nie po samym wpisaniu.
- Testy na prawdziwej sieci: XDG w folderze tymczasowym z własnym `config.toml` (`library = …`), nigdy w bibliotece użytkownika; przepis w `TESTY_RECZNE.md`.
- Serwer na innym porcie niż 8765 potrzebuje `DLAD_PORT=<port>`, bo kontrola nagłówka Host odrzuca inny port (`bad_host`); dotyczy też portu zastępczego z podglądu.
- Dymek `ui.info` („i”) pływa nad stroną (popover obok przycisku): otwiera się po najechaniu myszą, klik, dotyk albo Enter go przypina, i nie przesuwa układu. Położenie liczy `ui.js`; `.info` i `.info-text` mają style w `style.css`, nie nadpisuj ich w module (`.info-text` używają też opisy kafelków w Ustawieniach).
- Ekran sprawdzaj w rozmiarze telefonu (`document.documentElement.scrollWidth` = szerokość okna); siatka z kolumną `1fr` rośnie do najszerszego elementu, używaj `minmax(0, 1fr)`.
- „Pobieraj bez klikania” pamięta przeglądarka (`localStorage`, klucz `dlad.downloadImmediately`), nie serwer: przed testem w podglądzie ustaw go wprost (`"0"`/`"1"`), bo klik w przełącznik może go wyłączyć, a nowy folder próbny go nie zeruje.
- Prototypy trzymaj w `_prototyp/` w katalogu głównym (podgląd: `python3 -m http.server`), nie w `app/static/`: test zakazu `innerHTML` i limitu rozmiaru przegląda też pliki spoza gita i zatrzymuje bramkę.
- Projekt nie ma narzędzia do testów JS: błąd ekranu odtwarzaj sekwencją kroków w podglądzie (`javascript_tool`: wklejenie linku przez `keydown` Enter, kliknięcia, odczyt `.options-foot`) przed poprawką i po niej, a w commicie opisz tę sekwencję.
- Karty kilku podglądów na ekranie Pobierz zostają na stronie ukryte: w skrypcie bierz tylko widoczny przycisk (`offsetParent`), bo `querySelector('.dl-go')` trafia w pierwszą kartę i pobiera cudzy album.
- Przeładowanie strony czyści wklejone podglądy na ekranie Pobierz: uprzedź użytkownika, gdy przeładowujesz w trakcie jego testów.
- Karta podglądu w tle (albo ukryty panel podglądu) nie doładowuje siatki w Bibliotece ani list z `ui.lazyList`, bo nie dochodzą zdarzenia przewijania: przed testem wysuń kartę na wierzch (`tabs_select`) albo pobierz dane przez `api.js`. Ukryty panel rysuje klatkę dopiero przy zrzucie: zrób zrzut, potem czytaj listę. Subagenci z podglądem potrafią przestawić wspólną kartę na swój port: po ich pracy sprawdź `tabs_context`.
- Style modułów nie są zamknięte w ekranie: `download.css` ma ogólne `.field`, które łapie każdy element z tą klasą, także w Ustawieniach. Nowy moduł nadaje klasom własny przedrostek (np. `tt-` w `template-tiles.js`).
- `navigate` na ten sam adres różniący się tylko częścią po `#` nie przeładowuje strony, więc zostają stare JS i CSS: przeładuj przez `javascript_tool` (`location.reload()`).
- Ekrany Kolejki, Ustawień i podglądu albumu z przykładowymi danymi (bez sieci): `tests/ui_mock_t16.py` jako wpis w `.claude/launch.json` (port z `DLAD_PORT`); Biblioteka jest tam pusta z błędem, do niej próbna biblioteka z plikami z ffmpeg. Przy zmianach nawigacji sprawdź też adres z parametrem (`#/download?preview=<id>`, „Dobierz brakujące”).
- Podgląd z kodu w worktree: wpis w `.claude/launch.json` z `uvicorn --app-dir <ścieżka worktree>` i własnym portem (`DLAD_PORT`), inaczej serwer wczyta kod z głównej kopii.
- Serwer podglądu działa bez `--reload`: zmiana w Pythonie wymaga `preview_stop` i `preview_start`, sam JS i CSS wystarczy przeładować.
- `preview_start` odmawia portu, który ma wpis z innej rozmowy, nawet gdy proces już nie żyje: daj wpisowi nową nazwę i port.
- Równoległe gałęzie dopisujące na końcu `docs/decyzje.md` kolidują przy scalaniu: zostaw oba wpisy.
- Serwer z atrapą źródła (skrypt podmieniający np. `deezer.find_best` i wołający `uvicorn.run`): kod w `if __name__ == "__main__":`, bo pula procesów startuje przez spawn i bez tego proces pomocniczy pada (`build_paths failed: helper crashed`).
- Worktree podagenta startuje od `origin/main`, więc nie ma niewysłanych commitów: w zleceniu każ mu najpierw zrobić `git merge --ff-only <commit>`. `preview_start` czyta `.claude/launch.json` tylko z głównej kopii, także w sesji w worktree.
- Bramka uruchamia `.venv/bin/…` ścieżką względną, a worktree nie ma `.venv`: na czas commitu dowiązanie `.venv` do głównej kopii, po commicie usuń.
- `tests/test_paths.py::test_free_space` porównuje wolne miejsce dwa razy z rzędu: gdy podagenci równolegle zapisują na dysk, bramka potrafi paść na nim przypadkiem; ponów commit, zanim zaczniesz szukać błędu.
- Zanik sieci w teście: serwer z `HTTPS_PROXY` na własne małe proxy, które wyłączasz w trakcie. Działa na yt-dlp i ytmusicapi; `app/fetch.py` pomija proxy (`trust_env=False`).
- Próba kontenera: `podman compose -p dlad -f packaging/compose.yaml` ze zmiennymi ustawionymi ręcznie (`PUID=0`, `DLAD_*` w folderze tymczasowym), nie `dlad install` (dotyka `~/.local/bin` i konfiguracji). Podman bez roota losuje przy każdym starcie sieć, do której przekazuje opublikowany port: zmianę sieci sprawdzaj kilkoma restartami (`--force-recreate`). Po próbie usuń własne obrazy (`podman rmi`), nie `podman image prune`.
- Próba skryptu `dlad` bez dotykania konta: skrypt pomocniczy z `HOME`, `XDG_DATA_HOME`, `XDG_CONFIG_HOME` w folderze tymczasowym, `CONTAINERS_STORAGE_CONF` na zwykły magazyn Podmana, `port = 8766` i `library` w `config.toml`. Autostartu tak nie sprawdzisz (`podman-restart.service` jest z prawdziwego konta).
- `dlad install native`, autostart, `pot on` i Docker sprawdzaj w jednorazowym kontenerze `archlinux` z systemd (`podman run --systemd=always … /sbin/init`); potrzebne obejścia są w `progress/T27.md`, przebieg 3.
- Próba na Ubuntu w kontenerze z systemd: obraz `ubuntu` ma `/usr/sbin/policy-rc.d`, który blokuje start usług przy instalacji pakietów (Docker „is not responding”): usuń go i zrestartuj kontener. Restart czyści `/tmp`, więc skrypty trzymaj w katalogu domowym.
- uvicorn po łagodnym zamknięciu ponawia przechwycony sygnał: kod wyjścia -15 (w kontenerze 143) to sukces; czy sprzątanie z `lifespan` przeszło, mówi linia „Application shutdown complete” w logu.
- `dlad up` / `./d up` otwiera kartę w przeglądarce użytkownika: w próbach podstaw na początek `PATH` katalog z atrapą `xdg-open` (skrypt `exit 0`).
- Próba „Odśwież metadane” bez pobierania: pliki z ffmpeg (`-metadata album=…`) w bibliotece próbnej, skan, potem ID wydania wpisane w `library_albums.mb_release_id` bazy próbnej. MusicBrainz potrafi odpowiadać „server is currently busy”: ponawiaj co ~20 s.
- Bramka odrzuca commit, gdy na dysku są inne niezacommitowane zmiany w kodzie: przy dwóch poprawkach commituj pierwszą, zanim zaczniesz drugą, i nie łącz dwóch `git commit` w jednej komendzie (drugi zabierze pliki pierwszego pod swoim opisem).
- Dłuższy opis commita podawaj kilkoma `-m`: blokada gita odrzuca `git commit -F` (także `-F -` z wejścia), a wtedy nie wykonuje się cała komenda, razem z tym, co stało przed commitem.
- Próba na telefonie przez USB: Chrome jest tam wyłączony, otwieraj w Brave (`am start … -p com.brave.browser`). Stan strony czyta skrypt z `.venv` (biblioteka `websockets`) przez `adb forward tcp:9333 localabstract:chrome_devtools_remote`; bierz tylko kartę z próbnym portem. Przed gestem sprawdź, że element jest widoczny (`offsetParent`): ukryty ma współrzędne 0,0 i gest trafia w cudze miejsce.
- Współrzędne na telefonie przesuwają się o ok. 147 px, gdy Brave chowa pasek adresu, a pierwsze „Pobierz” wywołuje pytanie o powiadomienia nad nagłówkiem: przed każdym `input tap` licz pozycję ze strony (`innerHeight` mówi, czy pasek jest) i zrób zrzut, inaczej klik trafi w cudzy przycisk albo w „Zezwól”.
- Firefox (Focus) na telefonie nie daje podglądu stanu strony jak Brave: teksty i współrzędne czytaj przez `adb shell uiautomator dump`, port podaj przez `adb reverse`. Gesty tylko `input swipe` i `input draganddrop` (przytrzymanie); osobne `input motionevent` gubią ruch i udają błąd aplikacji.
- `uiautomator dump` w Firefoksie nie pokazuje opisu kafelka SponsorBlock (`role="tooltip"`): sprawdzaj zrzutem. „Dotknięcie obok” rób w pustym miejscu nagłówka: przy lewej krawędzi Ustawień trafiło w przyciski języka.
- Cięcie opus w Ogg bez kodowania trafia tylko w początek strony (błąd do 1 s), także z `-ss` przed `-i`: długość z `ffprobe` tego nie pokaże, porównuj zdekodowany dźwięk z plikiem niepociętym.
- Ocena styków po cięciu dźwięku: miara ostrych trzasków (trzecia różnica próbek) nie widzi chwilowego podbicia głośności; mierz też szczyt w 60 ms wokół styku względem źródła. Czysty ton nie pokaże trzasku mp3, użyj pulsującego szumu.
- Nagranie od użytkownika (`.webm`, bez dźwięku): klatki co 2 s z czasem (`ffmpeg … fps=1/2,drawtext`) zebrane w arkusze `tile=5x2`, wtedy 2 minuty to 6 obrazów.
- Atrapa serwera (`StaticFiles` bez nagłówków) nie wysyła `Cache-Control: no-cache`, więc przeglądarka zostawia stary JS albo CSS, także dla prawdziwego serwera uruchomionego potem na tym samym porcie. Dodaj nagłówek w atrapie i daj prawdziwemu serwerowi inny port; objaw: nowy styl ze starym układem.
- Zrzuty wielu kart naraz (Chromium bez okna, sterowanie przez CDP): każda karta we własnym profilu (`Target.createBrowserContext`). Strumień `/api/events` trzyma połączenie, a przeglądarka ma ich 6 na serwer, więc we wspólnym profilu podglądy nie dochodzą i udają błąd aplikacji.
- Zapytanie zmieniające stan z `javascript_tool` wysyłaj przez moduł aplikacji (`(await import('/static/js/api.js')).post(…)`): ścieżka bez `/api` (`'/library/scan'`), bo moduł dodaje je sam; zwykły `fetch` nie ma tokenu CSRF i dostaje 403, także w atrapie, co wygląda jak niedziałający ekran.
- Endpoint zawsze zwraca JSON, także po samym zapisie: odpowiedź 204 ma nagłówek `application/json` bez treści, więc `api.js` zgłasza błąd, choć serwer zapisał. Testy serwera tego nie pokażą, trzeba kliknąć na ekranie.
- Lista `ui.lazyList` w ukrytym elemencie nie wczyta się sama (nie dochodzi zdarzenie widoczności): wywołaj jej `more()`.
- Obrazy z domeny publicznej do prób: API Met Museum (v1) zwraca 410, Art Institute of Chicago 403, a Wikimedia Commons szybko 429 (2026-12-27). Działa API The Cleveland Museum of Art (`openaccess-api.clevelandart.org/api/artworks/?q=…&cc0=1&has_image=1`, 2027-01-01): z niego są grafiki zamiast okładek na zrzutach w README (`docs/img/ZRODLA.md`). Album CC0 do pobrania: `MPREb_7EHRRsL6kQG` (The Open Goldberg Variations).
- YouTube Music czasem (ok. 1 na 100 pytań) daje odpowiedź ubogą (utwory jako `UGC` z kanału „… - Topic”) albo pustą (`Unable to find 'contents'`), a następna jest dobra: błąd „raz tak, raz nie” łap setkami pytań przez ok. 45 s (3–4 wątki, `ytmusicapi`), nie kilkoma (bywa, że przez 90 s nie ma żadnej: powtórz), i nagraj złą odpowiedź do `tests/fixtures/ytmusic/`.
- Powiadomienie systemowe i „Otwórz folder” sprawdzisz bez użytkownika: `chromium` z tymczasowym `--user-data-dir` i `--remote-debugging-port`, sterowanie przez CDP (`websockets` z `.venv`; `Browser.grantPermissions`, druga karta na wierzchu), wynik z `dbus-monitor` (`member=Notify`, `org.freedesktop.FileManager1`).
- exFAT i FAT32 nie rozróżniają wielkości liter, a ścieżki w bazie to tekst: przed zapisem i porównaniem ścieżki bierz `paths.spelled_on_disk`. Test takiego dysku: fixture `ignores_case` z `tests/conftest.py`.
- Pendrive w próbach obsłużysz bez `sudo`: `udisksctl mount`/`unmount -b /dev/sdX1`, formatowanie przez D-Bus (`org.freedesktop.UDisks2.Block.Format`). Najpierw sprawdź model dysku i co na nim leży.
- Dysk znikający w trakcie zapisu bez `sudo` i bez ręki: folder na innym systemie plików, któremu w połowie zmieniasz nazwę, a rodzicowi zabierasz prawo zapisu. Nie pokaże błędów odczytu: po prawdziwym wyjęciu folder chwilę „istnieje”, a `Input/output error` daje dopiero jego odczyt. `udisksctl loop-setup` odpada, bo pyta użytkownika o hasło administratora.
- Skrypt puszczany użytkownikowi w terminalu przez `timeout` potrzebuje `--foreground`, inaczej terminal go wstrzyma (stan `T`) i nic się nie dzieje.
- Pełny dysk w próbie: `fallocate` na FAT32 zapisuje gigabajty zer i zawiesza próbę. Rezerwuj miejsce trybem KEEP_SIZE i trzymaj plik otwarty, bo po zamknięciu miejsce wraca.
- NTFS na pendrivie bez `sudo` (system nie ma `mkfs.ntfs`): `mkntfs -F -Q` z pakietu `ntfsprogs` w jednorazowym kontenerze `archlinux` na rzadkim pliku wielkości partycji, przepisanie przez UDisks2 `Block.OpenForRestore`, potem `Block.Rescan`, bo system pamięta stary typ dysku.
- Odmontowany dysk zostaje podłączony w działającym kontenerze i kontener dalej na nim zapisuje. Próba Dockera bez roota na komputerze: `archlinux` z systemd i `--privileged`, pendrive udaje obraz NTFS montowany przez `ntfs-3g` z `allow_other`.

# Jak ze mną pracować

Uzupełnienie zasad ogólnych z `~/.claude/CLAUDE.md` (te działają tu w całości).

- Przed zmianą wyglądu lub działania, która dotyka kilku miejsc: krótki plan bez ścieżek plików i żargonu (co zobaczę na ekranie, kroki, jak sprawdzisz, czego nie ruszasz, „Podagenci: które kroki równolegle”), start po moim „ok”. Po „dalej” albo „działaj”, gdy wygląd i działanie kroku są już ustalone (wypytanie, decyzje, plan projektu): pokazujesz ten plan i od razu zaczynasz, jakby „ok” już padło; na „ok” czekasz tylko, gdy plan wnosi nową decyzję.
- Duże zadanie (większa funkcja, przeprojektowanie, makiety, praca kilku podagentów), także z krótkiej prośby albo ze skilla, który każe od razu tworzyć: najpierw `/wypytaj` – co mi przeszkadza, co ma zostać, co mi się podoba. Samo pytanie o zakres nie wystarczy, a własne pomiary nie zastępują moich odpowiedzi. Przy wyglądzie potem `/szkic`; pełne makiety i podagenci dopiero, gdy potwierdzę kierunek.
- Plan zmiany wyglądu albo ruchu ma wiersz „Gdzie”: telefon, komputer i każde inne miejsce z tym samym elementem (np. druga wersja strony, karta, okno), z tym, co się tam zmieni. Domyślnie wszędzie to samo; wyjątek nazywasz i podajesz powód.
- Przy trzeciej prośbie o zmianę tego samego elementu proponujesz kartą ustawienie całości naraz: wartości (tempo, gęstość, jasność, rozmiar) – strona próbna z suwakami w `_prototyp/`, z której bierzesz moje ustawienia; układ (co gdzie stoi) – `/szkic` całego elementu w 2–3 wariantach.
- Moje „ok” na plan to wyraźna prośba o podagentów z punktu „Podagenci”. Po „ok” kroki idą jeden po drugim bez stawania. Przerwa tylko na kartę decyzji, sprawdzenie na telefonie albo błąd.
- Pod koniec kroku usuwasz własne pliki robocze (szkice, makiety po wyborze, stare kopie i wersje) i wymieniasz je w raporcie.
- `HANDOVER.md` skillem `przekazanie` piszesz też po sesji zakończonej decyzjami, planem albo wynikami testów bez commita. Jest w `.gitignore`: nie dodajesz go do commita.
- Zaproponuj w porę także: testy głównych ścieżek w przeglądarce (3–5 scenariuszy, uruchamiane przed wydaniem i po większych zmianach, nie przy każdym commicie); `/na-telefonie` po zmianach dotyku, przeciągania, animacji albo wydajności.

# Praca z kodem

- Przed commitem uruchamiasz formatowanie projektu (komenda w „Ten projekt”).
- `zbuduj`, `narzedzia/` i `.githooks/` (np. `SPRAWDZANE` i `SPRAWDZENIE` bramki) to pliki projektu, nie ustawienia: zmieniasz je sam narzędziami Edit i Write po mojej zgodzie w oknie, a nie Bashem ani propozycją do centrali.
- Na ekranie żadne elementy nie mogą się stykać (także ramki, linie i podkreślenia): między nimi zawsze odstęp ze zmiennej.
- Tekst objaśniający na ekranie dodajesz tylko wtedy, gdy bez niego ktoś się pomyli: najwyżej jedno zdanie, reszta pod „i”. Ostrzeżenia (np. o koncie przy cookies) zostają widoczne.
- Przed prośbą o ręczny test (także na prawdziwym telefonie) sprawdzasz sam, co się da: podgląd w rozmiarze telefonu (`resize_window` `mobile` udaje też przeglądarkę telefonu i ekran dotykowy), Chromium przez CDP, podłączony telefon przez `adb`, kontener. Użytkownikowi zostawiasz tylko to, czego nie da się udać, i nazywasz to wprost; w prośbie piszesz jednym zdaniem, co próbowałeś sam i dlaczego to nie wystarczyło.
- Narzędzia z katalogu domowego (SDK, pamięć menedżera pakietów) nie da się otworzyć z ustawień projektu: Claude Code pomija tam `allowRead`/`allowWrite` pod `~/`. Proponuj narzędzia w folderze projektu (poza gitem, z kontrolą sum) albo instalację systemową; Java nie czyta `HTTPS_PROXY`, więc proxy sandboksa podajesz jej jako `-Dhttps.proxyHost/Port/User/Password` i `-Djdk.http.auth.tunneling.disabledSchemes=`.
- Własne skrypty projektu (grafiki, dane, import) trzymasz w osobnym folderze poza `narzedzia/`; w `narzedzia/` zostaje tylko to, co uruchamia bramka i kontener, bo każda zmiana tam pyta mnie o zgodę.

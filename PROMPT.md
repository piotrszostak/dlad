# Prompt dla Claude: pobieracz albumów z YouTube z interfejsem webowym

> **Jak zainicjować projekt**
>
> 1. Zainstaluj narzędzia potrzebne do budowy i testów: `sudo pacman -S --needed git python ffmpeg deno shellcheck` (Docker lub Podman dopiero przy trybie kontenerowym, kamień M4).
> 2. Utwórz pusty folder projektu i zapisz w nim `PROMPT.md`, `CLAUDE.md` i `ZADANIA.md`:
>    ```
>    mkdir -p ~/projekty/dlad && cd ~/projekty/dlad
>    # skopiuj tu trzy pliki
>    git init
>    ```
>    Repozytorium git jest potrzebne od początku, bo agenci pracują w osobnych worktree.
> 3. Uruchom w tym folderze Claude Code (`claude`) i napisz:
>    „Zrealizuj PROMPT.md według ZADANIA.md. Folder biblioteki: `<ścieżka>`”.
>    Jeśli pominiesz folder biblioteki, Claude zapyta o niego na początku. To jedyne pytanie przed startem.
> 4. Claude jako koordynator wykonuje T00 (szkielet i kontrakty, pierwszy commit), potem uruchamia agentów fala po fali i zatrzymuje się po każdym kamieniu milowym (M1–M5), żeby pokazać, co działa.
>
> Role plików:
>
> - `PROMPT.md` (ten plik) to specyfikacja: **co** ma powstać.
> - `CLAUDE.md` to stałe zasady pracy dla każdego agenta (Claude Code czyta go automatycznie).
> - `ZADANIA.md` to plan: fale zadań, kontrakty między modułami i opis każdego zadania dla osobnego agenta.

## Cel

Zbuduj lokalną aplikację webową **dlad** do pobierania muzyki, głównie całych albumów, z YouTube i YouTube Music do mojego prywatnego użytku. Silnikiem ma być yt-dlp z ffmpeg, a aplikacja ma być wygodną nakładką na nie.

Efekt, którego oczekuję: wklejam link, a po chwili mam gotowy album w bibliotece. Każdy plik ma ten sam format audio, podstawowe tagi, okładkę i nazwę według jednego szablonu. Aplikacja pobiera tylko muzykę i okładkę: bez tekstów piosenek, list odtwarzania i innych plików dodatkowych. Aplikacja zatrzymuje się i pyta tylko wtedy, gdy naprawdę jest o czym decydować.

Aplikacja działa lokalnie na Arch Linuksie, dla jednego użytkownika, bez kont i logowania. Da się ją zainstalować na dwa sposoby: bezpośrednio na komputerze (tryb natywny, budowany jako pierwszy) albo w kontenerze (Docker lub Podman). Używam jej tylko na komputerze, w przeglądarce. Wersja na telefon nie jest potrzebna.

Zanim napiszesz kod, zapytaj mnie tylko, gdzie ma być folder biblioteki muzyki (chyba że podałem go już w pierwszej wiadomości). Resztę decyzji podejmij na podstawie tego dokumentu. Decyzje już podjęte są w sekcji „Decyzje projektowe” na końcu; przepisz je do `README.md`. Jeśli mimo to znajdziesz sprzeczność, wybierz rozwiązanie prostsze dla użytkownika, dopisz decyzję do tej sekcji w `README.md` i pracuj dalej.

### Priorytety

- **M (musi):** wszystko, co potrzebne, żeby wkleić link do albumu i dostać poprawnie nazwany, otagowany album z okładką, w trybie natywnym, z interfejsem webowym, kolejką i metadanymi z kilku źródeł (YouTube Music, Deezer, MusicBrainz). Do M należy też podstawowa obsługa okładki: okładka z YouTube Music lub Deezera przechodzi przez serwer, ma miniaturę i jest osadzana.
- **P (powinno):** biblioteka i jej narzędzia, siatka okładek z kilku źródeł (z iTunes i Cover Art Archive), ReplayGain, SponsorBlock, rozdziały, kanały, aktualizacja yt-dlp z interfejsu, tryb kontenerowy.
- **L (później):** furtka na tokeny PO.

Przypisanie priorytetów do zadań jest w `ZADANIA.md`. Nie zaczynaj zadań P, zanim wszystkie M nie działają razem. Jedyny wyjątek to moduł ReplayGain (T06): jest mały, niezależny i od razu trafia do finalizacji albumu, więc w praktyce działa już w M1.

## Stack i struktura projektu

- **Język:** Python 3.12 w obrazie kontenera; natywnie Python z repozytoriów Archa (3.12 lub nowszy). Kod musi działać na 3.12 i nowszych, więc nie używaj składni ani modułów dostępnych dopiero od 3.13.
- **Pobieranie:** yt-dlp używany jako biblioteka (`yt_dlp.YoutubeDL`), nie jako polecenie w powłoce.
  - Każde wywołanie yt-dlp (ekstrakcja i pobieranie) działa w osobnym procesie roboczym (`multiprocessing`, metoda `spawn`). Postęp wraca do serwera przez kolejkę między procesami.
  - Proces roboczy zakłada własną grupę procesów. Anulowanie zabija całą grupę, łącznie z ffmpeg i Deno, także w trakcie ekstrakcji.
  - Szablony nazw (`evaluate_outtmpl`) i reguły czyszczenia nazw z yt-dlp liczy **stały proces pomocniczy** z tej samej puli. Obsługuje podgląd szablonu w ustawieniach i wyliczanie ścieżek.
  - **Proces serwera nigdy nie importuje `yt_dlp`.** Pilnuje tego test: import `app.main` nie może dodać `yt_dlp` do `sys.modules`.
  - Po aktualizacji yt-dlp pula i proces pomocniczy są odtwarzane, więc kolejne zadania używają nowej wersji bez restartu serwera.
- **Backend:** FastAPI + uvicorn. Postęp i dane przyrostowe wysyłane do przeglądarki przez Server-Sent Events.
- **Frontend:** jedna strona HTML, czysty JavaScript jako moduły ES (`<script type="module">`), prosty CSS. Bez npm i bez kroku budowania.
- **Kolejka zadań:** w procesie serwera (asyncio) z pulą procesów roboczych.
- **Dane:** historia, archiwum pobranych, ustawienia, stan zadań i pamięć podręczna w SQLite (tryb WAL), z prostymi numerowanymi migracjami. SQLite to jedyne źródło prawdy o tym, co pobrano, ale wpis w archiwum, którego plik zniknął z dysku, liczy się jako niepobrany (patrz „Zachowanie”).
- **Zewnętrzne źródła:** żadnych kluczy API ani kont. Korzystaj tylko z publicznych źródeł bez rejestracji. Jeśli coś naprawdę wymaga klucza, zapytaj mnie, zanim to dodasz.
- **Uruchamianie:** natywnie na Arch Linuksie albo w kontenerze (Docker lub Podman). Ten sam kod aplikacji w obu trybach.

Struktura:

```
dlad/
  app/
    main.py            # FastAPI: składa aplikację, rejestruje automatycznie routery z app/api/
    security.py        # Host, Origin, CSRF, nagłówki bezpieczeństwa
    events.py          # szyna zdarzeń i SSE (najwyżej 4 aktualizacje/s na temat)
    models.py          # wspólne struktury danych (kontrakt, patrz ZADANIA.md)
    config.py          # ścieżki XDG, konfiguracja skryptu dlad, tryb instalacji, port
    db.py              # SQLite, migracje
    migrations/        # 001_core.sql, 0NN_*.sql
    paths.py           # dozwolone foldery, bezpieczne ścieżki, przenoszenie, folder tymczasowy
    fetch.py           # bezpieczne pobieranie z sieci, limity zapytań, pamięć podręczna
    pool.py            # pula procesów, proces pomocniczy, anulowanie, odtwarzanie
    worker/            # JEDYNE miejsce importu yt_dlp; działa tylko w procesach roboczych
      entry.py         # start procesu, wybór wersji yt-dlp (pylib lub bazowa)
      extract.py       # ekstrakcja płaska i pełna
      download.py      # opcje yt-dlp, wybór formatu, SponsorBlock, rozdziały
    naming.py          # szablony, czyszczenie, limity; wywoływany tylko w procesie pomocniczym
    jobs.py            # kolejka, harmonogram, archiwum, wznawianie, finalizacja
    preview.py         # podgląd przyrostowy, sprawy „Do sprawdzenia”
    links.py           # rozpoznawanie domen i typów linków
    metadata/
      ytmusic.py       # ytmusicapi, wyszukiwanie oficjalnego audio
      channels.py      # albumy i single z kanału wykonawcy
      deezer.py        # data wydania, podział na płyty, okładka
      musicbrainz.py   # wyszukiwanie, pobranie wydania, ocena dopasowania
      itunes.py        # tylko okładki (P)
      merge.py         # łączenie źródeł, rozbieżności (tylko pola podstawowe)
    tagging.py         # podstawowe tagi i okładka (mutagen)
    replaygain.py      # pomiar ebur128 i zapis tagów
    covers.py          # okładki: pamięć podręczna, miniatury, przycinanie (podstawa, M)
    cover_sources.py   # wyszukiwanie okładek w kilku źródłach (P)
    library.py         # skan, przenoszenie, odświeżanie, kompletność
    updates.py         # sprawdzanie i instalacja nowych wersji yt-dlp
    settings.py        # ustawienia, zestawy
    cli.py             # proste polecenie do testów bez UI
    api/               # routery: preview, jobs, library, covers, cover_sources, channels, settings, system, updates
    static/            # index.html, js/*.js, style.css, css/<ekran>.css, icons.svg, font
  packaging/
    Containerfile
    compose.yaml
    dlad.service
  dlad                 # skrypt: install, up, down, logs, update, doctor, folder, autostart, pot, uninstall
  tests/
    fixtures/          # zapisane JSON z yt-dlp, odpowiedzi API
    record/            # skrypty do odświeżania fixtures (uruchamiane ręcznie, z siecią)
  PROGRESS.md
  TESTY_RECZNE.md
  README.md
```

## Instalacja i uruchamianie

### Wspólne dla obu trybów

- Dane aplikacji (SQLite, logi, cache, cookies, zaktualizowany yt-dlp) są zawsze w `${XDG_DATA_HOME:-~/.local/share}/dlad`. Konfiguracja skryptu (tryb instalacji, port, lista dozwolonych folderów, opcjonalny kontakt do MusicBrainz) jest w `${XDG_CONFIG_HOME:-~/.config}/dlad`. Dzięki temu da się zmienić tryb instalacji bez utraty historii.
- Serwer jest dostępny tylko pod `127.0.0.1` (domyślny port 8765, do zmiany):
  - natywnie uvicorn nasłuchuje na `127.0.0.1`,
  - w kontenerze uvicorn musi nasłuchiwać na `0.0.0.0` **wewnątrz kontenera**, a port jest publikowany wyłącznie jako `127.0.0.1:${DLAD_PORT}:8765`. Nasłuch na `127.0.0.1` wewnątrz kontenera sprawiłby, że opublikowany port nie działa.
  - Aplikacja zna zewnętrzny port (zmienna `DLAD_PORT`), bo to on jest w nagłówku `Host`.
- Skrypt `dlad` (bash) to jedyny punkt wejścia w obu trybach:
  - `install native|container`: instalacja w wybranym trybie, zapisuje tryb w konfiguracji. Pyta o folder biblioteki (domyślnie proponuje folder ustalony przed startem prac) i opcjonalnie o adres e-mail do User-Agenta MusicBrainz.
  - `up`: start i otwarcie przeglądarki przez `xdg-open`.
  - `down`, `logs` (natywnie przez `journalctl --user -u dlad`).
  - `update`: aktualizacja całości (natywnie środowisko Pythona, w kontenerze przebudowa obrazu z najnowszym yt-dlp).
  - `doctor`: wersje yt-dlp, yt-dlp-ejs, ffmpeg, Deno (minimum 2.3.0) i ytmusicapi oraz zapisywalność folderów, z zielonym lub czerwonym statusem.
  - `folder add <ścieżka>`, `folder remove <ścieżka>`, `folder list`: foldery, w których aplikacja może zapisywać. Po zmianie listy skrypt restartuje aplikację (natywnie usługę `dlad.service`, w kontenerze kontener), bo serwer czyta listę folderów przy starcie.
  - `autostart on|off`: start razem z sesją użytkownika.
  - `pot on|off|status`: furtka na tokeny PO (priorytet L, patrz „Tokeny PO”).
  - `uninstall`: usuwa aplikację, pyta osobno, czy usunąć dane.
- Skrypt przechodzi `shellcheck` bez ostrzeżeń.

### Tryb natywny (budowany jako pierwszy)

1. `dlad install native` sprawdza i w razie potrzeby proponuje instalację pakietów z repozytoriów Archa: `python`, `ffmpeg`, `deno`. Polecenie `pacman` pokazuje mi do zatwierdzenia, sam go nie uruchamia przez `sudo` bez pytania.
2. Tworzy środowisko wirtualne Pythona w folderze danych i instaluje w nim zależności, w tym `yt-dlp[default]` (zawiera yt-dlp-ejs).
3. Instaluje usługę użytkownika systemd `dlad.service` (uvicorn na `127.0.0.1`). `dlad autostart on` po prostu ją włącza.
4. Aplikacja działa z uprawnieniami mojego użytkownika. Mimo to zapisuje tylko w folderze biblioteki i w folderach dodanych przez `dlad folder add` (ta sama lista co w trybie kontenerowym).
5. Tylko w tym trybie przycisk „Otwórz folder” w Bibliotece otwiera menedżer plików. Robi to przez D-Bus (`org.freedesktop.FileManager1.ShowFolders`, wywołanie z listą argumentów), bo usługa systemd często nie ma zmiennych `DISPLAY` i `WAYLAND_DISPLAY` potrzebnych do `xdg-open`. `xdg-open` jest tylko zapasowym sposobem. W trybie kontenerowym w tym miejscu jest „Kopiuj ścieżkę”.

### Tryb kontenerowy (Docker lub Podman)

Ma działać bez zmian w plikach z Dockerem i z Podmanem, także w trybach bez roota.

1. `packaging/Containerfile` zgodny z Dockerem oraz jeden `packaging/compose.yaml` działający z `docker compose` i `podman compose`. Bez opcji specyficznych dla jednego silnika (np. bez `userns_mode: keep-id`).
2. Obraz bazowy `python:3.12-slim` (Debian). Nie Alpine: Deno jest budowany pod glibc. Deno nie ma w apt Debiana, więc skopiuj binarkę z oficjalnego obrazu Deno (`COPY --from=` z przypiętym tagiem, wersja co najmniej 2.3.0; aktualny tag sprawdź). Ustaw `PYTHONDONTWRITEBYTECODE=1`.
3. W obrazie: Python, `yt-dlp[default]` (z yt-dlp-ejs), ffmpeg, Deno, mutagen, Pillow i ytmusicapi. Sposób instalacji sprawdź w aktualnej wiki EJS projektu yt-dlp.
4. **Właściciel plików.** Kontener działa od razu jako zwykły użytkownik, ustawiony w `compose.yaml` przez `user: "${PUID}:${PGID}"`. Skrypt `dlad` wykrywa silnik i tryb, i sam ustawia te zmienne:
   - Docker z rootem (użytkownik w grupie `docker`): `PUID=$(id -u)`, `PGID=$(id -g)`,
   - Docker bez roota (`docker info` pokazuje `rootless` w `SecurityOptions`) i Podman bez roota: `PUID=0`, `PGID=0`, bo root w takim kontenerze to mój użytkownik na hoście,
   - Podman uruchamiany przez `sudo` nie jest obsługiwany; skrypt mówi to wprost.
   W każdym przypadku pliki w bibliotece należą do mnie. `HOME` i `DENO_DIR` w kontenerze wskazują na folder danych, żeby wszystko było zapisywalne.
5. **Dostęp do folderów.** Kontener widzi tylko foldery, na które pozwoliłem:
   - folder danych aplikacji,
   - folder biblioteki (podany przy instalacji),
   - foldery dodatkowe dodane przez `dlad folder add <ścieżka>` (np. pendrive do auta, osobny folder na podcasty).
   `dlad folder add` sprawdza, czy folder istnieje i czy mój użytkownik może w nim pisać, dopisuje go do listy, generuje `compose.override.yaml` z montowaniem i restartuje kontener. Każdy folder jest montowany **pod tą samą ścieżką co na hoście**, więc ścieżki widoczne w interfejsie są prawdziwymi ścieżkami na moim komputerze.
6. **Autostart:** `dlad autostart on` ustawia w obu silnikach `restart: always` (kontener i tak jest usuwany przez `dlad down`, więc `unless-stopped` nic nie daje, a `podman-restart.service` w części wersji podnosi tylko kontenery z `always`).
   - Docker: wymaga włączonej usługi `docker.service`; skrypt to sprawdza i pokazuje polecenie do włączenia.
   - Podman bez roota: skrypt włącza `podman-restart.service` dla użytkownika. Bez `loginctl enable-linger`: kontener ma wstawać razem z moją sesją, a nie przy starcie komputera. README opisuje, jak włączyć linger, gdybym chciał start bez logowania.
   - Bez Quadleta, żeby nie utrzymywać drugiej konfiguracji.

### Aktualizacje yt-dlp (P)

- YouTube często coś zmienia, a nieaktualny yt-dlp to najczęstsza przyczyna błędów.
- Przy starcie, a potem raz na dobę, aplikacja sprawdza w PyPI, czy jest nowsza wersja yt-dlp. Jeśli jest, pokazuje komunikat z przyciskiem „Aktualizuj”. Bez aktualizacji automatycznych.
- **yt-dlp i yt-dlp-ejs aktualizuje się zawsze parą.** Wersja yt-dlp-ejs musi być dokładnie tą, którą przypina dane wydanie yt-dlp (odczytaj ją z `requires_dist` w danych PyPI tego wydania).
- Tryb natywny: `pip install -U "yt-dlp[default]"` w środowisku wirtualnym (pip sam dobierze parę).
- Tryb kontenerowy: para instalowana do `pylib/<wersja yt-dlp>/` w folderze danych poleceniem `pip install --target … --only-binary=:all: --no-deps yt-dlp==X yt-dlp-ejs==Y`. Zależności yt-dlp pochodzą z obrazu, więc `pylib` nie przesłoni np. mutagen.
  - Proces roboczy przy starcie wybiera **nowszą** z par: z `pylib` albo z obrazu. Dzięki temu po `dlad update` stara wersja z `pylib` nie przesłoni nowszej z obrazu.
  - Jeśli import wybranej pary się nie uda, proces używa wersji z obrazu i zapisuje ostrzeżenie. Stare katalogi w `pylib` są usuwane, zostaje najnowszy.
- W obu trybach instalacja tylko z gotowych paczek (`--only-binary=:all:`), bez uruchamiania skryptów instalacyjnych.
- Po instalacji pula procesów i proces pomocniczy są odtwarzane; trwające zadania kończą się na starej wersji.
- ytmusicapi działa w procesie serwera, więc aktualizuje go tylko `dlad update` (z restartem).

## Pobieranie, konwersja, nazewnictwo i tagi

### Podział pracy między yt-dlp a aplikacją

- yt-dlp tylko pobiera i przepakowuje lub konwertuje dźwięk, a w razie potrzeby wycina fragmenty SponsorBlock i tnie po rozdziałach. Zapisuje pliki do folderu tymczasowego zadania (patrz niżej).
- Aplikacja sama wylicza docelowe ścieżki (po połączeniu metadanych), sama zapisuje tagi i okładkę (mutagen) i przenosi gotowe pliki na miejsce.
- Nie używaj więc w yt-dlp: `--parse-metadata` do numerów utworów, `-o` do ostatecznej ścieżki, `--embed-thumbnail`, `--embed-metadata` ani `--download-archive`. Numery, nazwy, tagi, okładkę i archiwum obsługuje aplikacja.

### Folder tymczasowy

- Domyślnie `.dlad-tmp/<id zadania>/` w katalogu głównym folderu docelowego: ten sam system plików, więc gotowe pliki przenosi się szybko i atomowo.
- Gdy folder docelowy leży na nośniku wymiennym albo wolnym systemie plików (`/sys/block/<urządzenie>/removable` = 1, punkt montowania pod `/run/media` lub `/media`, albo system plików `vfat`, `exfat`, `ntfs`, `fuseblk`), folder tymczasowy jest w folderze danych. Na koniec plik jest kopiowany do folderu docelowego pod tymczasową nazwą i dopiero potem zmieniany na właściwą.
- Skan biblioteki zawsze pomija `.dlad-tmp`.

### Format

- Wybór formatu przy każdym pobraniu: **opus, m4a, mp3 (V0)**. Domyślnie opus, domyślny format do zmiany w ustawieniach.
- Przy wyborze formatu krótka podpowiedź: YouTube trzyma dźwięk w opusie lub AAC, więc opus i m4a omijają drugą stratną konwersję, a mp3 jest najbardziej zgodny ze sprzętem.
- Nie oferuj FLAC ani mp3 320 kb/s jako „lepszej jakości”: ze stratnego źródła o ok. 130–160 kb/s nic nie zyskują.
- **Bez zbędnej konwersji.** Selektor formatu musi pasować do formatu docelowego:
  - opus: `bestaudio[acodec=opus]/bestaudio`, potem tylko przepakowanie do `.opus` bez ponownego kodowania,
  - m4a: `bestaudio[ext=m4a]/bestaudio[acodec^=mp4a]/bestaudio`, potem tylko przepakowanie,
  - mp3: `bestaudio` i kodowanie V0 (jedyny przypadek kodowania).
  Gdy wybrany strumień nie ma pasującego kodeka, aplikacja koduje i zaznacza to w logu.

### Nazewnictwo

- Szablon nazwy w składni szablonów yt-dlp, wyliczany metodą `YoutubeDL.evaluate_outtmpl` w procesie pomocniczym, na połączonych metadanych (po MusicBrainz), nie na surowych danych z YouTube. Ta sama metoda daje podgląd na żywo w ustawieniach.
- Pola dostępne w szablonie: `album_artist`, `artist`, `album`, `release_year`, `disc_number`, `track_number`, `title`. To te same pola podstawowe, które trafiają do tagów (patrz „Tagi i okładka”), więc nazwa pliku i tagi zawsze się zgadzają. Aplikacja ustawia `disc_number` **tylko** dla albumów z więcej niż jedną płytą, więc warunkowe fragmenty szablonu same znikają.
- Wartości pól są czyszczone **przed** wstawieniem do szablonu (reguły niżej), więc `/` w tytule czy nazwie albumu nigdy nie tworzy podfolderu. Podfoldery wyznacza wyłącznie `/` zapisany w samym szablonie.
- Rozszerzenie pliku aplikacja dopisuje sama.
- Gotowe szablony albumów:
  - **Domyślny** (`Wykonawca/Album/01 - Tytuł`):
    `%(album_artist)s/%(album)s/%(disc_number&{}-|)s%(track_number)02d - %(title)s`
  - **Z rokiem** (`Wykonawca/Album (Rok)/01 - Tytuł`, bez nawiasu, gdy roku brak):
    `%(album_artist)s/%(album)s%(release_year& ({})|)s/%(disc_number&{}-|)s%(track_number)02d - %(title)s`
  - **Płaski** (`Wykonawca - Album/01 Tytuł`):
    `%(album_artist)s - %(album)s/%(disc_number&{}-|)s%(track_number)02d %(title)s`
  Na albumie dwupłytowym pliki nazywają się `1-01 - Tytuł`, `2-01 - Tytuł` i nie kolidują ze sobą.
- **Szablon dotyczy tylko albumów** (także pojedynczego utworu dopasowanego do albumu). Dwie struktury są sztywne i nie zależą od szablonu:
  - **Pojedynczy utwór spoza albumu:** `Wykonawca/Single/Tytuł`, bez numeru. Wykonawca to pierwszy wykonawca utworu (dla „A feat. B” folder `A`). Tag albumu = tytuł utworu, wykonawca albumu = ten sam pierwszy wykonawca.
  - **Playlista, która nie jest albumem** (np. moja składanka): `Playlisty/<nazwa playlisty>/01 - Wykonawca - Tytuł` (numer = pozycja na playliście), z tagami prawdziwego albumu każdego utworu (album ustala T10 przez YouTube Music, w tle, z pamięcią podręczną). Gdy albumu nie da się ustalić, utwór dostaje tylko tytuł i wykonawcę. Bez pliku `.m3u8` (decyzja użytkownika).
- **Szablon globalny i zestawy:** szablon w Ustawieniach jest domyślny. Zestaw ustawień domyślnie go dziedziczy, ale może mieć własny (np. płaski w „Album mp3 do auta”).
- Folder wykonawcy zawsze z **wykonawcy albumu**, nigdy z wykonawcy utworu. Utwór z gościem („A feat. B”, „A, B”) ląduje w folderze albumu A.
- **Ścieżka zawsze do edycji.** W podglądzie przed pobraniem mogę zmienić folder albumu (jedno pole) i nazwę każdego utworu. Zmiana dotyczy tylko tego pobrania i nie rusza szablonu. Obok przycisk „Przywróć automatyczną”.
- Przy edycji folderu podpowiadaj istniejące foldery z biblioteki. Gdy wykonawca już tam jest, zaproponuj jego dokładną pisownię, żeby nie powstały duplikaty typu „Beatles” i „The Beatles”.
- Sprawdzanie na żywo: niedozwolone znaki, za długa ścieżka, kolizja z istniejącym plikiem (do wyboru: pomiń, nadpisz, dodaj numer; domyślnie pomiń). Wariant „dodaj numer” (` (2)` przed rozszerzeniem) wylicza `naming.build_paths`, żeby nowa nazwa też przeszła limity długości.
- Folder już pobranego albumu też mogę zmienić w Bibliotece. Aplikacja przenosi pliki audio i `cover.jpg` i aktualizuje swoje dane.
- **Nazwy zawsze bezpieczne dla Windows**, niezależnie od systemu: te same reguły co opcja `windowsfilenames` w yt-dlp (w tym zarezerwowane nazwy typu `CON`, `NUL`, końcowe kropki i spacje), stosowane w `naming.py` funkcjami z yt-dlp.
- **Limity długości:** każdy człon ścieżki najwyżej 255 **bajtów** w UTF-8 (polskie litery to 2 bajty), a cała ścieżka względem folderu docelowego najwyżej 200 **znaków**, żeby zmieściła się w limicie 260 znaków Windows po skopiowaniu. Przy przekroczeniu skracaj najpierw tytuł utworu, potem nazwę albumu, a jeśli to nie wystarczy, nazwę folderu wykonawcy, zawsze z zachowaniem rozszerzenia i numeru.

### Tagi i okładka

- **Tylko podstawowe tagi** (decyzja użytkownika): tytuł, wykonawca, album, wykonawca albumu, numer utworu i liczba utworów, numer płyty i liczba płyt (tylko dla albumów z więcej niż jedną płytą), rok wydania, znacznik kompilacji (tylko dla składanek). Do tego okładka i, gdy włączony, ReplayGain.
- Nic więcej: bez gatunku, wytwórni, pełnej daty, ISRC, identyfikatorów MusicBrainz, tekstów i komentarzy. Przy zapisie aplikacja usuwa z pliku wszystkie inne tagi (np. pozostałości po kontenerze źródłowym), żeby plik miał dokładnie te pola.
- Identyfikatory MusicBrainz (wydania, grupy wydań, nagrań) aplikacja trzyma **tylko w swojej bazie**: służą do wykrywania duplikatów, „Sprawdź kompletność” i „Odśwież metadane”.
- Wykonawca albumu = główny wykonawca albumu. Przy kilku wykonawcach („A, B”) bierz pierwszego, żeby album nie rozbijał się w odtwarzaczu. Składanki różnych wykonawców dostają wykonawcę albumu „Various Artists” i znacznik kompilacji.
- Okładka osadzana **raz**, przez aplikację, po wyborze w podglądzie. Kwadratowa: jeśli obraz nie jest kwadratowy (np. miniatura 16:9 z YouTube), przytnij go do środka przed osadzeniem.
- `cover.jpg` powstaje **tylko w folderze albumu** (układ `ALBUM`). W folderach `Single` i `Playlisty/<nazwa>` leżą utwory z różnych wydań, więc wspólny `cover.jpg` nadpisywałby się; tam okładka jest tylko osadzona w pliku.

### ReplayGain (P)

Domyślnie włączony, wyłączalny w ustawieniach. Po pobraniu albumu mierzy głośność, bez zmiany dźwięku:

- **Utwór:** filtr `ebur128` w ffmpeg z `peak=true` daje głośność zintegrowaną (LUFS) i szczyt rzeczywisty.
- **Album:** głośność zmierzona na wszystkich utworach albumu sklejonych w jeden strumień (np. filtr `concat`), a nie średnia wyników utworów. Szczyt albumu to największy szczyt utworu.
- **mp3 i m4a:** `REPLAYGAIN_TRACK_GAIN`, `REPLAYGAIN_ALBUM_GAIN` (w dB, względem −18 LUFS) oraz `REPLAYGAIN_TRACK_PEAK`, `REPLAYGAIN_ALBUM_PEAK` (liniowo).
- **opus:** `R128_TRACK_GAIN`, `R128_ALBUM_GAIN` jako liczba całkowita w formacie Q7.8 (dB × 256, zaokrąglone), względem −23 LUFS. Wartość R128 działa **dodatkowo** do „output gain” z nagłówka pliku. Dekoder opus w ffmpeg stosuje „output gain” już przy dekodowaniu (sprawdź to testem), więc zmierzona głośność go zawiera i wzór to po prostu `round((−23 − L) × 256)`. Nie dodawaj „output gain” drugi raz.
- Tagi albumowe tylko dla układu `ALBUM`. Single i utwory z playlist dostają tylko tagi utworu (odtwarzacze w trybie albumowym same wracają do wartości utworu).
- Test sprawdza wartości na sinusie o znanej głośności.

### Oficjalne audio i metadane z kilku źródeł

- Zawsze wybieraj oficjalne audio (wersję albumową), a nie teledysk. Teledyski często mają intro, dialogi, efekty i inną długość.
- Dla albumów z YouTube Music bierz utwory z samego albumu (wydania studyjne z kanałów „Topic”).
- Gdy link prowadzi do teledysku lub zwykłego filmu: odczytaj wykonawcę i tytuł, wyszukaj utwór w YouTube Music (ytmusicapi) i wybierz wynik typu „utwór”, nie „film”. Musi pasować wykonawca, tytuł i długość (tolerancja ±3 s; długość z YouTube Music lub Deezera).
- Pomijaj wersje live, remix, sped up, cover i lyric video, chyba że to one są w linku lub tytule.
- W podglądzie pokaż, którą wersję wybrano, z możliwością powrotu do oryginalnego linku.
- **Źródła metadanych** (wszystkie bez klucza API). Wszystkie służą tylko do ustalenia pól podstawowych (tytuł, wykonawca, album, wykonawca albumu, numery utworów i płyt, liczby utworów i płyt, rok, kompilacja) i długości utworów do porównań:
  - **YouTube Music** (ytmusicapi, wywołania synchroniczne w osobnych wątkach): pierwszy, natychmiastowy podgląd (lista utworów, długości, rok, okładka).
  - **Deezer** (publiczne API, duży limit zapytań): data wydania (rok), podział na płyty i okładka. Wyszukanie albumu i pobranie albumu z listą utworów, czyli 2–3 zapytania na album. Bez zapytań o pojedyncze utwory.
  - **MusicBrainz**: źródło rozstrzygające. Najwyżej 1 zapytanie na sekundę (globalnie dla całej aplikacji) i własny User-Agent `dlad/<wersja> ( <kontakt> )`, gdzie kontakt to adres z instalacji albo, gdy go brak, sama nazwa i wersja.
    - Budżet: **zwykle 2, najwyżej 4 zapytania na album**. Wyszukanie wydania, wstępny wybór kandydatów po wykonawcy, tytule i liczbie utworów z wyników wyszukiwania, a potem pobranie najwyżej 3 kandydatów z `inc=recordings+artist-credits+release-groups+media` (dopiero tam są długości utworów). Kandydaci z tej samej grupy wydań pochodzą zwykle z tych samych wyników wyszukiwania. Jeśli ich tam nie ma, jedno zapytanie o wydania grupy jest dozwolone, ale tylko w ramach limitu 4 (wtedy pobierasz najwyżej 2 kandydatów).
    - Nigdy nie odpytuj MusicBrainz osobno o każdy utwór.
  - **iTunes** nie jest źródłem metadanych, tylko okładek (patrz „Okładki z innych źródeł”).
- Przy rozbieżnościach wygrywa MusicBrainz. Gdy MusicBrainz nie znalazł albumu, wygrywa Deezer, potem YouTube Music. Różnice pokaż w podglądzie, żebym mógł poprawić ręcznie. Porównywane są tylko pola podstawowe.
- **Dopasowanie do MusicBrainz jest pewne**, gdy zgadza się wykonawca, tytuł albumu i liczba utworów, a długości utworów różnią się najwyżej o 3 s (po odjęciu fragmentów wycinanych przez SponsorBlock). W przeciwnym razie aplikacja nie zgaduje: używa danych z Deezera lub YouTube Music, a w podglądzie pokazuje to jako sprawę do decyzji z listą kandydatów. Gdy różni się tylko liczba utworów (np. wersja deluxe z bonusami), wśród kandydatów są też inne wydania z tej samej grupy wydań.

### Okładki z innych źródeł (P)

- **Podstawa (M, przed siatką):** okładka z YouTube Music (a gdy jest, z Deezera, `cover_xl`) przechodzi przez serwer: pamięć podręczna, miniatura, pełny obraz pod adresem serwera aplikacji. Podgląd w M2 pokazuje ją bez siatki. Sprawa „brak okładki co najmniej 600×600” działa już w M.
- Oprócz miniatury z YouTube szukaj okładki w: Cover Art Archive (po identyfikatorze wydania z dopasowania MusicBrainz, bez dodatkowych zapytań do MusicBrainz), iTunes (jedno zapytanie na album, niski limit) i Deezer (publiczne wyszukiwarki bez klucza).
- Szukaj po wykonawcy i albumie. Preferuj kwadratowe obrazy w najwyższej rozdzielczości, co najmniej 600×600, najlepiej 1200×1200 lub więcej. Tam, gdzie źródło pozwala zamówić większy rozmiar parametrem w adresie (miniatury YouTube Music, iTunes, Deezer), zamawiaj największy; aktualne parametry sprawdź.
- **Kafelki do wyboru:** znalezione okładki ze wszystkich źródeł pokazuj jako siatkę kwadratowych kafelków z miniaturą. Na każdym kafelku: monochromatyczna ikonka lub nazwa źródła i rozdzielczość (np. 1400×1400).
- Kliknięcie kafelka otwiera duży podgląd w pełnej rozdzielczości. W podglądzie dwie akcje: „Użyj tej okładki” i „Zamknij”.
- Wszystkie obrazy przechodzą przez serwer aplikacji: serwer pobiera je, sprawdza, zapisuje w pamięci podręcznej i generuje małe miniatury (WebP, 300 px). Przeglądarka nie łączy się z zewnętrznymi serwisami. Miniatury ładuj leniwie, a pełny obraz pobieraj dopiero przy podglądzie lub wyborze.
- Zaznaczony kafelek ma wyraźną ramkę. Domyślnie zaznaczony jest pierwszy wynik o rozdzielczości co najmniej 600×600 według kolejności źródeł z ustawień (domyślnie: Cover Art Archive, iTunes, Deezer, YouTube).
- Ostatnie kafelki siatki: „Wklej adres obrazka” i „Wgraj własny plik”.
- Ta sama siatka kafelków jest w Bibliotece pod przyciskiem „Zmień okładkę”. Podmienia osadzoną okładkę i `cover.jpg` (gdy album go ma) bez ponownego pobierania muzyki.

### Linki

- Obsłuż `music.youtube.com`, `youtube.com` (w tym `m.youtube.com`) i `youtu.be`. Inne domeny odrzucaj z komunikatem.
- Rozpoznawaj typ linku: album z YouTube Music, playlista, pojedynczy utwór lub film, kanał.
- Link do kanału wykonawcy (P) pokazuje listę jego albumów i singli jako kafelki do zaznaczenia (osobny endpoint `POST /channels`). Dopóki T19 nie jest gotowe, podgląd odrzuca link do kanału zrozumiałym komunikatem.
- Cały album w jednym filmie z rozdziałami (P) tniesz na utwory według rozdziałów (bez ponownego kodowania).

### SponsorBlock (P, tylko dla filmów)

- SponsorBlock działa tylko wtedy, gdy źródłem dźwięku jest film z YouTube: teledysk, zwykły film, album w jednym filmie z rozdziałami albo wersja z filmu, bo oficjalnego audio nie znaleziono. Dla oficjalnego audio z YouTube Music (kanały „Topic”) jest wyłączony, bo tam nie ma czego wycinać.
- Obsługa przez opcje yt-dlp (odpowiednik `--sponsorblock-remove`). Domyślnie wycinana jest kategoria `music_offtopic` (fragmenty bez muzyki: intro, dialogi, outro). Pozostałe kategorie (np. sponsor, selfpromo) włączam w ustawieniach.
- Przełącznik w ustawieniach i w szczegółach pobrania. W podglądzie, przy utworach z filmu, pokaż, ile sekund zostanie wyciętych. Przy porównywaniu długości z innymi źródłami odejmij wycinane fragmenty.

### Tokeny PO (L, furtka, domyślnie wyłączona)

YouTube coraz częściej żąda tokenu PO (dowodu, że zapytanie wysyła prawdziwy klient). yt-dlp na razie radzi sobie bez niego, ale gdy przestanie, potrzebna będzie wtyczka.

- Dozwolona jest **dokładnie jedna** wtyczka: `bgutil-ytdlp-pot-provider`, w wersji przypiętej w kodzie aplikacji, instalowana z PyPI tylko z gotowych paczek, razem z parą yt-dlp.
- Wtyczka potrzebuje serwera tokenów. `dlad pot on` go uruchamia: w trybie kontenerowym jako drugą usługę w `compose.yaml` (profil `pot`, oficjalny obraz z przypiętym tagiem, wersja z Deno, bez publikowania portu na hosta); natywnie jako usługę użytkownika `dlad-pot.service`. Aktualny sposób uruchomienia sprawdź w README wtyczki.
- Ładowanie wtyczek z katalogów użytkownika jest zawsze wyłączone (odpowiednik opcji `--no-plugin-dirs`; aktualną nazwę opcji sprawdź).
- Ustawienia pokazują status i polecenie `dlad pot on` z przyciskiem „Kopiuj”, tak samo jak przy dodawaniu folderów. Komunikat o błędzie 403 i „potwierdź, że nie jesteś botem” podpowiada tę furtkę obok cookies i aktualizacji.

### Biblioteka i porządek w kolekcji (P)

- **Skan istniejącej biblioteki:** przy pierwszym uruchomieniu i na żądanie aplikacja odczytuje tagi plików już leżących w folderze biblioteki (mutagen). Dzięki temu podpowiada pisownię wykonawców, wykrywa albumy, które już mam (po identyfikatorze MusicBrainz z bazy aplikacji albo z tagów skanowanego pliku, jeśli inny program go zapisał, a gdy go brak, po wykonawcy albumu i tytule), i ostrzega w podglądzie przed duplikatem.
- Jeden folder to jeden wpis w Bibliotece, nawet gdy leżą w nim pliki w kilku formatach (np. opus i mp3 tego samego albumu). Wpis pokazuje listę formatów.
- **Odśwież metadane:** dla pobranego albumu ponownie pobiera dane z MusicBrainz i innych źródeł, pokazuje różnice i po zatwierdzeniu poprawia tagi i nazwy plików, bez ponownego pobierania muzyki.
- **Sprawdź kompletność:** porównuje pobrane utwory z listą utworów wydania w MusicBrainz. Brakujące utwory pokazuje z przyciskiem „Dobierz brakujące”.
- **Do sprawdzenia:** albumy z niepewnym dopasowaniem, błędami pojedynczych utworów lub brakami są wyróżnione w Bibliotece i dają się filtrować.

### Zachowanie

- **Archiwum pobranych** w SQLite, z kluczem (ID filmu, numer rozdziału, format). Numer rozdziału jest pusty dla zwykłych utworów, a dla albumu w jednym filmie każdy rozdział to osobny wpis. Ten sam utwór w tym samym formacie nie pobierze się drugi raz, ale zestaw „Album mp3 do auta” może pobrać album, który mam już w opus.
- **Wpis bez pliku:** jeśli plik z wpisu archiwum zniknął z dysku, przy podglądzie utwór liczy się jako niepobrany, a w logu jest informacja o tym.
- Domyślnie 1 album naraz (do ustawienia: 2), w nim 3 utwory równolegle. Ponawianie prób z rosnącym odstępem i opcjonalny limit prędkości.
- **Hamulec:** gdy YouTube zwróci 429 albo prośbę o potwierdzenie, że nie jestem botem, cała kolejka wstrzymuje się na 10 minut (z odliczaniem w UI i przyciskiem „Wznów teraz”), zamiast ponawiać i pogarszać blokadę.
- **Miejsce na dysku:** przed startem albumu aplikacja szacuje rozmiar (z `filesize_approx` albo długości × bitrate) i nie startuje, gdy w folderze docelowym lub tymczasowym jest za mało miejsca.
- Przerwany album da się dokończyć bez pobierania od nowa: gotowe utwory są zapisane w SQLite, a częściowo pobrane pliki zostają w folderze tymczasowym zadania. Folder tymczasowy jest usuwany po zakończeniu albumu, a osierocone foldery starsze niż 7 dni przy starcie aplikacji.
- **Powiadomienie systemowe** po zakończeniu albumu przez powiadomienia przeglądarki (działa, gdy karta aplikacji jest otwarta; zgoda pytana przy pierwszym pobraniu).

### Wydajność

- **Źródła z dużymi limitami najpierw.** Podgląd składa się z YouTube Music i Deezera, które odpowiadają szybko i nie mają ostrych limitów. MusicBrainz i iTunes (tylko okładki) są odpytywane minimalnie (budżety wyżej).
- **Podgląd przyrostowy.** Podstawowy podgląd (okładka, lista utworów, nazwy plików) pojawia się od razu. Dane z MusicBrainz, Deezera i dodatkowe okładki dochodzą przez SSE i uzupełniają widok, nie blokując go. Przycisk „Pobierz” jest aktywny od początku. Jeśli kliknę go wcześniej, pobieranie zaczyna się od razu, a tagi i nazwy zostaną ustalone po zebraniu metadanych, przed przeniesieniem plików na miejsce.
- **Podgląd nie robi pełnej ekstrakcji wielu filmów.** Pełna ekstrakcja z rozwiązywaniem wyzwań JS trwa kilka sekund na film, więc:
  - album z YouTube Music: tylko ytmusicapi,
  - playlista: płaska ekstrakcja yt-dlp (`extract_flat`), jedno zapytanie,
  - pojedynczy film: jedna pełna ekstrakcja (potrzebne są rozdziały i opis).
  Pełna ekstrakcja każdego utworu albumu odbywa się dopiero przy jego pobieraniu.
- **Bez podwójnej pracy:** wynik pełnej ekstrakcji z podglądu (pojedynczy film) jest używany do pobierania, jeśli ma mniej niż 4 godziny (adresy strumieni wygasają). Starsze dane pobieraj ponownie.
- **Bez zbędnej konwersji:** patrz „Format”. Kodowanie tylko dla mp3.
- Pobieranie, przepakowywanie, tagowanie, ReplayGain i okładki w osobnych procesach lub wątkach, żeby nie blokowały pobierania kolejnych utworów. Nie ustawiaj `concurrent_fragment_downloads`: audio z YouTube to małe pliki bez fragmentów, a dodatkowe połączenia tylko zwiększają ryzyko blokady.
- Pamięć podręczna wszystkich odpowiedzi zewnętrznych serwisów (SQLite i pliki), z czasem wygasania: metadane 30 dni, okładki 90 dni, wyniki wyszukiwania 1 dzień.
- Lekki frontend: bez frameworka, łącznie poniżej ok. 100 kB JS i CSS (bez fontu). Ikonki w jednym pliku SVG. Długie listy w Bibliotece doładowywane przy przewijaniu.
- Postęp przez SSE, najwyżej 4 aktualizacje na sekundę na zadanie.
- Cel: interfejs gotowy w mniej niż 1 s, podstawowy podgląd albumu z YouTube Music w 2–3 s, pełny (z MusicBrainz) do 10 s. Skrypt `tests/record/bench_preview.py` mierzy to na kilku prawdziwych linkach (uruchamiany ręcznie).

## Interfejs webowy

Interfejs po polsku, tylko w ciemnym motywie, tylko na komputer (przeglądarka). Nie projektuj osobnej wersji na telefon.

### Zasady prostoty

- **Główna ścieżka to wklej i gotowe.** Wklejenie linku (albo Enter w polu) od razu uruchamia podgląd, bez osobnego przycisku „Sprawdź”.
- **Podgląd pokazuje streszczenie i tylko to, co wymaga decyzji.** Reszta jest dostępna w „Szczegółach”, ale nie zajmuje miejsca.
- **Sprawy do decyzji** (panel „Do sprawdzenia” nad listą utworów, widoczny tylko, gdy coś w nim jest):
  - niepewne dopasowanie oficjalnego audio lub albumu w MusicBrainz,
  - rozbieżności metadanych między źródłami,
  - kolizja z istniejącym plikiem lub możliwy duplikat albumu,
  - brak okładki o rozdzielczości co najmniej 600×600.
  Każda sprawa ma od razu przyciski z rozwiązaniami (np. „Użyj MusicBrainz”, „Zostaw z YouTube”, „Wybierz ręcznie”).
- **„Pobieraj od razu”** (przełącznik przy polu linku, pamiętany): gdy jest włączony, pobieranie startuje samo po podglądzie, jeśli panel „Do sprawdzenia” jest pusty **po zakończeniu zapytań do MusicBrainz** (albo po ich nieudanym zakończeniu). Gdy coś wymaga decyzji, aplikacja zatrzymuje się i czeka na mnie.
- Przycisk „Pobierz” zawsze w tym samym miejscu, przyklejony na dole panelu opcji.
- Bez natywnych list rozwijanych: wybory jako rzędy przycisków, kafelki albo panele.

### Wygląd

- Ciemny, spokojny, z okładkami albumów na pierwszym planie jako duże kafelki. Dużo wolnej przestrzeni, jeden kolor akcentu, zaokrąglone rogi, czytelna typografia.

### Menu i ikonki

- Menu jako wąski pasek boczny po lewej.
- Ikonki monochromatyczne, z jednego zestawu (np. Lucide lub Tabler), jako SVG dołączone lokalnie i barwione kolorem tekstu (`currentColor`).
- Pozycje menu: Pobierz, Kolejka, Biblioteka, Ustawienia. Każda z ikonką i krótkim podpisem.
- Aktywna pozycja wyróżniona jasnością ikonki i podpisu, bez kolorowych teł.
- Licznik aktywnych zadań przy ikonce Kolejki.

### Ekrany

1. **Pobierz.**
   - Pole na link (albo kilka linków, jeden w linii; każdy staje się osobnym podglądem) i przełącznik „Pobieraj od razu”.
   - Podgląd: duża okładka, wykonawca, album, rok, lista utworów z docelowymi nazwami plików, wybraną wersją (oficjalne audio czy film) i polem wyboru przy każdym utworze (zaznacz wszystkie, zakres z Shift, pojedyncze). Wykonawcę, album i rok mogę poprawić kliknięciem w tekst.
   - Panel „Do sprawdzenia” (tylko gdy potrzebny).
   - Panel opcji z boku, zawsze widoczny i krótki: zestaw ustawień (rząd przycisków), format (rząd przycisków), folder docelowy (gdy mam więcej niż jeden dozwolony folder), przycisk „Pobierz”.
   - „Szczegóły” (rozwijane): okładki (kafelki), edycja ścieżki i nazw plików, SponsorBlock (tylko gdy źródłem jest film), porównanie metadanych ze wszystkich źródeł (pola podstawowe), zaawansowane opcje yt-dlp.
2. **Kolejka.**
   - Po kliknięciu „Pobierz” album od razu trafia do kolejki jako karta, a ekran Pobierz się nie blokuje: mogę od razu wklejać kolejne linki. Postęp aktualizuje się sam, bez odświeżania strony.
   - Karta na każdy album z paskiem postępu albumu i bieżącego utworu. Status: w kolejce, pobieranie, przetwarzanie, tagowanie, gotowe, błąd, anulowane. Przyciski: anuluj, ponów, pokaż log.
   - Podział na „W toku” oraz „Gotowe i błędy”. Przyciski: ponów wszystkie nieudane, wyczyść gotowe, wyczyść błędy.
   - Przełącznik „Start automatyczny”. Gdy jest wyłączony, zadania czekają w kolejce, aż kliknę „Start”.
   - Gdy działa hamulec, nad kolejką widać przyczynę, odliczanie i „Wznów teraz”.
3. **Biblioteka.**
   - Pobrane albumy jako siatka okładek z datą pobrania, z wyszukiwaniem i filtrem „Do sprawdzenia”.
   - Akcje albumu: otwórz folder (tryb natywny) lub kopiuj ścieżkę (tryb kontenerowy), zmień okładkę, zmień folder, odśwież metadane, sprawdź kompletność, odsłuchaj (odtwarzacz w przeglądarce), pobierz ponownie, usuń z archiwum (żeby dało się pobrać ponownie).
   - Historia pobrań z miniaturami i wyszukiwaniem, z ponowieniem jednym kliknięciem.
4. **Ustawienia.**
   - Folder biblioteki i lista folderów dodatkowych. Nowy folder dodaje się poleceniem `dlad folder add`; aplikacja pokazuje to polecenie z przyciskiem „Kopiuj”, bo z przeglądarki nie da się dać kontenerowi dostępu do nowego folderu.
   - Domyślny format, szablon nazwy z podglądem na żywo na przykładowym albumie (także dwupłytowym i bez roku).
   - Zestawy ustawień, kolejność źródeł okładek, ReplayGain, SponsorBlock, liczba równoległych pobrań, limit prędkości.
   - Cookies: import pliku `cookies.txt` (np. dla treści z ograniczeniem wiekowym), z ostrzeżeniem, że używa sesji mojego konta. W trybie natywnym dodatkowo `--cookies-from-browser` (przeglądarki oparte na Chromium wymagają do tego pakietu `secretstorage`, więc tryb natywny instaluje `yt-dlp[default,secretstorage]`; sprawdź w README yt-dlp).
   - Tokeny PO: status i polecenie `dlad pot on` do skopiowania.
   - Przycisk „Aktualizuj yt-dlp” i status narzędzi (ten sam co `doctor`).

### Zestawy ustawień

- Zestaw to: format, szablon nazwy (domyślnie dziedziczony z ustawień), folder docelowy (z listy dozwolonych), SponsorBlock, ReplayGain i opcjonalnie zaawansowane opcje yt-dlp.
- Gotowe zestawy: „Album opus” (domyślny) i „Album mp3 do auta” (mp3 V0, szablon płaski).
- Zaawansowane opcje yt-dlp tylko z białej listy (patrz „Bezpieczeństwo”), w „Szczegółach” zestawu.

## Obsługa błędów i bezpieczeństwo

### Błędy

- Zrozumiałe komunikaty po polsku dla typowych przypadków: brak środowiska JavaScript (z linkiem do wiki EJS), błąd 403, prośba YouTube o potwierdzenie, że nie jestem botem (z podpowiedzią o cookies, aktualizacji i tokenach PO), treść niedostępna w regionie, wymagane logowanie, brak ffmpeg, brak dostępu do folderu (z poleceniem `dlad folder add`), brak miejsca na dysku.
- Błąd jednego utworu nie zatrzymuje albumu. W UI widać, który utwór się nie udał i dlaczego, a album trafia do „Do sprawdzenia”.
- Pełny log każdego zadania w pliku i do podglądu w UI. Logi starsze niż 30 dni są usuwane.

### Bezpieczeństwo

Aplikacja nie ma logowania, więc musi się bronić przed stronami otwartymi w tej samej przeglądarce, które mogą wysyłać zapytania na `localhost`.

**Dostęp do API**

- Port tylko na `127.0.0.1` po stronie hosta, w obu trybach.
- Sprawdzanie nagłówka `Host`: dozwolone tylko `localhost` i `127.0.0.1` z właściwym (zewnętrznym) portem (ochrona przed DNS rebinding).
- Każde zapytanie zmieniające stan (POST, PUT, PATCH, DELETE) musi mieć zgodny nagłówek `Origin` i token CSRF: ciasteczko `dlad_csrf` (`SameSite=Strict`, `Path=/`, **bez** `HttpOnly`, bo skrypt strony musi je odczytać) ustawiane przy wejściu na stronę główną, i ten sam token w nagłówku `X-CSRF-Token`. Zapytania GET nigdy niczego nie zmieniają w stanie aplikacji (zapis do pamięci podręcznej przy pobraniu obrazka się nie liczy).
- Nagłówki: ścisła Content-Security-Policy (`default-src 'self'`, bez skryptów i stylów inline, `img-src 'self' blob:` (`blob:` tylko do podglądu wgrywanego pliku), `media-src 'self'`, `connect-src 'self'`, `frame-ancestors 'none'`), `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`. Przez CSP atrybut `style` ustawiany z JS (`setAttribute('style', …)`) nie działa; dynamiczne style (np. szerokość paska postępu) tylko przez `element.style.<właściwość>` albo klasy CSS.

**yt-dlp i polecenia**

- Zaawansowane opcje yt-dlp w zestawach tylko z białej listy (np. limit prędkości, liczba ponowień, odstępy między zapytaniami, klient YouTube), z kontrolą typów. Zakazane m.in.: `exec`, `postprocessor_args`, `external_downloader` i jego argumenty, `outtmpl`, `paths`, `cookiefile`, `load_info_filename`, katalogi wtyczek.
- Wtyczki yt-dlp: tylko jedna z sekcji „Tokeny PO”, ładowanie z katalogów użytkownika wyłączone.
- Żadnych danych z metadanych ani z formularzy w poleceniach powłoki. `shell=True` zabronione. Każde wywołanie ffmpeg i innych programów z listą argumentów.

**Ścieżki**

- Każda ścieżka zapisu, odczytu, przeniesienia i usunięcia jest sprawdzana po rozwiązaniu (`Path.resolve()`) i musi leżeć w jednym z dozwolonych folderów (lub w folderze danych). Metadane z YouTube (np. tytuł z `../`) i ścieżki edytowane ręcznie nie mogą wyprowadzić pliku poza nie. Dowiązania symboliczne prowadzące poza dozwolone foldery są odrzucane.
- Odsłuchiwanie w przeglądarce serwuje tylko pliki audio z biblioteki, po tej samej kontroli ścieżki, z obsługą zapytań `Range`.

**Zewnętrzne dane**

- Linki do pobrania tylko z domen YouTube.
- Jedyny wyjątek to „Wklej adres obrazka”. Tu dowolny adres, ale:
  - tylko `http` i `https`,
  - adres musi wskazywać na publiczny adres IP: blokada adresów prywatnych, loopback, link-local, CGNAT (100.64.0.0/10), multicast, zarezerwowanych, sieci kontenera, IPv6 lokalnych oraz adresów IPv4 zapisanych jako IPv6; sprawdzana także po każdym przekierowaniu (najwyżej 3),
  - połączenie idzie do **już sprawdzonego** adresu IP (z zachowaniem nazwy hosta dla TLS i `Host`), a nie do nazwy rozwiązanej drugi raz, bo inaczej DNS rebinding omija blokadę,
  - limit 20 MB (liczony w trakcie pobierania, nie tylko z nagłówka), limit czasu 15 s,
  - plik musi się otworzyć w Pillow jako obraz (z limitem liczby pikseli) i jest zapisywany na nowo jako JPEG.
- Te same zasady dla wgrywanych plików (limit rozmiaru, weryfikacja i ponowny zapis przez Pillow).
- Wszystkie dane z zewnątrz (metadane, nazwy plików, komunikaty błędów z yt-dlp) wstawiaj w interfejsie wyłącznie przez `textContent`, nigdy jako HTML.

**Dane wrażliwe**

- Plik cookies w folderze danych z uprawnieniami `0600`. API nigdy nie zwraca jego zawartości, a logi jej nie zapisują (także nagłówków `Cookie` i adresów strumieni z parametrami). Można go usunąć jednym przyciskiem.

**Kontener**

- Kontener działa jako zwykły użytkownik (patrz „Właściciel plików”), z `cap_drop: [ALL]`, `security_opt: [no-new-privileges:true]`, systemem plików obrazu tylko do odczytu (`read_only: true`) i `tmpfs` na `/tmp`.
- Montowane są tylko folder danych, folder biblioteki i foldery dodane przez `dlad folder add`.

## Sposób pracy i kryteria gotowości

Pracuj według `ZADANIA.md`: sesja główna jest koordynatorem, a zadania wykonują osobni agenci. Po każdym kamieniu milowym (M1–M5 w `ZADANIA.md`) uruchom wynik i pokaż mi, co działa.

Zasady:

- Zanim użyjesz opcji yt-dlp, sprawdź ją w aktualnym README i wiki projektu. Opcje i wymagania zmieniają się razem z YouTube.
- Testy automatyczne bez dostępu do sieci, oparte na zapisanych danych w `tests/fixtures/`. Fixtures nagrywają skrypty z `tests/record/` (uruchamiane ręcznie, z siecią):
  - szablony nazw (album jedno- i dwupłytowy, brak roku, pojedynczy utwór, playlista), czyszczenie nazw plików i limity długości w bajtach i znakach. Dane wejściowe to zapisane w JSON połączone metadane (`ReleaseMeta` i `TrackMeta`), bo szablon działa na nich, a nie na surowych danych z YouTube. Tytuły z `yt-dlp --dump-json` służą tylko jako przypadki brzegowe czyszczenia (dziwne znaki, emoji, `../`),
  - łączenie metadanych i ocena pewności dopasowania (na zapisanych odpowiedziach MusicBrainz, Deezera i YouTube Music),
  - bezpieczeństwo: ścieżki z `../` i dowiązaniami, adresy obrazków wskazujące na sieć prywatną (także po przekierowaniu i przez rebinding), opcje yt-dlp spoza białej listy, zapytania bez tokenu CSRF, z obcym `Origin` i z obcym `Host`,
  - tagowanie i ReplayGain: krótkie pliki testowe generowane przez ffmpeg (sinus) w każdym formacie, z odczytem tagów, okładki i wartości po zapisie; po zapisie plik nie ma żadnych tagów spoza listy podstawowej,
  - izolacja: proces serwera nie importuje `yt_dlp` (test w osobnym, świeżym interpreterze, bo inne testy importują `naming.py`).
- Testy wymagające prawdziwego YouTube, Dockera, Podmana i czystego systemu są w `TESTY_RECZNE.md` jako lista kroków do wykonania przeze mnie.
- README po polsku: instalacja w obu trybach, dodawanie folderów, uruchomienie, aktualizacja, typowe problemy i ich rozwiązania, sekcja „Decyzje projektowe”.

Gotowe, gdy (automatycznie = test w `tests/`, ręcznie = krok w `TESTY_RECZNE.md`):

- [ ] (ręcznie) `dlad install native` i `dlad up` działają, a `doctor` pokazuje same zielone statusy.
- [ ] (ręcznie) `dlad install container` i `dlad up` stawiają wszystko na czystym Arch Linuksie, z Dockerem i z Podmanem bez roota, a `doctor` pokazuje same zielone statusy.
- [ ] (ręcznie) Pliki w bibliotece należą do mojego użytkownika, w każdym trybie.
- [ ] (automatycznie + ręcznie) `dlad folder add <ścieżka>` pozwala zapisywać w nowym folderze, a aplikacja odmawia zapisu poza dozwolonymi folderami.
- [ ] (automatycznie + ręcznie) Link do albumu z YouTube Music daje folder `Wykonawca/Album/` z plikami `01 - Tytuł.opus` we właściwej kolejności, z tagami i kwadratową okładką. Album dwupłytowy daje `1-01 - …` i `2-01 - …`.
- [ ] (automatycznie) Utwór z gościem trafia do folderu wykonawcy albumu, a nie do osobnego folderu.
- [ ] (ręcznie) Link do teledysku daje oficjalne audio z albumu, a podgląd pokazuje, którą wersję wybrano.
- [ ] (automatycznie + ręcznie) Pliki mają tylko podstawowe tagi (tytuł, wykonawca, album, wykonawca albumu, numery i liczby utworów oraz płyt, rok, kompilacja), okładkę i ReplayGain, z wartościami z MusicBrainz, gdy dopasowanie jest pewne. Innych tagów w plikach nie ma, a nazwy plików i folderów wynikają z tych samych pól.
- [ ] (automatycznie) Format wybrany dla danego pobrania jest tym, który ląduje na dysku. Opus i m4a nie są kodowane ponownie.
- [ ] (ręcznie, `bench_preview.py`) Podstawowy podgląd albumu pojawia się w 2–3 s, a dane z MusicBrainz dochodzą bez blokowania widoku.
- [ ] (ręcznie) Przy włączonym „Pobieraj od razu” album bez spraw do decyzji pobiera się bez żadnego kliknięcia po wklejeniu linku, a album z niepewnym dopasowaniem zatrzymuje się w panelu „Do sprawdzenia”.
- [ ] (ręcznie) Automatyczną ścieżkę mogę zmienić przed pobraniem i po nim.
- [ ] (ręcznie) Okładki z kilku źródeł widać jako kafelki z podglądem. Wybraną aplikacja pobiera i osadza, także w już pobranym albumie.
- [ ] (ręcznie) SponsorBlock wycina oznaczone fragmenty bez muzyki z teledysków i innych filmów, a przy oficjalnym audio się nie włącza.
- [ ] (ręcznie) Kolejka aktualizuje się na żywo, a w trakcie pobierania mogę dodawać kolejne linki.
- [ ] (automatycznie) Aplikacja nie zapisuje na dysku nic poza plikami audio i `cover.jpg` (w folderach albumów): bez tekstów, `.lrc` i `.m3u8`.
- [ ] (ręcznie) Przy starcie aplikacja informuje o nowej wersji yt-dlp i aktualizuje ją jednym kliknięciem, a następne zadanie już jej używa.
- [ ] (ręcznie) Link do kanału wykonawcy pokazuje listę albumów do zaznaczenia.
- [ ] (ręcznie) Album w jednym filmie z rozdziałami trafia na dysk jako osobne utwory, a ponowne wklejenie linku niczego nie pobiera.
- [ ] (automatycznie + ręcznie) Ponowne wklejenie tego samego linku w tym samym formacie niczego nie pobiera. W innym formacie pobiera. Po ręcznym usunięciu pliku pobiera go znowu.
- [ ] (automatycznie) Nieudany utwór nie zatrzymuje albumu i widać przyczynę błędu.
- [ ] (ręcznie) „Sprawdź kompletność” pokazuje brakujące utwory, a „Odśwież metadane” poprawia tagi bez ponownego pobierania.
- [ ] (automatycznie) Zapytanie do API z obcym `Origin`, bez tokenu CSRF lub z obcym `Host` jest odrzucane.
- [ ] (ręcznie) Ciemny motyw, okładki jako kafelki, monochromatyczne ikonki w menu.

## Decyzje projektowe

Podjęte przed startem; przepisz je do sekcji „Decyzje projektowe” w `README.md`.

1. **yt-dlp tylko w procesach roboczych, także dla nazw.** Szablony i reguły nazw z yt-dlp liczy stały proces pomocniczy, bo proces serwera nie importuje yt-dlp (żeby aktualizacja działała bez restartu).
2. **Podgląd bez pełnej ekstrakcji wielu filmów.** Pełna ekstrakcja trwa kilka sekund na film, więc cel 2–3 s osiąga się przez ytmusicapi i płaską ekstrakcję; ponownie używany jest tylko wynik pełnej ekstrakcji pojedynczego filmu, gdy ma mniej niż 4 godziny.
3. **Klucz archiwum zawiera numer rozdziału**, bo album w jednym filmie to wiele utworów o tym samym ID.
4. **Wpis archiwum bez pliku na dysku liczy się jako niepobrany.**
5. **yt-dlp i yt-dlp-ejs aktualizowane parą**, a w kontenerze instalowane do `pylib/<wersja>` bez zależności; wybór nowszej pary z zapasowym powrotem do wersji z obrazu.
6. **`restart: always` zamiast `unless-stopped`**, bez `loginctl enable-linger` (start z sesją, nie przy starcie komputera).
7. **Wykrywanie Dockera bez roota** i ustawianie dla niego `PUID=0`, `PGID=0`, jak dla Podmana bez roota. Podman przez `sudo` nieobsługiwany.
8. **W kontenerze uvicorn nasłuchuje na `0.0.0.0`**, a port jest publikowany tylko na `127.0.0.1`; aplikacja zna port zewnętrzny do kontroli `Host`.
9. **„Otwórz folder” przez D-Bus `FileManager1`**, bo usługa systemd często nie ma zmiennych środowiska graficznego.
10. **ReplayGain liczony dokładnie:** album na sklejonym strumieniu, szczyt rzeczywisty, R128 w Q7.8 względem −23 LUFS, ReplayGain względem −18 LUFS.
11. **MusicBrainz: zwykle 2, najwyżej 4 zapytania na album**, bo wyniki wyszukiwania nie mają długości utworów; przy innej liczbie utworów kandydaci z tej samej grupy wydań.
12. **Deezer bez zapytań o pojedyncze utwory** (2–3 zapytania na album), bo ISRC nie jest już zapisywany.
13. **Bez tekstów piosenek i bez plików `.m3u8`**: aplikacja pobiera tylko muzykę i okładkę (decyzja użytkownika).
14. **mp3 tylko V0** (decyzja użytkownika).
15. **Sztywne struktury dla singli spoza albumu i playlist**; szablon dotyczy tylko albumów (decyzja użytkownika).
16. **Zestaw dziedziczy szablon globalny**, ale może mieć własny (decyzja użytkownika).
17. **Bez gotowego zestawu „Pojedynczy utwór”** (decyzja użytkownika).
18. **Folder tymczasowy zależny od nośnika:** na tym samym dysku co cel, a dla nośników wymiennych i FAT/exFAT/NTFS w folderze danych (decyzja użytkownika).
19. **Furtka na tokeny PO:** dokładnie jedna wtyczka z białej listy, domyślnie wyłączona, włączana przez `dlad pot on` (decyzja użytkownika).
20. **Tryb natywny budowany jako pierwszy**, kontener po działającej aplikacji (decyzja użytkownika).
21. **Hamulec kolejki** na 429 i prośbę o potwierdzenie, że nie jestem botem.
22. **„Pobieraj od razu” czeka na koniec zapytań do MusicBrainz**, bo dopiero wtedy wiadomo, czy dopasowanie jest pewne.
23. **Tylko podstawowe tagi** (tytuł, wykonawca, album, wykonawca albumu, numery i liczby utworów i płyt, rok, kompilacja) plus okładka i ReplayGain; nazwy plików i folderów z tych samych pól. Wszystkie źródła metadanych zostają, ale służą tylko do ustalenia tych pól (decyzja użytkownika).
24. **Identyfikatory MusicBrainz tylko w bazie aplikacji**, nie w tagach: wystarczą do duplikatów, kompletności i odświeżania.
25. **iTunes tylko jako źródło okładek**, bo gatunek nie jest już zapisywany.
26. **`cover.jpg` tylko w folderach albumów**, bo w `Single` i `Playlisty/<nazwa>` leżą utwory z różnych wydań.
27. **Podstawowa okładka przez serwer już w M**, bo podgląd w M2 musi pokazać okładkę, a przeglądarka nie łączy się z zewnętrznymi serwisami; siatka z wielu źródeł zostaje w P.

## Uwagi i ryzyka

- **Najbardziej kruche miejsca** to po kolei: zmiany po stronie YouTube (łagodzi je aktualizacja jednym kliknięciem, hamulec i furtka PO), ytmusicapi (nieoficjalne API; aktualizowane przez `dlad update`) i dopasowanie do MusicBrainz przy wydaniach z różną liczbą utworów (stąd kandydaci z grupy wydań).
- **Fixtures się starzeją.** Testy zostają offline, ale raz na jakiś czas warto uruchomić skrypty z `tests/record/` i sprawdzić, czy testy dalej przechodzą na świeżych danych. To najszybszy sposób, żeby zauważyć zmianę formatu odpowiedzi.
- **Przegląd bezpieczeństwa robi osobny agent**, który nie pisał kodu (zadanie T26 w `ZADANIA.md`), żeby kod nie oceniał sam siebie.
- **Zakres jest duży.** Jeśli po kamieniu M2 zabraknie czasu albo cierpliwości, M2 jest już używalną aplikacją; resztę można dokładać później w dowolnej kolejności w ramach P.

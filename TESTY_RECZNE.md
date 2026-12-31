# Testy ręczne

Lista kroków, których nie da się sprawdzić testami automatycznymi (prawdziwy YouTube, kontenery, czysty system, telefon). Każde kryterium „ręcznie” z `PROMPT.md` → „Gotowe, gdy” ma tu swoje kroki (tabela niżej). Sprawy sprawdzane automatycznie (kolumna „automatycznie”) nie są tu powtarzane, poza ich ręcznym uzupełnieniem.

Znaczniki przy sekcjach:

- **[sieć]**: potrzebny prawdziwy YouTube Music, Deezer lub MusicBrainz (kroki robisz w folderze próbnym, nigdy w swojej bibliotece);
- **[prawdziwy system]**: zmienia Twoje konto (usługa systemd, `~/.local/bin/dlad`), bo tak działa instalator;
- **[czysty system]**: najlepiej na świeżym Archu (maszyna wirtualna), bez wcześniejszej instalacji dlad;
- **[kontener]**: Docker z rootem, Docker bez roota albo Podman bez roota;
- **[urządzenie]**: potrzebny prawdziwy telefon albo inny komputer; podgląd w rozmiarze telefonu go nie zastąpi.

Kryteria z `PROMPT.md` → sekcje:

| Kryterium („ręcznie”) | Sekcja |
|---|---|
| `dlad install native`, `dlad up`, `doctor` na zielono | P1 |
| `dlad install container`, `dlad up` na czystym Archu, Docker i Podman bez roota | Tryb kontenerowy (T23) |
| Pliki należą do mojego użytkownika | P2 |
| `dlad folder add`, odmowa zapisu poza dozwolonymi folderami | P3 |
| Album: folder, nazwy, kolejność, tagi, okładka, album dwupłytowy | P4 |
| Teledysk daje oficjalne audio, podgląd pokazuje wersję | M2 krok 3 |
| Tagi tylko podstawowe, ReplayGain | M1 krok 3, P4 |
| Podgląd w 2–3 s (`bench_preview.py`) | P5 |
| „Pobieraj bez klikania” i „Do sprawdzenia” | M2 kroki 3–4, P6 |
| Zmiana ścieżki przed i po pobraniu | P7 |
| Okładki z kilku źródeł | P8 |
| SponsorBlock | P9 |
| Pobieranie na żywo, dodawanie linków w trakcie | P10 |
| Aktualizacja yt-dlp jednym kliknięciem | P11 |
| Link do kanału | P12 |
| Album w jednym filmie z rozdziałami | P13 |
| Ponowne wklejenie linku, inny format, usunięty plik | P14 |
| „Sprawdź kompletność”, „Odśwież metadane” | P15 |
| Jasny i ciemny motyw, kafelki okładek, ikonki | P16 |
| Tokeny PO (T24) | P17 |
| Telefon i dotyk | P18 |

## Przygotowanie: folder próbny

Testy na prawdziwej sieci rób w folderze tymczasowym, nie w swojej bibliotece.

```bash
export T=$(mktemp -d)
mkdir -p "$T/cfg/dlad" "$T/lib"
printf 'library = "%s/lib"\n' "$T" > "$T/cfg/dlad/config.toml"
export XDG_CONFIG_HOME=$T/cfg XDG_DATA_HOME=$T/data XDG_CACHE_HOME=$T/cache
```

Linki próbne: album OK Computer `https://music.youtube.com/browse/MPREb_yXhSI4FCUo6` (YT Music podaje w nim 3 teledyski zamiast audio), album Revival `https://music.youtube.com/browse/MPREb_4pL8gzRtw1p` (Deezer znajduje go dopiero zwykłym wyszukiwaniem), teledysk Paranoid Android `https://www.youtube.com/watch?v=fHiGbolFFGw`.

## M1: pobranie albumu z wiersza poleceń [sieć]

1. `.venv/bin/python -m app.cli download https://music.youtube.com/browse/MPREb_yXhSI4FCUo6`
   - Oczekiwane: na początku podsumowanie `Radiohead – OK Computer (1997)`, `Utwory: 12 z 12`, `musicbrainz: ok; dopasowanie: confident`, potem postęp utworów i `[gotowe]`, kod wyjścia 0, bez linii „Do sprawdzenia”.
2. `ls "$T/lib/Radiohead/OK Computer"`
   - Oczekiwane: `01 - Airbag.opus` … `12 - The Tourist.opus` i `cover.jpg`, nic więcej.
3. `ffprobe -v quiet -show_entries stream_tags -of compact "$T/lib/Radiohead/OK Computer/02 - Paranoid Android.opus"`
   - Oczekiwane: tylko TITLE, ARTIST, ALBUM, album_artist, track, TRACKTOTAL, DATE, R128_TRACK_GAIN, R128_ALBUM_GAIN i okładka.
4. Utwory 2, 6 i 10 to oficjalne audio, nie teledyski: w logu zadania (ścieżka na końcu wyniku) przy „Paranoid Android” nie ma `fHiGbolFFGw` (teledysk), tylko ID oficjalnego audio z kanału Radiohead (YT Music je zmienia: `Lt8AfIeJOxw`, w 2026-12 `DExBeFCx3mQ` „Remastered”; sprawdzisz `yt-dlp --print title <ID>`); głośność utworów podobna (R128_TRACK_GAIN w tym samym rzędzie).
5. Ponowne uruchomienie tej samej komendy kończy się komunikatem „Ten album jest już w bibliotece…” i kodem 2.
6. Link do kanału (np. `https://www.youtube.com/@radiohead`) daje „To link do kanału…” i kod 2; zły link daje komunikat po polsku i kod 2.

## M2: interfejs webowy [sieć]

Start: `.venv/bin/python -m uvicorn app.main:app --port 8765` (w powłoce z ustawionym folderem próbnym), w przeglądarce `http://localhost:8765`.

1. **Podgląd przyrostowy.** Ekran „Pobieranie”, wklej link Revival (albo wpisz i naciśnij Enter).
   - Oczekiwane: w 1–3 s karta z tytułem, wykonawcą i listą 19 utworów; pod okładką „Sprawdzam dane w …” znika, gdy źródła odpowiedzą; dochodzi okładka.
   - Utwory, które YT Music podaje jako teledysk (np. 01 Walk on Water), mają po „Wersje i nazwy plików” oznaczenie „Audio”.
2. **Pobierz.** Kliknij „Pobierz” i zostań na ekranie „Pobieranie”.
   - Oczekiwane: album znika z podglądu i przechodzi do „Pobiera się” z postępem i nazwą bieżącego utworu, zmienia się bez odświeżania; na końcu przechodzi do „Historii” z „19 / 19” i stanem „gotowe”.
   - Na dysku: `Eminem/Revival/01 - Walk on Water.opus` … `19 - Arose.opus` i `cover.jpg`; tagi jak w M1 krok 3.
3. **Teledysk i „Pobieraj bez klikania”.** Włącz „Pobieraj bez klikania”, wklej link teledysku Paranoid Android.
   - Oczekiwane (od decyzji 2026-12-11 w `docs/decyzje.md`): bez pytania karta pokazuje album z oficjalnym audio (np. „OK Computer OKNOTOK 1997 2017”, wykonawca „Radiohead”, nie „Playlista”), utwór z oznaczeniem „Audio”, pobieranie rusza samo (album przechodzi do „Pobiera się”).
   - Sprawa „Do sprawdzenia” z przyciskami „Użyj oficjalnego audio” / „Zostaw film” pojawia się tylko, gdy oficjalne audio nie mieści się w tolerancji długości; wtedy pobieranie nie rusza, dopóki sprawa jest otwarta.
4. **„Pobieraj bez klikania” bez spraw.** Przy włączonym przełączniku wklej link albumu, którego nie ma w bibliotece próbnej (np. OK Computer).
   - Oczekiwane: album trafia do kolejki bez żadnego kliknięcia, gdy dopasowanie jest pewne i nie ma spraw.
5. **Ustawienia.** Ekran Ustawienia: zmiana formatu domyślnego i szablonu zapisuje się po odświeżeniu strony.

Biblioteka, okładki, kanały, SponsorBlock i aktualizacje są w kolejnych sekcjach (P1–P18). Każdy krok z serwerem uruchamiaj w powłoce z ustawionym folderem próbnym i `DLAD_PORT`, jeśli port nie jest 8765 (inaczej serwer odrzuci zapytania błędem `bad_host`).

## P1. Instalacja natywna [prawdziwy system] [czysty system]

To jedyna sekcja, która zmienia Twoje konto: instaluje usługę `~/.config/systemd/user/dlad.service` i dowiązanie `~/.local/bin/dlad`. Przy pytaniu o bibliotekę wskaż folder próbny (np. `/tmp/dlad-lib`). Nie ustawiaj zmiennych z „Przygotowania”.

1. `./dlad install native` w sklonowanym folderze.
   - Oczekiwane: gdy brakuje pakietów, komunikat „Brakuje pakietów:” i polecenie `sudo pacman -S --needed …` do samodzielnego uruchomienia (skrypt sam nie woła `sudo`); po ich doinstalowaniu i ponownym uruchomieniu: pytanie o folder i adres e-mail, „Zapisano konfigurację”, instalacja zależności, „Gotowe.”.
2. `dlad doctor`
   - Oczekiwane: same linie `[OK]` (yt-dlp, yt-dlp-ejs, ytmusicapi, ffmpeg, Deno co najmniej 2.3.0, zapis w folderze danych i bibliotece) i „Wszystko w porządku.”, kod wyjścia 0 (`echo $?`).
3. `dlad up`
   - Oczekiwane: „dlad działa: http://127.0.0.1:8765/”, otwiera się przeglądarka z Biblioteką; `systemctl --user status dlad.service` pokazuje „active (running)”; `ss -ltnp | grep 8765` pokazuje nasłuch tylko na `127.0.0.1`.
4. `dlad logs` (przerwij Ctrl+C), potem `dlad down` i `dlad doctor`.
   - Oczekiwane: dziennik z uruchomienia uvicorn; po `dlad down` strona przestaje odpowiadać, a `doctor` pokazuje „usługa dlad.service: zatrzymana”.
5. `dlad autostart on`, wyloguj się i zaloguj ponownie.
   - Oczekiwane: strona działa bez `dlad up`. `dlad autostart off` i ponowne logowanie: nie działa.
6. `dlad uninstall`, odpowiedź „n”.
   - Oczekiwane: usługa i środowisko `venv` usunięte, dane, konfiguracja i muzyka zostają.

## P2. Właściciel plików [sieć] [kontener]

Powtórz po jednym pobraniu w każdym trybie: natywnie, Docker z rootem, Docker bez roota, Podman bez roota.

1. Pobierz krótki album (np. M1 krok 1 albo M2 krok 2).
2. `stat -c '%u:%g %U' "$T/lib/Radiohead/OK Computer/01 - Airbag.opus" "$T/lib/Radiohead/OK Computer" "$T/lib/Radiohead" "$T/lib/Radiohead/OK Computer/cover.jpg"` oraz `id -u; id -g`.
   - Oczekiwane: każdy plik i folder ma Twój `uid:gid` i nazwę Twojego użytkownika, nigdzie `0:0` ani `root`. Dotyczy też `dlad.sqlite3` i `logs/` w folderze danych.

## P3. Dodatkowe foldery [prawdziwy system]

Zrób po P1, na zainstalowanej aplikacji (`dlad folder` restartuje usługę).

1. `mkdir /tmp/dlad-usb && dlad folder add /tmp/dlad-usb`
   - Oczekiwane: „Dodano folder: /tmp/dlad-usb”, „Restartuję dlad.service…”; `dlad folder list` pokazuje bibliotekę i ten folder; w Ustawieniach część „Foldery” go wymienia.
2. Ekran „Pobieranie”, wklej link singla albo albumu; pod przyciskiem „Pobierz” wybór „Folder” ma teraz dwa miejsca. Wybierz `/tmp/dlad-usb` i pobierz.
   - Oczekiwane: pliki leżą w `/tmp/dlad-usb/Wykonawca/Album/`, w bibliotece ich nie ma.
3. `dlad folder add /nie/ma/takiego` oraz `dlad folder add /` (bez prawa zapisu dla Ciebie) 
   - Oczekiwane: komunikat „Folder nie istnieje” i „Brak prawa zapisu w folderze”, lista bez zmian.
4. Odmowa zapisu poza dozwolonymi folderami. W podglądzie → „Popraw” w polu „Folder” wpisz `../poza`, potem `/tmp/poza`.
   - Oczekiwane: komunikaty „Folder albumu nie może zawierać „..”.” i „Folder albumu musi być ścieżką względną (bez / na początku).”, pole się nie zapisuje; `ls /tmp/poza` mówi, że nie ma takiego folderu.
5. W Bibliotece na karcie albumu „Zmień folder”, wskaż folder spoza listy (np. wpisz `/tmp`).
   - Oczekiwane: odmowa „To nie jest dozwolony folder docelowy.”; pliki zostają na miejscu.
6. `dlad folder remove /tmp/dlad-usb`, `rmdir` (po przeniesieniu plików, jeśli były).
   - Oczekiwane: „Usunięto folder z listy… (pliki zostają na dysku)”; po odświeżeniu Ustawień folderu nie ma na liście.

## P4. Album: foldery, nazwy, tagi, okładka [sieć]

1. Album jednopłytowy: M1 kroki 1–3 (OK Computer).
   - Oczekiwane: `Radiohead/OK Computer/` z `01 - Airbag.opus` … `12 - The Tourist.opus` w kolejności z albumu i `cover.jpg`.
2. Okładka w plikach i w folderze: `identify "$T/lib/Radiohead/OK Computer/cover.jpg"` (albo `file …`), potem `ffprobe -v error -show_entries stream=codec_type,codec_name,width,height -of compact "$T/lib/Radiohead/OK Computer/01 - Airbag.opus"`.
   - Oczekiwane: `cover.jpg` jest kwadratowy (równa szerokość i wysokość, co najmniej 600 px), plik audio ma drugi strumień obrazu o tych samych proporcjach.
3. Tagi, nic ponad podstawowe: `ffprobe -v quiet -show_entries stream_tags:format_tags -of compact "…/01 - Airbag.opus"`.
   - Oczekiwane: tylko TITLE, ARTIST, ALBUM, album_artist, track, TRACKTOTAL, DATE (rok) oraz R128_TRACK_GAIN i R128_ALBUM_GAIN; brak GENRE, COMMENT, LYRICS, identyfikatorów MusicBrainz i innych. Nazwa pliku i folderu zgadza się z tagami (tytuł, numer, album, wykonawca albumu).
4. Album dwupłytowy: wklej link dowolnego dwupłytowego albumu z YouTube Music (np. wydanie „deluxe” albumu, który masz; link wybierz sam, bo wydania się zmieniają).
   - Oczekiwane: pliki `1-01 - …`, `1-02 - …` … `2-01 - …`, w jednym folderze albumu, a numer i liczba płyt (2) zapisane w tagach (`ffprobe` jak w kroku 3).
5. Utwór z gościem (np. album Revival, utwór „Walk on Water” z Beyoncé): plik leży w folderze wykonawcy albumu (`Eminem/Revival/`), a nie w osobnym folderze „Eminem feat. …”.

## P5. Czas podglądu [sieć]

Skrypt mierzy trzy momenty (podstawowy podgląd, okładka, pełny podgląd) na trzech prawdziwych linkach w folderze tymczasowym.

1. `.venv/bin/python -m tests.record.bench_preview --repeat 2`
   - Oczekiwane: dla każdego linku dwa przebiegi („cold cache”, potem „warm cache”); „basic” co najwyżej 3 s (cel 2–3 s), „full” co najwyżej 10 s, przy każdym przebiegu „OK”, na końcu „6 of 6 runs within the targets.”, kod wyjścia 0. Przebieg z zimną pamięcią jest wolniejszy od drugiego. Link teledysku (YouTube) wymaga pełnej ekstrakcji, więc jego „basic” bywa dłuższy; zapisz wynik, jeśli przekracza 3 s.
   - Wynik zależy od łącza i obciążenia serwisów; wolniejszy przebieg powtórz po chwili, zanim uznasz, że cel nie jest osiągnięty.
2. W przeglądarce: wklej link albumu (np. Revival) i zmierz stoperem czas do pojawienia się listy utworów, potem do zniknięcia „Sprawdzam dane w …”.
   - Oczekiwane: lista utworów po 2–3 s, przycisk „Pobierz” aktywny od razu, dane z Deezera i MusicBrainz dochodzą później („Sprawdzam dane w …”) bez przesuwania widoku ani blokowania klików. Interfejs (puste „Pobieranie”) jest gotowy w mniej niż 1 s od wejścia na adres.
3. Kliknij „Pobierz” przed końcem MusicBrainz.
   - Oczekiwane: pobieranie rusza od razu; tagi i nazwy plików są ustalone po zebraniu metadanych (pliki trafiają na miejsce z poprawnymi nazwami).

## P6. „Pobieraj bez klikania” i „Do sprawdzenia” [sieć]

Przed testem ustaw w przeglądarce `localStorage.setItem('dlad.downloadImmediately','1')` i odśwież (przełącznik pod polem na link bywa wyłączony po kliknięciu).

1. Wklej link albumu z pewnym dopasowaniem (np. OK Computer, którego nie ma w bibliotece próbnej).
   - Oczekiwane: gdy źródła odpowiedzą, album trafia do „Pobiera się” bez żadnego kliknięcia.
2. Wklej link albumu z niepewnym dopasowaniem (mało znany album, wydanie z inną liczbą utworów niż w MusicBrainz, album z Deezera pod innym wykonawcą; link wybierz sam).
   - Oczekiwane: karta z panelem „Do sprawdzenia” (np. „Niepewne dopasowanie”) i przyciskami rozwiązań („Użyj MusicBrainz”, „Zostaw z YouTube Music”, „Wybierz ręcznie”); pobieranie nie rusza samo. Po rozstrzygnięciu wszystkich spraw rusza samo.
3. W Bibliotece (po pobraniu) album z błędnymi utworami albo niepewnym dopasowaniem ma plakietkę „Do sprawdzenia”, a filtr „Do sprawdzenia” go pokazuje.

## P7. Zmiana ścieżki przed pobraniem i po nim [sieć]

1. Przed pobraniem, „Pobieranie” → podgląd → „Popraw”: zmień „Folder” (np. na `Test/Album próbny`) i nazwę jednego utworu.
   - Oczekiwane: lista nazw pod spodem przelicza się od razu; po pobraniu pliki leżą dokładnie pod tymi ścieżkami. Ikona „Przywróć automatyczny folder” przy polu wraca do automatycznej.
2. Przed pobraniem zmień szablon w Ustawieniach (np. „Z rokiem”; potem „Z kafelków”: przeciągnij kafelek myszą i przesuń strzałkami ←/→).
   - Oczekiwane: podgląd nazw w Ustawieniach pokazuje przykład, nazwy w podglądzie pobierania się zmieniają, ostrzeżenia pod szablonem (np. brak tytułu) nie blokują zapisu.
3. Po pobraniu: Biblioteka → karta albumu → „Zmień folder” → wpisz ścieżkę względem biblioteki (np. `Radiohead/Amnesiac`) → „Przenieś”.
   - Oczekiwane: pliki i `cover.jpg` są pod nową ścieżką (sprawdź `ls`), album w Bibliotece wskazuje nową; pliki grają się dalej.

## P8. Okładki z kilku źródeł [sieć]

1. Ekran „Pobieranie”, album (np. OK Computer) → „Popraw” → „Okładka”.
   - Oczekiwane: kafelki z Cover Art Archive, iTunes, Deezer, YouTube Music z rozdzielczością pod spodem; kliknięcie kafelka pokazuje okładkę w pełnym rozmiarze z przyciskiem „Użyj tej okładki”; można dodać własną okładkę (adres albo plik).
2. Wybierz inną niż domyślna i pobierz.
   - Oczekiwane: `cover.jpg` w folderze i okładka w plikach to wybrana (wyciągnij z pliku: `ffmpeg -v error -i "<plik>.opus" -an -frames:v 1 "$T/okl.jpg"` i obejrzyj).
3. W Ustawieniach zmień kolejność źródeł okładek i wklej nowy link do innego albumu.
   - Oczekiwane: domyślnie wybrana jest pierwsza okładka co najmniej 600×600 według nowej kolejności.
4. Po pobraniu: Biblioteka → karta albumu → „Zmień okładkę” → wybierz inną → zatwierdź.
   - Oczekiwane: „Okładka zmieniona.”, nowy `cover.jpg` i okładka osadzona we **wszystkich** utworach albumu (sprawdź dwa pliki jak w kroku 2), kafelek w siatce ma nową miniaturę.

## P9. SponsorBlock [sieć]

Potrzebny film z fragmentami bez muzyki oznaczonymi w bazie SponsorBlock (np. teledysk z dialogiem albo intro; sprawdzisz to w rozszerzeniu SponsorBlock w przeglądarce). Link wybierz sam.

1. Ekran „Pobieranie”, wklej link filmu, który **nie** ma oficjalnego audio na albumie (albo w „Do sprawdzenia” wybierz „Zostaw film”).
   - Oczekiwane: sekcja SponsorBlock z przełącznikiem i komunikatem „Zostanie wyciętych N s.”. Wyłączenie zmienia komunikat na „Po włączeniu zostałoby wyciętych…”.
2. Pobierz z włączonym SponsorBlockiem.
   - Oczekiwane: plik jest krótszy od filmu o około N s (`ffprobe -v error -show_entries format=duration -of csv=p=0 plik`), fragmentów bez muzyki nie słychać.
3. Wklej link tego samego utworu z oficjalnym audio z albumu (link albumu).
   - Oczekiwane: sekcji SponsorBlock nie ma, a pobrany plik ma długość oficjalnego audio (nic nie wycięto).
4. Ustawienia → grupa „Pobieranie” → „SponsorBlock”: kategorie domyślnie włączone: wszystkie wymienione w `docs/decyzje.md` (2026-12-13); wyłącz kilka, zapisz, odśwież stronę.
   - Oczekiwane: wybór się zapisał i obowiązuje w następnym podglądzie.

## P10. Pobieranie na żywo [sieć]

1. Wklej dwa różne albumy po kolei, drugi dodaj, gdy pierwszy już się pobiera.
   - Oczekiwane: po „Pobierz” album znika z podglądu; pierwszy jest w „Pobiera się”, drugi w „Następne w kolejce” i przechodzi wyżej po zakończeniu pierwszego (domyślnie 1 album naraz); postęp i nazwa bieżącego utworu zmieniają się bez odświeżania strony; okładka i liczba zadań stoją przy „Pobieranie” w nagłówku na każdym ekranie, a gdy nic się nie pobiera, znikają.
2. Otwórz „Pobieranie” w drugiej karcie przeglądarki.
   - Oczekiwane: obie karty pokazują ten sam postęp na żywo.
3. Po zakończeniu albumu przy zgodzie na powiadomienia (pytanie pojawia się przy pierwszym pobraniu; na Androidzie aplikacja nie pyta i pokazuje tylko dymek w aplikacji), z kartą aplikacji w tle.
   - Oczekiwane: systemowe powiadomienie „Pobrano album”; po wejściu na kartę w aplikacji przyciski „W bibliotece” i „Otwórz folder”.
4. Anuluj jedno zadanie w trakcie pobierania; zamknij kartę i otwórz ponownie.
   - Oczekiwane: zadanie ma stan „anulowane”; nieudany utwór (np. wyłącz sieć na chwilę) nie zatrzymuje reszty albumu, a przyczynę widać przy utworze, „Ponów” na ekranie „Pobieranie” go ponawia.

## P11. Aktualizacja yt-dlp jednym kliknięciem [sieć]

Aktualizacja w trybie natywnym instaluje yt-dlp do środowiska, w którym działa serwer, więc **nie rób tego na `.venv` projektu**: użyj osobnego środowiska.

1. `python -m venv "$T/venv"`, potem `"$T/venv/bin/pip" install fastapi python-multipart uvicorn httpx mutagen Pillow ytmusicapi 'yt-dlp[default,secretstorage]'` i `"$T/venv/bin/pip" install 'yt-dlp[default,secretstorage]==<starsza wersja>'` (listę wersji pokaże `pip index versions yt-dlp`; weź wydanie sprzed kilku miesięcy; ejs dopasuje pip).
2. Z folderu repozytorium (powłoka z folderem próbnym i `DLAD_PORT=8765`): `"$T/venv/bin/python" -m uvicorn app.main:app --port 8765`, otwórz `http://127.0.0.1:8765`.
   - Oczekiwane: po ok. 30 s od startu (pierwsze sprawdzenie PyPI) nad ekranami komunikat o nowej wersji yt-dlp z przyciskiem „Aktualizuj”; wersje pokazane jako data (np. „2026-12-06”). Ustawienia → „Aktualizacja yt-dlp”: zainstalowana i najnowsza, „Sprawdź teraz” działa.
3. Kliknij „Aktualizuj”.
   - Oczekiwane: „Aktualizuję yt-dlp…”, potem powiadomienie „Zaktualizowano yt-dlp.”, komunikat znika, a „Narzędzia i instalacja” w Ustawieniach pokazuje nową wersję. Bez restartu serwera.
4. Pobierz krótki album.
   - Oczekiwane: zadanie kończy się „gotowe”, a „Narzędzia i instalacja” nadal pokazuje nową wersję.
5. Tryb kontenerowy: wiersz „Aktualizacja yt-dlp” pisze „z obrazu” lub „zaktualizowany w aplikacji”; po „Aktualizuj” w `~/.local/share/dlad/pylib/` jest jeden folder z numerem wersji; po `dlad update` nowsza para (z obrazu) ma pierwszeństwo.

## P12. Link do kanału [sieć]

1. Wklej `https://www.youtube.com/@radiohead`.
   - Oczekiwane: panel „Kanał” z kafelkami albumów i singli (okładka, tytuł), filtry „Wszystko”, „Albumy”, „Single” (i „Wydania”, gdy kanał ma inne rodzaje), przycisk „Zaznacz widoczne”; pobieranie nie rusza.
2. Zaznacz dwa albumy i kliknij „Otwórz podgląd (2)”.
   - Oczekiwane: otwiera się podgląd pierwszego, a nad nim rząd miniatur; kliknięcie miniatury przełącza na drugi, każdy ma własny przycisk „Pobierz”.
3. Wklej link do nieistniejącego kanału (np. `https://www.youtube.com/@portishead`).
   - Oczekiwane: „Nie znaleziono kanału. Sprawdź link.”

## P13. Album w jednym filmie z rozdziałami [sieć]

Potrzebny film z całym albumem i listą rozdziałów (co najmniej 3 rozdziały, film co najmniej 6 min, średnio 60 s na rozdział). Link wybierz sam.

1. Wklej link filmu.
   - Oczekiwane: podgląd „Album w jednym filmie: N rozdziałów, każdy jako osobny utwór”, lista utworów z tytułami rozdziałów (bez numerów „01.”), wykonawca i album z tytułu filmu.
2. Pobierz.
   - Oczekiwane: N plików `01 - …`, `02 - …` w folderze albumu, każdy z własnym tytułem i długością rozdziału (`ffprobe`), bez ponownego kodowania opus/m4a; film pobrał się raz.
3. Wklej ten sam link ponownie.
   - Oczekiwane: żaden utwór nie pobierze się drugi raz: podgląd ostrzega „Ten album jest już w bibliotece” albo utwory są oznaczone jako już pobrane; nie powstaje nowe zadanie z plikami.

## P14. Archiwum pobranych [sieć]

1. Pobierz singiel w opusie. Wklej ten sam link i pobierz ponownie w opusie.
   - Oczekiwane: utwór oznaczony jako już pobrany, zadanie niczego nie pobiera ani nie nadpisuje (data pliku bez zmian).
2. Zmień format w podglądzie na mp3 i pobierz.
   - Oczekiwane: powstaje plik `.mp3` (V0) obok `.opus`; w Bibliotece jeden wpis albumu z listą formatów.
3. Usuń plik ręcznie (`rm`), wklej link jeszcze raz i pobierz w tym samym formacie.
   - Oczekiwane: utwór liczy się jako niepobrany (w logu zapis o wpisie bez pliku) i pobiera się znowu.
4. Pobierz album, którego singiel masz już w bibliotece (np. singiel Paranoid Android, potem OK Computer).
   - Oczekiwane: utwór nie pobiera się drugi raz, ale plik pojawia się w folderze albumu (kopia z dysku z numerem i tagami albumu).

## P15. Kompletność i odświeżanie metadanych [sieć]

1. Biblioteka → album pobrany w P4 → usuń jeden plik utworu z dysku (`rm`) → „Sprawdź kompletność”.
   - Oczekiwane: lista brakujących utworów („1 brakujący utwór”) z przyciskiem „Dobierz brakujące”.
2. „Dobierz brakujące”.
   - Oczekiwane: „Pobieranie” z podglądem tego albumu, zaznaczony tylko brakujący utwór (komunikat „Zaznaczono …”), bez ostrzeżenia, że album jest w bibliotece; po pobraniu album jest kompletny, a „Sprawdź kompletność” nic nie zgłasza.
3. Zepsuj tag: `ffmpeg -i "<plik>.opus" -c copy -metadata title="Zly tytul" "$T/zly.opus"` i podmień nim oryginał (`mv "$T/zly.opus" "<plik>.opus"`; sprawdź ścieżkę!). Biblioteka → „Odśwież metadane”.
   - Oczekiwane: lista różnic (tag i/lub nazwa pliku) z przyciskiem „Zastosuj zmiany”; po zatwierdzeniu „Tagi i nazwy plików poprawione.”, tytuł wrócił, plik nie został pobrany ponownie (data utworzenia audio i rozmiar bez zmian; na ekranie „Pobieranie” brak nowego zadania). Gdy MusicBrainz odpowiada ponad 5 s, spinner pokazuje „MusicBrainz odpowiada wolno, czekam…”.

## P16. Wygląd [sieć]

Przejrzyj ekrany Biblioteka, Pobieranie, Ustawienia w oknie komputera.

- Oczekiwane: wszystkie ekrany w jasnym i w ciemnym motywie (Ustawienia → „Motyw”; „Automatycznie” idzie za systemem), bez białego błysku przy wczytywaniu ciemnego, okładki jako kafelki (Biblioteka, wybór okładek, kanał), ikonki w menu i przyciskach jednokolorowe, spójne odstępy; na ekranie nie ma poziomego paska przewijania (`document.documentElement.scrollWidth` równa szerokości okna).

## P17. Tokeny PO (T24) [sieć] [kontener]

Funkcja jest domyślnie wyłączona. Żadnego z kroków nie wykonuj na swojej bibliotece. Natywnie potrzebne są `git` i Deno.

Natywnie ([prawdziwy system]: dopisuje usługę `dlad-pot.service`):

1. `dlad pot status`
   - Oczekiwane: „Tokeny PO: wyłączone”, „wtyczka bgutil-ytdlp-pot-provider: nie zainstalowana”, podpowiedź „Włączanie: dlad pot on”. W Ustawieniach wiersz „Tokeny PO” pokazuje „wyłączone”, a po otwarciu polecenie z przyciskiem kopiowania.
2. `dlad pot on` (z `git` i Deno).
   - Oczekiwane: „Instaluję wtyczkę … 2.0.2…”, „Pobieram serwer tokenów 2.0.2 (git)…”, „Tokeny PO włączone.” i zdanie o własnej odpowiedzialności. Przy brakującym `git` komunikat „Brak programu git”, przy brakującym Deno „Nie znaleziono Deno”; usługa się wtedy nie włącza.
3. `dlad pot status`, `systemctl --user status dlad-pot.service`, `ss -ltnp | grep 4416`.
   - Oczekiwane: włączone, serwer „działa”, nasłuch tylko na `127.0.0.1:4416`; usługa startuje i staje razem z `dlad.service` (`dlad down` zatrzymuje obie). Ustawienia: „Włączone”.
4. Pobierz krótki album.
   - Oczekiwane: pobranie działa; w logu zadania nie ma błędu ładowania wtyczki. `dlad logs` nie pokazuje cookies ani pełnych adresów strumieni. Jeśli yt-dlp wypisuje szczegóły (`-v`), widać w nich dostawcę tokenów (`[pot:bgutil:http]`); jego brak przy działającym pobieraniu oznacza tylko, że YouTube tokenu nie zażądał.
5. `dlad pot off`, potem `dlad pot status`.
   - Oczekiwane: „wyłączone”, serwer zatrzymany, pliki wtyczki w `~/.local/share/dlad/pot` zostają, ale Ustawienia pokazują „Wyłączone”.
6. Z włączoną funkcją: `dlad update`.
   - Oczekiwane: przypięta wtyczka i serwer zostają (status „włączone”).

Docker i Podman (osobno dla każdego silnika; `DLAD_ENGINE=docker|podman`):

1. `dlad install container`, `dlad up`, potem `dlad pot on`.
   - Oczekiwane: wtyczka instaluje się w kontenerze aplikacji, uruchamia się drugi kontener `dlad-pot` z obrazu `…:2.0.2-deno` (`docker ps` albo `podman ps`), „Tokeny PO włączone.”. `git` na komputerze niepotrzebny.
2. `docker port dlad-pot` (albo `podman port dlad-pot`) i `ss -ltnp | grep 4416`.
   - Oczekiwane: żadnego opublikowanego portu 4416 na komputerze.
3. `dlad pot status`, potem pobierz krótki album.
   - Oczekiwane: serwer „działa”, pobranie kończy się „gotowe”. YouTube zwykle nie żąda tokenu, więc cisza w logu serwera jest w porządku; jeśli aplikacja nie łączy się z serwerem, w `dlad pot status` pojawi się powód.
4. `dlad pot off`.
   - Oczekiwane: kontener `dlad-pot` usunięty, aplikacja dalej działa, status „wyłączone”.
5. `dlad uninstall` z włączoną funkcją.
   - Oczekiwane: kontener `dlad-pot` i jego obraz zniknęły razem z aplikacją.

## P18. Telefon i dotyk [urządzenie]

Podgląd w rozmiarze telefonu (tryb mobilny przeglądarki) sprawdź najpierw sam; tu zostaje to, czego on nie udaje. Serwer słucha tylko na `127.0.0.1`, więc z telefonu otworzysz go wyłącznie przez tunel portu (np. w Termuksie `ssh -L 8765:127.0.0.1:8765 użytkownik@komputer`, potem `http://127.0.0.1:8765` w przeglądarce telefonu); zwykły adres komputera w sieci serwer odrzuci.

1. Nagłówek: „dlad” (Biblioteka), „Pobieranie” (z okładką i liczbą, gdy coś się pobiera) i Ustawienia są zawsze widoczne u góry; „wstecz” Androida cofa o jeden widok (z „Popraw” do podglądu, z albumu do tego samego miejsca Biblioteki).
2. Szablon „Z kafelków” w Ustawieniach: przeciągnij kafelek palcem z palety w wybrane miejsce szablonu i przestaw kafelek w szablonie.
   - Oczekiwane: przesunięcie zaczęte na kafelku przeciąga go zamiast przewijać stronę; myszą na komputerze to samo. Wąski kafelek („/”, „␣”) da się chwycić także za ✕; samo stuknięcie w ✕ go usuwa.
3. Powiadomienie o końcu albumu przy fokusie z klawiatury: gdy dymek „Pobrano album” jest widoczny, a fokus wejdzie do niego klawiszem Tab, dymek nie znika w trakcie czytania.
4. Wycinanie SponsorBlock (P9) na prawdziwym pliku odtwarzanym na telefonie albo w aucie: bez trzasków na styku, bez fragmentów bez muzyki.
5. Przewijanie siatki Biblioteki (kilkaset albumów) palcem: kafelki doładowują się płynnie.

## Tryb kontenerowy (T23) [kontener] [czysty system]

Wykonaj osobno dla trzech silników: Docker z rootem (użytkownik w grupie `docker`), Docker bez roota (`dockerd-rootless-setuptool.sh install`) i Podman bez roota (z `podman-compose` albo `docker-compose`; przy `docker-compose` najpierw `systemctl --user start podman.socket`). Wybór silnika, gdy są oba: `DLAD_ENGINE=docker|podman dlad install container`. Użyj folderu próbnego (XDG jak w „Przygotowanie”) i portu innego niż natywny, np. dopisz `port = 8766` do `config.toml`.

1. `dlad install container`, Enter przy pytaniach.
   - Oczekiwane: komunikat z silnikiem (i „bez roota” dla Dockera bez roota i Podmana), obraz się buduje, na końcu „Gotowe.”. `sudo dlad install container` z Podmanem kończy się komunikatem „nie jest obsługiwany”.
2. `dlad doctor`
   - Oczekiwane: wszystko `[OK]`, Deno co najmniej 2.3.0, wersje yt-dlp, yt-dlp-ejs, ytmusicapi i ffmpeg z obrazu.
3. `dlad up`, potem pobierz krótki singiel w przeglądarce.
   - Oczekiwane: strona pod `http://127.0.0.1:<port>/` działa; `ss -ltnp | grep <port>` pokazuje nasłuch tylko na `127.0.0.1`; `ls -ln` pliku w bibliotece pokazuje Twój uid i gid (we wszystkich trzech silnikach); w Bibliotece jest „Kopiuj ścieżkę” zamiast „Otwórz folder”, a ścieżka jest prawdziwą ścieżką na hoście.
4. `docker inspect dlad` (albo `podman inspect dlad`).
   - Oczekiwane: `ReadonlyRootfs: true`, `CapDrop` z wszystkimi uprawnieniami, `no-new-privileges` w `SecurityOpt`, montowania tylko folderu danych, konfiguracji (tylko do odczytu) i biblioteki, każde pod tą samą ścieżką co na hoście.
5. `mkdir /tmp/dlad-usb && dlad folder add /tmp/dlad-usb` przy działającym kontenerze.
   - Oczekiwane: kontener startuje ponownie, folder widać w `inspect` pod tą samą ścieżką, w Ustawieniach można go wybrać jako cel. Po `rmdir /tmp/dlad-usb` i `dlad up` jest ostrzeżenie „odłączony?”, a kontener i tak startuje.
6. `dlad autostart on`, wyloguj się i zaloguj ponownie.
   - Oczekiwane: kontener działa bez `dlad up`. Docker: gdy `docker.service` nie startuje sam, skrypt pokazuje polecenie `systemctl enable`, nie uruchamia go. Podman: `systemctl --user is-enabled podman-restart.service` daje `enabled`. Po `dlad down` i ponownym logowaniu kontener nie wstaje.
7. `dlad update`
   - Oczekiwane: obraz budowany od nowa (bez pamięci podręcznej), działający kontener startuje na nowym obrazie; `dlad doctor` pokazuje najnowszy yt-dlp.
8. `dlad uninstall`, odpowiedź „n”.
   - Oczekiwane: kontener i obraz usunięte, dane i konfiguracja zostają, muzyka nietknięta.

## Windows przez WSL2 [kontener] [urządzenie]

Instrukcja i tabela wyników dla osoby z Windowsem: `docs/test-windows.md`. Przed wysłaniem wypchnij `main`, bo tester pobiera kod z GitHuba. Opis dla Windows trafia do README dopiero po udanym teście.

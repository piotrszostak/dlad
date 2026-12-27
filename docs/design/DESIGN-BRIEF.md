# Brief: nowy wygląd aplikacji dlad

Zaprojektuj 3 wyraźnie różne kierunki wyglądu istniejącej aplikacji. Nie masz jej kodu ani działającej wersji: wszystko, co musisz wiedzieć, jest w tym dokumencie i na załączonych zrzutach. Zrzuty pokazują, **co** aplikacja robi, a nie jak ma wyglądać. Obecnych kolorów, układu i komponentów nie musisz zachowywać.

## 1. Produkt

dlad pobiera muzykę z YouTube Music i YouTube do własnej biblioteki plików na dysku, z porządnymi tagami, nazwami i okładkami. Działa lokalnie: mały serwer na komputerze właściciela i ekran w przeglądarce, otwierany z komputera i z telefonu. Używa jej jedna osoba, bez kont i logowania. To kolekcjoner, któremu zależy na porządku: właściwe wydanie, pełny album, ładna okładka.

Główna ścieżka: wklejam link → widzę album z okładką i listą utworów → klikam „Pobierz” (albo dzieje się to samo) → album ląduje w bibliotece. Aplikacja pyta o coś tylko wtedy, gdy sama nie jest pewna.

## 2. Słowa właściciela

O tym, co drażni w obecnym wyglądzie (wybrane z listy odpowiedzi):

> „Nic, chcę świeżości”
>
> „Niewygodnie na telefonie”

O nastroju nowego wyglądu:

> „Zostaw projektantowi”

Czyli: aplikacja działa i nie ma w niej jednego wielkiego błędu do naprawienia. Potrzebne są nowe spojrzenie i wygoda na telefonie. Nastrój wybierasz sam, osobny dla każdego kierunku.

## 3. Spis funkcji

To jest umowa. Każda funkcja **[główna]** i **[dodatkowa]** musi mieć swoje miejsce w każdym kierunku. Tylko te z oznaczeniem **[do dyskusji]** wolno Ci schować, połączyć albo zaproponować do usunięcia; zawsze powiedz o tym wprost, decyduje właściciel.

### Cała aplikacja

- [główna] Cztery miejsca: Pobierz, Kolejka, Biblioteka, Ustawienia.
- [główna] Liczba zadań w toku widoczna z każdego ekranu.
- [dodatkowa] Komunikat na każdym ekranie, że jest nowa wersja yt-dlp (silnika pobierania): wersja nowa i obecna, „Aktualizuj”, ukrycie do następnej wersji, stan „Aktualizuję…”, błąd z „Spróbuj ponownie”.
- [dodatkowa] Krótkie powiadomienia o wyniku działania, czasem z przyciskami (np. „Pobrano album” → „Biblioteka”, „Otwórz folder”). Znikają same, a najechanie albo fokus wstrzymuje odliczanie.
- [dodatkowa] Wyjaśnienia trudniejszych opcji, dostępne na żądanie (dziś pod „i”).
- [do dyskusji] Na telefonie menu jest za przyciskiem ☰.

### Pobierz

- [główna] Pole na link; kilka linków naraz, każdy w osobnej linii. Podgląd rusza zaraz po wklejeniu albo po Enterze, bez przycisku.
- [główna] Podgląd albumu: okładka, tytuł, wykonawca, rok, lista utworów z numerem, tytułem i czasem.
- [główna] „Pobierz” i liczba zaznaczonych utworów („10 z 12 utworów”). Po kliknięciu stan „W kolejce” i droga do Kolejki; ekran się nie blokuje, można wklejać dalej.
- [główna] „Do sprawdzenia”: sprawy, których aplikacja nie rozstrzygnie sama, każda z gotowymi odpowiedziami. Widoczne tylko, gdy są (rodzaje niżej).
- [główna] Wybór utworów: pojedynczo, wszystkie, zakres z klawiszem Shift.
- [dodatkowa] Kilka podglądów naraz na liście, jeden aktywny (opcje dotyczą aktywnego); usunięcie podglądu z listy.
- [dodatkowa] Poprawianie tytułu, wykonawcy i roku przez kliknięcie w tekst.
- [dodatkowa] Format: opus, m4a albo mp3.
- [dodatkowa] Folder docelowy, tylko gdy jest ich więcej niż jeden.
- [dodatkowa] Przełącznik „Pobieraj bez klikania”: album sam trafia do kolejki, chyba że coś czeka na decyzję.
- [dodatkowa] Wersja każdego utworu: oficjalne audio, film albo rozdział filmu; przełączenie na drugą wersję, gdy istnieje.
- [dodatkowa] Docelowa nazwa pliku przy utworze i ostrzeżenia przy niej („plik już istnieje”).
- [dodatkowa] Wykonawca przy utworze, gdy jest inny niż wykonawca albumu.
- [dodatkowa] Okładka w pełnym rozmiarze po kliknięciu.
- [dodatkowa] Zmiana okładki: propozycje z kilku źródeł z nazwą źródła i rozdzielczością, wklejenie adresu obrazka, wgranie własnego pliku.
- [dodatkowa] Zmiana folderu albumu z podpowiedziami istniejących folderów i powrotem do automatycznego.
- [dodatkowa] Zmiana nazwy każdego pliku i powrót do automatycznej.
- [dodatkowa] SponsorBlock (wycinanie reklam i gadania z filmów): przełącznik, ile zostanie wycięte i z których utworów. Tylko gdy źródłem dźwięku jest film.
- [dodatkowa] Album w jednym długim filmie, dzielony na utwory według rozdziałów, z krótkim wyjaśnieniem.
- [dodatkowa] Link do kanału wykonawcy: siatka albumów i singli z rokiem, filtr rodzaju, „Zaznacz widoczne”, otwarcie podglądu zaznaczonych.
- [do dyskusji] Plakietki źródeł danych (YouTube Music, Deezer, MusicBrainz, YouTube) ze stanem: trwa, gotowe, brak wyników, błąd.
- [do dyskusji] Tabela porównująca album, wykonawcę, rok, liczbę utworów i płyt we wszystkich źródłach; różnice wyróżnione.
- [do dyskusji] Plakietka rodzaju (Album, Playlista, Film) i legenda ikon wersji.

Rodzaje spraw „Do sprawdzenia” i ich odpowiedzi:

| Sprawa | Odpowiedzi |
|---|---|
| Niepewne, czy znalezione oficjalne audio to ten sam utwór | Użyj oficjalnego audio · Zostaw film |
| Niepewne dopasowanie wydania w MusicBrainz | lista wydań · zostaw dane z innego źródła · Wybierz ręcznie |
| Źródła podają różny tytuł, wykonawcę albo rok | po jednej odpowiedzi na źródło |
| Deezer wskazuje innego wykonawcę | Użyj z Deezera · Pomiń Deezera |
| Pliki już istnieją (3) | Pomiń · Nadpisz · Dodaj numer |
| Album jest już w bibliotece | Pobierz mimo to · Anuluj |
| Okładka mniejsza niż 600×600 albo jej brak | Zostaw tę okładkę · Wybierz inną · Pobierz bez okładki |

### Kolejka

- [główna] Zadania „W toku” i „Gotowe i błędy”: okładka, tytuł, wykonawca, format, stan (w kolejce, pobieranie, przetwarzanie, tagowanie, gotowe, błąd, anulowane), postęp „1 / 10”. Zmienia się na żywo.
- [główna] Anulowanie zadania w toku; ponowienie nieudanego albo anulowanego.
- [główna] Zrozumiały powód błędu.
- [dodatkowa] Bieżący utwór, etap i prędkość.
- [dodatkowa] Z gotowego zadania: „W bibliotece” i „Otwórz folder”.
- [dodatkowa] Lista utworów, które się nie udały, z powodem każdego.
- [dodatkowa] Przerwa wymuszona przez YouTube: powód, odliczanie, „Wznów teraz”.
- [dodatkowa] Ponowienie wszystkich nieudanych; wyczyszczenie gotowych; wyczyszczenie błędów.
- [dodatkowa] Uwaga „Do sprawdzenia” z powodem przy gotowym zadaniu.
- [do dyskusji] Log techniczny zadania.
- [do dyskusji] Przycisk „Start”, widoczny tylko przy wyłączonym automatycznym starcie (rzadkie, stare ustawienie).

### Biblioteka

- [główna] Kolekcja albumów z okładkami: tytuł, wykonawca. Doczytuje się przy przewijaniu; może mieć setki pozycji.
- [główna] Szukanie po wykonawcy, albumie i folderze.
- [główna] Karta albumu: okładka, wykonawca, tytuł, rok, liczba plików, format, data, lista utworów z czasem.
- [dodatkowa] Odsłuch w przeglądarce, całość albo wybrany utwór; po końcu utworu gra następny.
- [dodatkowa] Filtr „Do sprawdzenia” z liczbą, oznaczenie na albumie i powody na karcie.
- [dodatkowa] Otwórz folder. Gdy aplikacja działa w kontenerze, zamiast tego „Kopiuj ścieżkę”.
- [dodatkowa] Zmień okładkę (jak na ekranie Pobierz).
- [dodatkowa] Zmień folder: ścieżka, podpowiedzi, folder docelowy, gdy jest ich kilka.
- [dodatkowa] Odśwież metadane: lista zmian „było → będzie” przed zastosowaniem.
- [dodatkowa] Sprawdź kompletność: „Masz 3 z 12 utworów”, lista brakujących, „Dobierz brakujące”.
- [dodatkowa] Pobierz ponownie.
- [dodatkowa] Usuń z archiwum, z potwierdzeniem. Pliki zostają, aplikacja zapomina tylko, że je pobrała.
- [dodatkowa] Wybór formatu listy utworów, gdy album jest w kilku formatach; oznaczenie pliku, którego nie ma na dysku.
- [dodatkowa] Historia pobrań: szukanie, stan, ponowienie.
- [dodatkowa] Skanowanie folderów w poszukiwaniu nowych i usuniętych plików, z postępem.
- [do dyskusji] Data dodania i format na każdym kafelku.
- [do dyskusji] Pełna ścieżka folderu na karcie albumu.
- [do dyskusji] Historia pobrań jako osobny widok, skoro Kolejka też pokazuje zakończone zadania.

### Ustawienia

Wszystko zapisuje się od razu, bez przycisku „Zapisz”.

- [dodatkowa] Język: automatycznie, polski, angielski.
- [dodatkowa] Foldery: ścieżka, rola, stan; polecenie do skopiowania, którym dodaje się nowy.
- [dodatkowa] Domyślny format.
- [dodatkowa] Szablon nazwy pliku: 3 gotowe, własny tekst albo układany z kafelków (klikanie, przeciąganie, strzałki). Podgląd nazw na żywo dla trzech przykładów i ostrzeżenia.
- [dodatkowa] Preferowane wydanie: jednopłytowe albo wielopłytowe.
- [dodatkowa] Wyrównanie głośności (ReplayGain).
- [dodatkowa] SponsorBlock: 9 kategorii włączanych osobno.
- [dodatkowa] Ile albumów pobierać równolegle (1 albo 2); limit prędkości.
- [dodatkowa] Kolejność 4 źródeł okładek.
- [dodatkowa] Plik cookies: stan, wgranie, usunięcie, ostrzeżenie o ryzyku dla konta, dwa linki do instrukcji.
- [dodatkowa] Aktualizacja yt-dlp: wersja zainstalowana i najnowsza, „Aktualizuj”, „Sprawdź teraz”.
- [do dyskusji] Lista narzędzi z wersjami i tryb instalacji.
- [do dyskusji] Tokeny PO (obejście blokad YouTube): stan, wyjaśnienie, polecenie do skopiowania.

### Niewidoczne na zrzutach, łatwe do zgubienia

- [dodatkowa] Klawiatura: Enter wysyła link, a Shift+Enter dodaje linię; Enter zatwierdza poprawiany tekst, Esc go cofa; Esc zamyka okna i menu; strzałki i Delete działają na kafelkach szablonu.
- [dodatkowa] „Wstecz” w telefonie zamyka otwarte menu, a nie ekran.
- [dodatkowa] Bezpośrednie linki do ekranu, do karty albumu i do gotowego podglądu.
- [dodatkowa] Powiadomienie systemowe o pobranym albumie, gdy karta przeglądarki jest w tle.
- [dodatkowa] Dane dochodzą stopniowo: najpierw utwory, potem okładka i kolejne źródła. Układ nie może wtedy skakać.
- [dodatkowa] Odpowiedź MusicBrainz potrafi trwać ponad 18 sekund; po 5 s widać „odpowiada wolno, czekam…”.

## 4. Diagnoza

Pomiar na zrzutach: telefon 390×844, komputer 1440×900. „Małe” to elementy klikalne niższe albo węższe niż 40 px.

| Ekran | Telefon: długość strony | Telefon: klikalnych w oknie (małych) | Komputer: klikalnych w oknie (małych) |
|---|---|---|---|
| Podgląd albumu, 10 utworów | 2,7 ekranu | 14 (10) | 37 (30) |
| Podgląd z otwartymi „Szczegółami” | 4,8 ekranu | 14 (10) | 37 (30) |
| Kolejka, 3 zadania | 1 ekran | 11 (10) | 14 (10) |
| Biblioteka, 16 albumów | 2,9 ekranu | 13 (6) | 26 (6) |
| Karta albumu | okno z własnym przewijaniem | 11 (11) | 11 (11) |
| Ustawienia | 4,3 ekranu | 17 (16) | 38 (34) |

### „Niewygodnie na telefonie” — fakty

- Przycisk „Pobierz” leży za całą listą utworów: przy 10 utworach około 2025 px od góry (2,4 ekranu), a z otwartymi „Szczegółami” 3752 px (4,4 ekranu). Dotyczy to głównej akcji aplikacji.
- Format i folder docelowy są tuż nad „Pobierz”, więc też na samym dole.
- Większość elementów klikalnych jest mniejsza niż 40 px.
- „Użyj filmu” zajmuje w liście utworów osobny wiersz i wydłuża ją niemal przy każdym utworze.
- Karta albumu to okno nad stroną; wybór okładki otwiera drugie okno na pierwszym.
- Siedem akcji na karcie albumu układa się w pięć rzędów i spycha listę utworów pod dolną krawędź.
- Kolejka, najczęściej sprawdzana w trakcie pobierania, jest dwa dotknięcia dalej (☰, potem „Kolejka”).
- Przy przerwie wymuszonej przez YouTube przycisk „Wznów teraz” wychodzi poza prawą krawędź ekranu.

### „Chcę świeżości” — fakty

- Wszystkie ekrany są zbudowane z tych samych ciemnych prostokątów z cienką ramką; waga rzeczy ważnych i rzadkich jest podobna.
- W podglądzie albumu okładka zajmuje na komputerze 200×200 px z okna 1440×900, a na telefonie 96×96 px.
- Tytuł każdego utworu pojawia się w podglądzie dwa razy (tytuł i nazwa pliku), a z otwartymi „Szczegółami” trzy razy.
- Ustawienia używane raz (cookies, tokeny, narzędzia) mają tę samą wagę co domyślny format.

### Hipotezy, do sprawdzenia przez Ciebie

- Brak świeżości bierze się bardziej z jednakowości ekranów niż z samych kolorów.
- Typowe użycie telefonu to wklejenie linku z aplikacji YouTube Music i zerknięcie na postęp, a poprawianie nazw i folderów odbywa się głównie na komputerze.
- „Do sprawdzenia” to najważniejszy moment decyzji, a dziś konkuruje z listą i plakietkami.

## 5. Ograniczenia, których nie da się ominąć

Technika:

- Strona w przeglądarce: czysty HTML, CSS i JavaScript, bez frameworka. Najnowsze Chrome, Brave i Firefox, także na Androidzie.
- Nic nie ładuje się z internetu. Czcionki, ikony i grafiki muszą dać się dołączyć do aplikacji na otwartej licencji (np. OFL, MIT, CC0). Podaj nazwę i licencję każdej, której użyjesz.
- Strona nie ma dostępu do plików systemu: „Otwórz folder” otwiera go na komputerze z serwerem, a nowy folder dodaje się poleceniem w terminalu.
- Okładki bywają różne: brak okładki, niska rozdzielczość, nie zawsze kwadratowe (kadr z filmu 16:9).

Użycie:

- Telefon i komputer są równie ważne. Zacznij od telefonu (390 px), potem komputer (1440 px). Bez przewijania w bok.
- Dotyk: cele co najmniej 44×44 px i nic, co działa tylko po najechaniu myszą.
- Dostępność: kontrast WCAG AA, widoczny fokus, pełna obsługa klawiaturą, stan nigdy samym kolorem, poszanowanie ustawienia „ogranicz ruch”.
- Teksty po polsku i po angielsku; polskie bywają długie („Sprawdź kompletność”, „Pobieraj bez klikania”). Długie tytuły nie mogą psuć układu.
- Wybór z kilku opcji bez systemowych list rozwijanych (życzenie właściciela).

Warto wiedzieć: przy wcześniejszych drobnych poprawkach właściciel odrzucił dolny pasek zakładek oraz „Format” i „Pobierz” przyklejone na stałe u dołu telefonu. Możesz do nich wrócić, ale powiedz wtedy wprost, co się zmieniło i dlaczego teraz to działa.

## 6. Dane do makiet

Użyj prawdziwych treści, bez „lorem ipsum”:

- **Album bez spraw:** Rick Astley, „Whenever You Need Somebody”, 1987, 10 utworów: 01 Never Gonna Give You Up 3:34, 02 Whenever You Need Somebody 3:54, 03 Together Forever 3:26, 04 It Would Take a Strong Strong Man 3:41, 05 The Love Has Gone 4:21, 06 Don't Say Goodbye 4:10, 07 Slipping Away 3:53, 08 No More Looking for Love 3:13, 09 You Move Me 3:43, 10 When I Fall in Love 3:04.
- **Album ze sprawami:** Radiohead, „OK Computer”, 1997, 12 utworów. „Pliki już istnieją albo mają tę samą nazwę (3)” i „Ten album jest już w bibliotece: ~/Music/dlad/Radiohead/OK Computer”.
- **Trudne długości:** Godspeed You! Black Emperor, „Lift Your Skinny Fists Like Antennas to Heaven”, 2000, 4 utwory; Różni wykonawcy, „Składanka na długą drogę”, 2024, 18 utworów.
- **Reszta biblioteki:** Kult „Spokojnie”, Republika „Nowe sytuacje”, Maanam „Nocny patrol”, Myslovitz „Miłość w czasach popkultury”, Portishead „Dummy”, Massive Attack „Mezzanine”, Miles Davis „Kind of Blue”, Nina Simone „Pastel Blues”, Björk „Homogenic”, Hey „Fire” (bez okładki), Fisz Emade Tworzywo „Drony” (do sprawdzenia), Air „Moon Safari”.
- **Kolejka:** „Whenever You Need Somebody”, pobieranie, 1 / 10, teraz „Together Forever”, 1,8 MB/s; „Radiohead Animated Shorts”, błąd „Brak połączenia z YouTube. Spróbuj ponownie.”, 0 / 7; „Never Gonna Give You Up”, gotowe, 1 / 1.
- **Przerwa:** „Kolejka wstrzymana. YouTube ogranicza zapytania. Wznowienie za 4:31.”

Okładki na zrzutach zastąpiono jednolitymi atrapami, bo prawdziwe są chronione prawem autorskim. W działającej aplikacji są tam kolorowe okładki, bardzo różne w nastroju. W makietach użyj własnych neutralnych atrap albo obrazów z domeny publicznej.

## 7. Co ma powstać

Trzy kierunki, które różnią się pomysłem na aplikację, a nie tylko kolorem. Nastrój, typografię, kolory i układ każdego wybierasz sam.

1. **„Jedno zadanie naraz”** — aplikacja pokazuje tylko to, co teraz trzeba zrobić, a resztę podaje na życzenie.
2. **„Kolekcja w centrum”** — aplikacja to przede wszystkim moja muzyka, a pobieranie jest sposobem jej powiększania.
3. **„Jeden ciąg”** — link, pobieranie i gotowy album to jedna rzecz, która zmienia stan, a nie trzy osobne miejsca.

Jeśli widzisz mocniejszy pomysł, zamień jeden z nich i napisz dlaczego.

W każdym kierunku pokaż te widoki, każdy na telefonie i na komputerze:

1. Pobierz: pusty.
2. Pobierz: podgląd albumu bez spraw, gotowy do pobrania.
3. Pobierz: podgląd z dwiema sprawami „Do sprawdzenia”.
4. Pobierz: poprawianie szczegółów (folder, nazwy plików, okładka).
5. Kolejka: zadanie w toku, błąd, gotowe i przerwa wymuszona przez YouTube.
6. Biblioteka: kolekcja z albumem bez okładki i albumami do sprawdzenia.
7. Karta albumu ze wszystkimi akcjami i odtwarzaczem.
8. Ustawienia.

Poziom dopracowania: widoki 2, 3, 6 i 7 dopracowane i klikalne w głównej ścieżce, pozostałe jako statyczne ekrany.

Do każdego kierunku dołącz:

- jedno zdanie filozofii i jedno o nastroju,
- tabelę „funkcja → gdzie jest” dla wszystkich funkcji głównych i dodatkowych z punktu 3, z liczbą dotknięć na telefonie,
- listę tego, co proponujesz zrobić z funkcjami „do dyskusji”,
- jak przejście między stanami wygląda w ruchu i co zostaje przy ustawieniu „ogranicz ruch”,
- największą słabość kierunku.

## 8. Jak właściciel będzie oceniał

- Pierwsze wrażenie: czy po kilku sekundach chce się tego używać.
- Ile dotknięć i przewijania dzieli wklejenie linku od „Pobierz” na telefonie (dziś 2,4 ekranu przy 10 utworach).
- Czy widać od razu, że coś czeka na decyzję i co z tym zrobić.
- Ile elementów klikalnych widać naraz (dziś do 37 na komputerze w podglądzie).
- Czy muzyka i okładki dominują nad kontrolkami.
- Czy wygląda dobrze przy brzydkich danych: bez okładki, z długim tytułem, z 18 utworami.
- Czy żadna funkcja główna ani dodatkowa nie zniknęła.

## 9. Załączniki

Folder: `/home/ps/sandbox/dlad/docs/design/current/`. Każdy widok ma wersję `komputer-…` (1440×900) i `telefon-…` (390×844, podwójna gęstość), chyba że napisano inaczej. Widoki 05, 07 i 15 są pokazane na całą długość strony.

| Plik | Co pokazuje |
|---|---|
| `…-01-pobierz-pusty.png` | Pobierz przed wklejeniem linku |
| `…-02-pobierz-wczytywanie.png` | Chwila po wklejeniu, szare miejsce na podgląd |
| `…-03-pobierz-podglad.png` | Podgląd albumu z jedną sprawą do sprawdzenia |
| `telefon-03b-pobierz-podglad-dol.png` | Ten sam podgląd przewinięty do końca: tu jest „Pobierz” (tylko telefon) |
| `…-04-pobierz-do-sprawdzenia.png` | Album z dwiema sprawami i oznaczeniami przy plikach |
| `…-05-pobierz-szczegoly.png` | Otwarte „Szczegóły”: folder, nazwy, porównanie źródeł, okładki |
| `…-06-pobierz-kanal.png` | Link do kanału: wybór albumów |
| `…-07-pobierz-film-szczegoly.png` | Link do filmu zamieniony na oficjalne audio, różnice między źródłami |
| `…-08-kolejka-w-toku.png` | Trzy zadania w toku |
| `…-09-kolejka-gotowe-i-bledy.png` | Zadanie w toku, błąd i gotowe |
| `…-09b-kolejka-hamulec.png` | Przerwa wymuszona przez YouTube |
| `…-10-biblioteka.png` | Siatka albumów |
| `…-11-biblioteka-historia.png` | Historia pobrań |
| `…-12-karta-albumu.png` | Karta albumu z powodem „Do sprawdzenia” |
| `…-13-karta-albumu-kompletnosc.png` | Panel „Sprawdź kompletność” z komunikatem błędu |
| `…-14-wybor-okladki.png` | Wybór okładki, okno na oknie |
| `…-15-ustawienia.png` | Wszystkie ustawienia |
| `telefon-16-menu.png` | Wysunięte menu (tylko telefon) |

Nie ma na zrzutach: przełącznika SponsorBlock w podglądzie, odtwarzacza na karcie albumu, komunikatu o nowej wersji yt-dlp i układania szablonu z kafelków. Opisuje je punkt 3.

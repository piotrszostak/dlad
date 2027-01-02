# Plan — dlad

Kierunek w skrócie. Zadania i kontrakty: `ZADANIA.md`; historia: `PROGRESS.md`; decyzje: `docs/decyzje.md`; przebiegi odbioru: `progress/T27.md`.

## Etapy

- M1 CLI (T00–T13) — zrobiony
- M2 interfejs webowy (T14–T17) — zrobiony
- M3 okładki, SponsorBlock, kanały (T18–T19) — zrobiony
- M4 biblioteka, aktualizacje, kontener (T20–T23) — zrobiony
- M5 tokeny PO, dokumentacja, przegląd bezpieczeństwa (T24–T26) — zrobiony
- Naprawa luk z `SECURITY_REVIEW.md` (S-01…S-17) — zrobiony; sprawdzenie na prawdziwym systemie przeszło do T27
- T27 odbiór końcowy (tabela na początku `TESTY_RECZNE.md`) — zamknięty 2026-12-29, wydanie 0.1.0 (`CHANGELOG.md`)
- Po 0.1.0: poprawki z używania, wydania 0.1.1 (2026-12-31), 0.1.2 (2027-01-01) i 0.1.3 (2027-01-02) — teraz

## Teraz: po 0.1.0

Zmiany: `CHANGELOG.md` → 0.1.1, 0.1.2 i 0.1.3; decyzje: `docs/decyzje.md` (2026-12-31, 2027-01-01).

| Krok | Stan |
|---|---|
| E-mail MusicBrainz w Ustawieniach, ikona karty, liczba utworów na okładce, „Zapisz jako”, album z brakami, `dlad up` | zrobiony 2026-12-31 |
| Próba na sieci: „Dobierz brakujące” do końca pobierania | zrobiona 2026-12-31 na OK Computer: z 1 utworu na 12 z 12, bez dubli; wyszedł błąd w następnym wierszu |
| Jedna głośność albumu także we wcześniejszych plikach | zrobiony 2026-12-31, sprawdzony na sieci w opus i mp3, a 2027-01-01 w m4a |
| Próba na sieci: „Odśwież metadane” na albumie z brakami | zrobiona 2026-12-31: poprawia tytuł, rok i nazwę pliku |
| Próba na sieci: rozdział filmu zapisany jako singiel | zrobiona 2026-12-31: jeden plik w `Single`, dobra długość, bez `cover.jpg` |
| Krótkie README, szczegóły w `docs/`, nowe zrzuty | zrobiony 2027-01-01 |
| Test na Windowsie przez WSL2, potem wpis w README | odwołany 2027-01-01 decyzją użytkownika: dlad nie wychodzi na Windows |
| Próby z pendrivem exFAT: „Przeglądaj”, pobranie, nazwy, „Zmień folder”, odłączenie, pełny dysk, odłączenie w trakcie pobierania | zrobione 2027-01-01; wyszły błędy z wielkością liter, odłączonym folderem i pełnym dyskiem, poprawione |
| To samo na FAT32 (pendrive sformatowany za zgodą użytkownika; dawny stan przywraca on sam) | zrobione 2027-01-01, bez nowych błędów |
| To samo na NTFS | zrobione 2027-01-01; wyszedł pusty folder po nieudanym przeniesieniu na pełny dysk, poprawiony |
| Podman i Docker z biblioteką na pendrivie: pobranie, odłączenie i podłączenie, prawa do plików | zrobione 2027-01-01 (Podman na prawdziwym pendrivie, Docker na obrazie NTFS w jednorazowym kontenerze); wyszło znikanie albumów po skanie bez dysku i pusty folder roota z Dockera, poprawione |
| „Zmień wydanie” na stronie albumu: lista wydań, po wyborze od razu braki | zrobiony 2027-01-01, sprawdzony w podglądzie na prawdziwym MusicBrainz (OK Computer: 6 wydań) |
| Wydanie 0.1.1 | zrobiony 2026-12-31 (tag `v0.1.1`), wysłane na serwer |
| „Sprawdź kompletność” bez liczby utworów w tagach i bez całej płyty, z listą wydań | zrobiony 2027-01-01, sprawdzony na prawdziwym MusicBrainz |
| Wydanie 0.1.2 | zrobiony 2027-01-01 (tag `v0.1.2`), wysłane na serwer |
| „Odśwież metadane”: gdy zmiana nazw plików się nie uda, tagi też zostają stare | zrobiony 2027-01-01 (zgoda użytkownika); przy okazji poprawiona zamiana nazw dwóch utworów |
| Dysk znika w trakcie zapisu: album nie dzieli się na dwa dyski, plik się nie psuje, jasny komunikat | zrobiony 2027-01-01, sprawdzony na udawanym dysku i przerywanym zapisie |
| Próby z wyjęciem pendrive'a ręką w trakcie zapisu, potem format exFAT | zrobione 2027-01-01 na exFAT (przenoszenie, okładka, pobieranie): muzyka cała, powtórzenie kończy robotę; wyszedł „Nieznany błąd” przy pobieraniu, poprawiony |
| Wydanie 0.1.3 | zrobiony 2027-01-02 (tag `v0.1.3`), do wysłania przez użytkownika |

## T27 odbiór końcowy (zamknięty 2026-12-29)

| Krok | Stan |
|---|---|
| Kroki [sieć] w folderze próbnym (M1, M2, P4–P16) | zrobiony (przebiegi 1–2 w `progress/T27.md`); poprawki z decyzji 2026-12-21/22 wdrożone |
| „Odśwież metadane” w podglądzie na albumie z inną pisownią folderu | zrobiony 2026-12-22 (folder zostaje, pliki i tagi z MusicBrainz) |
| Kontener na Podmanie bez roota (instalacja, `folder add`, `update`, autostart, P17) | zrobiony 2026-12-22 (folderu próbnego już nie ma na dysku, obraz `dlad:local` jest) |
| Instalacja natywna na czystym Archu: `install native`, `doctor`, `up`, autostart, `update`, `pot on`, `uninstall`, oba języki | zrobiony 2026-12-27 w jednorazowym kontenerze (przebieg 3 w `progress/T27.md`) |
| Podman po dodaniu języków; token na wymuszoną prośbę | zrobiony 2026-12-27 |
| Docker z rootem: cała sekcja „Tryb kontenerowy”, P17, izolacja S-13 | zrobiony 2026-12-27 w jednorazowym kontenerze |
| Zmiana języka w trakcie pobierania prawdziwej playlisty | zrobiony 2026-12-27 |
| Docker bez roota | pominięty (decyzja użytkownika 2026-12-27) |
| Instalacja na koncie użytkownika: `install native`, `doctor`, `up`, wybór folderu | zrobiony 2026-12-28 |
| Reszta na koncie użytkownika: `logs`, `down`, powiadomienie systemowe, `uninstall` | zrobiony 2026-12-29 (`progress/T27.md`) |
| Autostart z prawdziwym wylogowaniem | pominięty (decyzja użytkownika 2026-12-29); restart menedżera sesji przeszedł w kontenerze |
| „Przeglądaj” z prawdziwym pendrivem | zrobiony 2027-01-01 (próby z pendrivem w „Teraz: po 0.1.0”) |
| `install container` na prawdziwym Podmanie po zmianie instalatora | zrobiony 2026-12-29 (`progress/T27.md`) |
| `TESTY_RECZNE.md` zgodne z ekranem „Pobieranie” | zrobiony 2026-12-29 |
| „Ponów nieudane” nie obejmuje całej historii | zrobiony 2026-12-29: tylko błędy od ostatniego startu aplikacji |
| Przytrzymanie kafelka SponsorBlock, klawiatura i dymek „i” na prawdziwym telefonie | zrobiony 2026-12-29 w Brave i Firefoksie (`progress/T27.md`), bez błędów |
| P18 telefon i dotyk, przeciąganie kafelków myszą i palcem | zrobiony 2026-12-27 na telefonie przez USB; Firefox Focus i krok 4 sprawdzone, znalezione 3 błędy (cięcie opus, trzask w mp3, uciekający pasek menu) poprawione tego samego dnia (`progress/T27.md`) |
| Znaczek „zamieniono niedozwolone znaki” raz przy folderze | zrobiony 2026-12-27 |
| Folder docelowy z podglądu zostaje po przeładowaniu; pytanie o pliki dotyczy folderu, do którego trafi muzyka | zrobiony 2026-12-29 |
| „Nadpisz” kasuje tylko pliki, o które było pytanie, także gdy nazwa zmieni się w trakcie pobierania | zrobiony 2026-12-29 |
| Numery plików z części długiej playlisty takie jak w podglądzie | zrobiony 2026-12-29 |
| Ekran mówi, że wybrany folder jest odłączony i dokąd trafi muzyka | zrobiony 2026-12-29 |

## Obok: nowy wygląd „Kolekcja w centrum”

Decyzje: `docs/decyzje.md` (2026-12-27). Scalone z `main` 2026-12-27. Każdy krok sprawdzony w podglądzie w rozmiarze telefonu i komputera, z polskim i angielskim.

| Krok | Stan |
|---|---|
| 0. Makiety, decyzje „do dyskusji”, prototyp podglądu albumu na telefonie | zrobiony 2026-12-27 |
| 1. Kolory w jednym miejscu, czcionka Archivo w plikach aplikacji, nagłówek z czterema miejscami zamiast ☰, Biblioteka jako ekran startowy | zrobiony 2026-12-27 |
| 2. Pobierz: pole na link, podgląd albumu, sprawy do sprawdzenia, „Popraw”, porównanie źródeł, kanał, kilka podglądów | zrobiony 2026-12-27 |
| 3. Kolejka: okładka nabierająca koloru, przerwa, błędy, historia pobrań, bez „Startu” | zrobiony 2026-12-27 |
| 4. Biblioteka i karta albumu: ściana okładek z formatem, album jako osobna strona | zrobiony 2026-12-27 |
| 5. Ustawienia: rzadsze rzeczy zwinięte | zrobiony 2026-12-27 |
| 6. Przejście po spisie funkcji z `docs/design/DESIGN-BRIEF.md`, oba języki, telefon, README (zrzuty i „Download screen”) | zrobiony 2026-12-27 |
| 7. Scalenie gałęzi `nowy-wyglad` z `main` | zrobione 2026-12-27 |
| 8. Sprawdzenie na prawdziwym telefonie | zrobione 2026-12-27 w Brave (`progress/T27.md`); Brave przyciemniał jasny motyw, poprawione razem z ciemnym motywem |
| 9. Ciemny motyw (gałąź `ciemny-motyw`) | zrobiony 2026-12-27, scalony z `main` 2026-12-27; sprawdzony na telefonie 2026-12-28 |
| 10. Próba w podglądzie: okładka 16:9, dwa albumy naraz | zrobiona 2026-12-27, bez błędów (`progress/T27.md`) |
| 11. Okładka 16:9 w podglądzie przycięta tak jak w pliku | zrobiony 2026-12-28 |
| 12. Bez pytania o powiadomienia na telefonie | zrobiony 2026-12-28; sprawdzony na telefonie 2026-12-28 |
| 13. Skreślenie nieaktualnych wpisów z `narzedzia/style-wyjatki.txt` | zrobiony 2026-12-28 |

## Wybór folderu muzyki w przeglądarce

Decyzje: `docs/decyzje.md` (2026-12-28). Wszystkie kroki zrobione. Każdy krok kończy się testami, sprawdzeniem w podglądzie (telefon i komputer, polski i angielski) i commitem.

| Krok | Co widać po kroku | Jak sprawdzić | Stan |
|---|---|---|---|
| 1. Pierwszy wybór | Bez wybranego folderu przy otwarciu jest okno z propozycją i „Zapisuj tutaj”; wybór działa od razu i zostaje po restarcie | Testy: zapis samego `library`, reszta pliku bez zmian, zły folder, brak prawa zapisu, kontener odmawia, ochrona CSRF; podgląd z pustym `config.toml` | zrobiony 2026-12-28 |
| 2. „Później” | Okno wraca przy „Pobierz” i przy „Pobieraj bez klikania”; po wyborze pobieranie rusza samo | Test: serwer odmawia pobierania bez folderu; sekwencja w podglądzie | zrobiony 2026-12-28 |
| 3. „Przeglądaj” | Lista folderów z katalogu domowego i podłączonych dysków | Testy bezpieczeństwa: `..`, dowiązania poza te miejsca, foldery ukryte i bez prawa odczytu nie wychodzą na ekran | zrobiony 2026-12-28 |
| 4. „Zmień” w Ustawieniach | To samo okno; blokada z powodem przy trwających pobieraniach; Biblioteka pokazuje nowy folder, a stary wraca po ponownym wyborze | Testy: blokada, ukrywanie i powrót albumów, skan przerwany zmianą folderu | zrobiony 2026-12-28 |
| 5. Instalator i opis | Enter w `dlad install native` odkłada wybór do przeglądarki; `dlad doctor` i README mówią to samo | Testy skryptu, `shellcheck`, próba w jednorazowym kontenerze | zrobiony 2026-12-28 |

Przed końcem: `/code-review low`, bo dochodzi zapis konfiguracji przez serwer i pokazywanie nazw folderów.

## Ekran „Pobieranie” i czytelne Ustawienia

Decyzje: `docs/decyzje.md` (2026-12-28, ostatnie wpisy). Każdy krok kończy się testami, sprawdzeniem w podglądzie (telefon i komputer, polski i angielski, jasny i ciemny motyw) i commitem.

| Krok | Co widać po kroku | Jak sprawdzić | Stan |
|---|---|---|---|
| 1. SponsorBlock | Nazwa „SponsorBlock”, kafelki z oficjalnymi nazwami i podpowiedzią | Mysz, fokus z klawiatury, przytrzymanie palcem nie przełącza kafelka, krótkie dotknięcie przełącza | zrobione |
| 2. Trzy grupy w Ustawieniach | „Pobieranie”, „Dostęp do YouTube”, „Aktualizacje i narzędzia”; stan po prawej, krótka treść, reszta pod „i” | Każdy wiersz zwinięty i rozwinięty; ostrzeżenie przy cookies widoczne; wiersz yt-dlp otwiera się sam przy nowej wersji | zrobione |
| 3. Jeden ekran „Pobieranie” | Trzy miejsca w nagłówku; link i podgląd obok pobieranych, błędów i historii | Stare adresy, wstecz, kilka podglądów, kanał, „Pobieraj bez klikania”, „Dobierz brakujące”, link do historii z Biblioteki, przerwa narzucona przez YouTube | zrobione |
| 4. Przejście albumu i puste części | Po „Pobierz” album przechodzi do „Pobiera się”; puste części, okładka i liczba w nagłówku znikają | Sekwencja z prawdziwym albumem w folderze próbnym: od linku do gotowego, także z błędem i anulowaniem | zrobione |
| 5. Teksty i README | Napisy „Wklej link na górze ekranu” i zrzuty zgodne z nowym ekranem | `tests/test_i18n.py`, przeszukanie starych nazw | zrobione |

Nazwy kategorii SponsorBlock (sprawdzone 2026-12-28; angielskie: https://wiki.sponsor.ajay.app/w/Segment_Categories, polskie: https://github.com/ajayyy/ExtensionTranslations, `pl/messages.json`):

| Identyfikator | Po polsku | Po angielsku | Podpowiedź |
|---|---|---|---|
| `music_offtopic` | Muzyka: Sekcja niemuzyczna | Music: Non-Music Section | Części teledysku bez muzyki |
| `sponsor` | Sponsor | Sponsor | Płatna reklama cudzego produktu |
| `selfpromo` | Nieopłacona/Własna promocja | Unpaid/Self Promotion | Własne produkty twórcy i niepłatne polecenia |
| `intro` | Przerwa/Animowane intro | Intermission/Intro Animation | Stała czołówka albo przerwa bez treści |
| `outro` | Ekran końcowy/Napisy | Endcards/Credits (Outro) | Napisy i plansze na końcu |
| `interaction` | Przypomnienie o interakcji (Subskrybuj) | Interaction Reminder (Subscribe) | Prośby o polubienie albo subskrypcję |
| `preview` | Zapowiedź/Podsumowanie | Preview/Recap | Urywki, które powtarzają się dalej albo w innym odcinku |
| `filler` | Wypełniacze/Żarty | Tangents/Jokes | Dygresje i żarty |
| `hook` | Zaczepka/Powitanie | Hook/Greetings | Zajawka filmu, powitania i pożegnania |

## Poprawki ekranu „Pobieranie” (uwagi użytkownika z 2026-12-28)

Decyzje: `docs/decyzje.md` (2026-12-28, ostatnie wpisy). Każdy krok kończy się testami, sprawdzeniem w podglądzie (telefon i komputer, polski i angielski, jasny i ciemny motyw) i commitem.

| Krok | Co widać po kroku | Jak sprawdzić | Stan |
|---|---|---|---|
| 1. Wklejenie czegoś innego niż link | Jedno powiadomienie zamiast wielu. Przyczyna z kodu: pole dzieli tekst po spacjach i każde słowo wysyła jako osobny link, a każde daje własny błąd | Najpierw odtworzyć: zdanie z kilkunastu słów; potem zdanie, sam zły adres, dobry link w środku zdania, kilka dobrych linków, dobre razem ze złymi | zrobione |
| 2. Bez tekstu pod polem | Znika cały opis „Podgląd otworzy się sam po wklejeniu albo po Enterze. Kilka linków: każdy w osobnej linii.” (założenie: oba zdania) | Odstęp między polem a „Pobieraj bez klikania”; `tests/test_i18n.py` | zrobione |
| 3. „Historia” zamiast „Gotowe i błędy” | Jedna część „Historia” i jedno „Wyczyść historię” zamiast „Wyczyść gotowe” i „Wyczyść błędy” | Gotowe, błąd, anulowane, album z częścią nieudanych utworów, wyszukiwanie, link do historii z Biblioteki | zrobione |
| 4. „i” po najechaniu myszą | Wyjaśnienie otwiera się po najechaniu, w całej aplikacji; na dotyku i z klawiatury jak dotąd | Mysz: da się wejść na tekst i kliknąć link (cookies, tokeny PO); kliknięcie po najechaniu nie zamyka od razu; dotyk, Tab, Enter, Esc | zrobione |

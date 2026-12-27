# Plan — dlad

Kierunek w skrócie. Zadania i kontrakty: `ZADANIA.md`; historia: `PROGRESS.md`; decyzje: `docs/decyzje.md`; przebiegi odbioru: `progress/T27.md`.

## Etapy

- M1 CLI (T00–T13) — zrobiony
- M2 interfejs webowy (T14–T17) — zrobiony
- M3 okładki, SponsorBlock, kanały (T18–T19) — zrobiony
- M4 biblioteka, aktualizacje, kontener (T20–T23) — zrobiony
- M5 tokeny PO, dokumentacja, przegląd bezpieczeństwa (T24–T26) — zrobiony
- Naprawa luk z `SECURITY_REVIEW.md` (S-01…S-17) — zrobiony; sprawdzenie na prawdziwym systemie przeszło do T27
- **T27 odbiór końcowy (tabela na początku `TESTY_RECZNE.md`)** — teraz

## Teraz: T27 odbiór końcowy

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
| Instalacja na koncie użytkownika, prawdziwe wylogowanie, powiadomienie systemowe | czeka na użytkownika: umówione na następną sesję |
| P18 telefon i dotyk, przeciąganie kafelków myszą i palcem | zrobiony 2026-12-27 na telefonie przez USB; Firefox Focus i krok 4 sprawdzone, znalezione 3 błędy (cięcie opus, trzask w mp3, uciekający pasek menu) poprawione tego samego dnia (`progress/T27.md`) |
| Znaczek „zamieniono niedozwolone znaki” raz przy folderze | zrobiony 2026-12-27 |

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
| 9. Ciemny motyw (gałąź `ciemny-motyw`) | zrobiony 2026-12-27, scalony z `main` 2026-12-27; czeka na użytkownika: sprawdzenie na telefonie (musi być podłączony) |
| 10. Próba w podglądzie: okładka 16:9, dwa albumy naraz | zrobiona 2026-12-27, bez błędów (`progress/T27.md`) |
| 11. Okładka 16:9 w podglądzie przycięta tak jak w pliku | wolny (decyzja 2026-12-27) |
| 12. Bez pytania o powiadomienia na telefonie | wolny (decyzja 2026-12-27); na prawdziwym telefonie sprawdzić razem z krokiem 9 |
| 13. Skreślenie nieaktualnych wpisów z `narzedzia/style-wyjatki.txt` | wolny (zgoda użytkownika 2026-12-27) |

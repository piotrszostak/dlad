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
| P18 telefon i dotyk, przeciąganie kafelków myszą i palcem | zrobiony 2026-12-27 na telefonie przez USB; Firefox Focus i krok 4 sprawdzone, znalezione 3 błędy do poprawy: cięcie opus, trzask w mp3, uciekający pasek menu (`progress/T27.md`) |
| Znaczek „zamieniono niedozwolone znaki” raz przy folderze | zrobiony 2026-12-27 |

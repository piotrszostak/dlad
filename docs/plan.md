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
| Kontener na Podmanie bez roota (instalacja, `folder add`, `update`, autostart, P17) | zrobiony w folderze próbnym `/home/ps/sandbox/dlad-proba-kontener` |
| Docker (z rootem i bez), budowanie obrazu S-13 | czeka na użytkownika: Docker na jego komputerze |
| Prawdziwy system: `dlad install native`, wylogowanie z autostartem, natywne `dlad pot on`, powiadomienie systemowe | czeka na użytkownika: zmienia jego konto |
| P18 telefon i dotyk, przeciąganie kafelków myszą i palcem | czeka na użytkownika: prawdziwe urządzenie |

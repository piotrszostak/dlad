# Plan — dlad

Kierunek w skrócie. Zadania i kontrakty: `ZADANIA.md`; historia: `PROGRESS.md`; decyzje: `docs/decyzje.md`.

## Etapy

- M1 CLI (T00–T13) — zrobiony
- M2 interfejs webowy (T14–T17) — zrobiony
- M3 okładki, SponsorBlock, kanały (T18–T19) — zrobiony
- M4 biblioteka, aktualizacje, kontener (T20–T23) — zrobiony
- M5 tokeny PO, dokumentacja, przegląd bezpieczeństwa (T24–T26) — zrobiony
- **Naprawa luk z `SECURITY_REVIEW.md`** — teraz
- T27 odbiór końcowy z użytkownikiem (tabela na początku `TESTY_RECZNE.md`) — później

## Teraz: naprawa luk

| Krok | Luki | Stan |
|---|---|---|
| Sieć i przypięcia serwera tokenów | S-12, S-14 | zrobiony |
| Oddzielenie serwera tokenów od API dlad | S-13 | częściowo: `pot` ma własną sieć `tokens`, ale dlad też w niej jest; czeka na użytkownika (decyzja: dlad nasłuchuje tylko na interfejsie `front`, wymaga sprawdzenia na prawdziwych kontenerach) |
| Kontrola wtyczki i strażnik | S-01, S-02, S-03 | zrobiony |
| Okładki, redakcja logów, biała lista opcji | S-04, S-09, S-11 | zrobiony |
| Drobne: prawa plików, wersja PyPI, `~`, `cover.jpg`, `$`, szerokość pola, duże id, kropki | S-05…S-08, S-10, S-15…S-17 | zrobiony |
| Sprawdzenie na prawdziwym systemie (kontenery, pip wtyczki, `--no-compile`) | S-12…S-14, S-01, T24 | czeka na użytkownika: podman/docker na jego komputerze |

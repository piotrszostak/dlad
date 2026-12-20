---
name: nowy-projekt
description: Dopasowuje świeżo założony projekt – wypytanie o preferencje, opis aplikacji w CLAUDE.md, kontener narzędzi dobrany do języka, bramka przed commitem, podgląd i mapa konfiguracji.
disable-model-invocation: true
---

Projekt powstał z centrali (`./zaloz-projekt`) i ma już komplet: zasady w `CLAUDE.md`, skille, automaty i izolację w `.claude/settings.json`. Ten skill dopasowuje go do osoby i do aplikacji. Najpierw rozpoznanie (tylko odczyt), potem wypytanie, potem jeden plan do akceptacji. Każda nowa biblioteka i każde narzędzie systemowe to osobna karta decyzji.

Zmiana `zbuduj`, `narzedzia/`, `.githooks/` i `.claude/hooks/` wymaga zgody w oknie Claude Code (strażnik izolacji). Przy zakładaniu to normalne: uprzedź o tym jednym zdaniem przed planem. Plików ustawień (`.claude/settings.json`) nie możesz zmieniać wcale: każdą potrzebną zmianę podajesz użytkownikowi jako dokładny fragment do wklejenia i przypominasz o restarcie.

## 1. Rozpoznanie (sam, bez pytania)

Co już jest: kod, język, testy, `package.json` albo odpowiednik, sekcja „Ten projekt” w `CLAUDE.md`, autor w gicie (`git config user.email`; pusty albo wyglądający na próbny (np. test, example.com) → zapytaj, jakie imię i e-mail wpisać i czy tylko dla tego projektu; nie zgaduj). Wyniku nie zamieniasz w pytania.

## 2. Wypytanie o preferencje

Karta do klikania (`AskUserQuestion`), najwyżej trzy pytania naraz. Pierwsza opcja to ustawienie autora centrali, z dopiskiem „(jak autor centrali)”. Skutek każdej opcji w jednym zdaniu. Gdzie karty nie ma: pytania numerowane, a „tak” przyjmuje pierwsze opcje. Gdy osoba napisze „jak autor”, pomiń wypytanie i weź wszystkie pierwsze opcje.

**Runda 1:**
- **Język** rozmowy, zasad i skilli projektu: polski bez zmian · tłumaczenie (na jaki; czy nazwy skilli projektu też). Skille ogólne z `~/.claude/skills/` zostają po polsku: są wspólne dla wszystkich projektów.
- **Kto pracuje**: buduje z agentem bez czytania kodu (język bez żargonu, kod tylko na prośbę, drobiazgi techniczne agent rozstrzyga sam) · programuje.
- **Commity**: agent commituje sam po przejściu bramki · pyta przed każdym commitem · nie commituje.

**Runda 2:**
- **Decyzje**: karta do klikania · ponumerowane pytania w tekście.
- **Dziennik decyzji**: `docs/decyzje.md` · inne miejsce · bez dziennika.
- **Skille**: wszystkie · bez niektórych (lista skilli ogólnych z `name` i jednym zdaniem). Skille ogólne leżą w `~/.claude/skills/` i służą wszystkim projektom: ich folderów nie usuwasz ani nie zmieniasz. Niewybrane wyłączasz w projekcie wpisem `"<nazwa>": "off"` w `skillOverrides` (albo `"user-invocable-only"`: tylko na `/nazwa`) – jako propozycję ustawień w planie (punkt 5).

Dopasowanie: zmieniasz tylko linie `CLAUDE.md` i skilli projektu, których dotyczy odpowiedź; reszta zostaje słowo w słowo. Tłumaczysz je razem z `description` i frazami wywołującymi. Przy „pyta przed commitem” albo „nie commituje” zmieniasz tylko linię o commitach w `CLAUDE.md`: zasady projektu wygrywają z tym, co o commitach mówią skille ogólne.

## 3. Aplikacja

Brak kodu → zapytaj krótko, co ma powstać, w czym i na czym ma działać. Język programowania nieznany → kontener (punkt 4) zostaw na później i powiedz, że wrócisz do niego przy pierwszym kodzie.

## 4. Kontener narzędzi (gdy znany jest język)

Poziom `kontener` (`.claude/poziom`): bez karty – cały Claude już działa w kontenerze, a podmana w nim nie ma. Narzędzia języka dopisz do `.claude/kontener/Containerfile`, `./zbuduj` zostaje zaślepką, a komendy w „Ten projekt” są zwykłe (bez `./zbuduj`). Powiedz, że obraz przebuduje się przy następnym `./claude-w-kontenerze`. Na pozostałych poziomach:

Karta decyzji:
- **Kontener Podmana według wzoru** (polecane): narzędzia języka w kontenerze bez sieci, sieć tylko przy pobieraniu, z raportem połączeń i wyłączoną telemetrią. Koszt: pierwsza budowa pobiera obraz i narzędzia (z siecią, za zgodą).
- **Narzędzia z systemu, w sandboxie**: bez kontenera. Koszt: każda ścieżka narzędzi w katalogu domowym (np. `~/.cargo`, `~/.nvm`) to wyjątek w `sandbox.filesystem.allowRead`, który użytkownik wkleja sam, a sieć dla pobierania idzie przez sandbox.
- **Później**.

Przy kontenerze: treść `kontener/zbuduj` z folderu tego skilla zapisz narzędziem Write w miejsce zaślepki `./zbuduj` (Write zachowuje prawo wykonania), `Containerfile` i `polaczenia.py` zapisz Write do `narzedzia/`, i dopasuj miejsca `# DOPASUJ:` według `kontener/README.md`. Bash tych plików nie zmieni (`sandbox.filesystem.denyWrite`), więc nie używaj `cp` ani `chmod`. Potem podaj użytkownikowi fragment do wklejenia w `.claude/settings.json`: `"./zbuduj *"` i `"git commit *"` dopisane do `sandbox.excludedCommands` (Podman i bramka z kontenerem nie działają w sandboxie), i poproś o restart. Bez kontenera tych dwóch wyjątków nie ma: commit i bramka działają w sandboxie. Obraz bazowy, pakiety i zmienne telemetrii sprawdź w oficjalnej dokumentacji dla wersji z projektu i powiedz, co sprawdzone. Pierwszą budowę (`./zbuduj odbuduj-narzedzia`) uruchamiasz dopiero po zgodzie, a potem pokazujesz raport połączeń.

## 5. Plan reszty

Pomiń to, co projekt już ma. Istniejących plików nie nadpisujesz, tylko pokazujesz różnicę.
- `CLAUDE.md`, sekcja „Ten projekt”: jedno zdanie o aplikacji, komendy (uruchom, testuj jeden plik, sprawdź wszystko, zbuduj; z kontenerem przez `./zbuduj`), mapa katalogów, zasady i pułapki tej aplikacji.
- Formatowanie, linter, typy i testy: karty decyzji. W JS/TS rekomendowane Oxfmt + Oxlint (wersja Oxfmt przypięta dokładnie, bo jest przed 1.0; w TypeScripcie Oxlint z `--type-aware` i pakietem `oxlint-tsgolint`), inne opcje: Prettier + ESLint, Biome. W projekcie z Prettierem lub ESLintem przejście tylko kartą (`oxfmt --migrate=prettier`, `npx @oxlint/migrate`). Formatowanie to komenda projektu (z kontenerem narzędzi `./zbuduj formatuj`), którą agent uruchamia na końcu kroku, a bramka sprawdza je w `SPRAWDZENIE`. Automatu formatującego po każdej edycji nie ma: hook działa poza sandboxem i uruchamiałby program z `node_modules`, który mogła podmienić biblioteka.
- Bramka przed commitem: `.githooks/pre-commit` już działa (od założenia pilnuje sekretów). Ustaw w nim narzędziem Edit `SPRAWDZANE` i `SPRAWDZENIE` (z kontenerem narzędzi `./zbuduj sprawdz`; na poziomie `kontener` zwykłe komendy, bo `./zbuduj` jest tam zaślepką). `SPRAWDZANE` to konkretne foldery i pliki kodu, nigdy `.`: w sandboxie `git status` widzi zaślepki w katalogu głównym i bramka by je zgłaszała. Na poziomie `kontener` `.githooks/` jest tylko do odczytu: nową wersję `pre-commit` zapisz w `.claude/kontener/do-naniesienia/.githooks/pre-commit` i poproś o zamknięcie sesji i ponowne `./claude-w-kontenerze` (pokaże różnicę i zapyta, czy nanieść); sprawdzenie bramki i commit robisz w następnej sesji.
- Aplikacja z ekranem: `.claude/launch.json` dla panelu podglądu, z `"autoVerify": false`.
- Dane zapisywane przez użytkowników: test ze stałym przykładem pliku albo zapisu.
- Wyłączone skille ogólne: fragment `skillOverrides` jako propozycja `.claude/do-centrali/skille-projektu.md` (`rodzaj: ustawienie`, `cel: projekt`, `dlaczego:`); użytkownik wgrywa ją w edytorze centrali („Wgraj do projektu”) i restartuje sesję.
- `.claude/MOJA-KONFIGURACJA.md`: data dziś, przegląd za miesiąc, wiersze dla tego, co doszło.
- Odpowiedzi z wypytania jako wpis w dzienniku decyzji (data, wybór, odrzucone).

## 6. Po akceptacji

Zapisz pliki, sprawdź każdy mechanizm (bramka: jeden commit zatrzymany, jeden przepuszczony; `./zbuduj sprawdz` przechodzi) i zrób commit przez bramkę.

Zatrzymanie sprawdzasz w samym projekcie, przy czystym `git status` (nie w osobnym repozytorium i bez zmiany `core.hooksPath`: to blokada gita zatrzyma jako wyłączenie bramki). Narzędziem Write zapisz `bramka-proba.txt` z udawanym tokenem: `ghp_` i 36 liter `a`. Potem osobno: `git add bramka-proba.txt`, `git commit -m "Próba bramki"` (oczekiwane: „Bramka: w zmianach jest token”, bez commita; token jest sprawdzany przed testami projektu), `git restore --staged bramka-proba.txt`, `rm bramka-proba.txt`. Na koniec `git status` jak przed próbą. Przepuszczenie to Twój właściwy commit. Na koniec, gdy `.claude/poziom` to `izolacja`, zaproponuj `/sprawdz-izolacje`.

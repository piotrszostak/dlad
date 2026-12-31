# Mapa konfiguracji projektu dlad

Projekt z centrali, dopasowany 2026-12-13 według wyborów startu (ścieżka szybka, poziom „pytania”). Następny przegląd (`/przeglad-zasad`): 2027-01-13.

| Co | Gdzie leży | Co robi | Jak wyłączyć |
| -- | ---------- | ------- | ------------ |
| Zasady ogólne | `~/.claude/CLAUDE.md` (wspólne dla projektów) | styl rozmowy, karty decyzji, licencje, małe kroki z commitem, testy przed kodem; działają tu w całości, bez kopii w projekcie (decyzja 2026-12-13) | zmiana w pliku ogólnym działa we wszystkich projektach |
| Zasady projektu | `CLAUDE.md` | „Ten projekt” (opis, komendy, katalogi), twarde zasady aplikacji, własność plików, git zadaniami, pułapki; na końcu uzupełnienia zasad ogólnych (plan z podagentami, sprzątanie plików roboczych, propozycje w porę, formatowanie przed commitem, pliki bramki zmieniane Edit/Write za zgodą, `HANDOVER.md` także po sesji bez commita, elementy ekranu nigdy się nie stykają) | usuń linię |
| Zasady z centrali o zmianach wyglądu i skryptach | `CLAUDE.md` (od 2026-12-31) | plan mówi, gdzie widać zmianę; przy trzeciej zmianie tego samego elementu karta z ustawieniem całości; własne skrypty poza `narzedzia/` | usuń linię |
| Notatka dla następnej sesji | `HANDOVER.md` (poza gitem), wczytywana przez `@HANDOVER.md` w `CLAUDE.md` | nowa sesja zaczyna tam, gdzie skończyła poprzednia | usuń linię `@HANDOVER.md` |
| Wyłączone zasady | `.claude/zasady-wylaczone.md` | „Granice pracy” (izolacja), wyłączone przy poziomie „pytania” | edytor centrali albo przenieś punkt z powrotem do `CLAUDE.md` |
| Skille ogólne | `~/.claude/skills/` (wspólne dla projektów, kopiuje je `./wgraj-ogolne` centrali) | procedury na `/nazwa` albo same, gdy pasują | w tym projekcie: `"<nazwa>": "off"` w `skillOverrides` w `.claude/settings.json` |
| Skille tylko na polecenie | `.claude/settings.json`, `skillOverrides` (`user-invocable-only`) | `prototyp`, `drawing-board`, `user-roleplay`, `na-telefonie`, `przeglad-zasad`, `ocena-projektu` uruchamiasz sam; agent je proponuje | usuń wpis |
| Skille obsługi centrali | `.claude/skills/` | `/nowy-projekt`, `/aktualizuj-projekt` | usuń folder skilla |
| Wyłączone skille | `.claude/skille-wylaczone/` | `sprawdz-izolacje` (tylko przy poziomie „izolacja”) | przenieś folder do `.claude/skills/` |
| Pytanie o zgodę | `.claude/settings.json`, `permissions.ask` | zmiana `.githooks/`, ustawień i hooków wymaga Twojej zgody w okienku | usuń wpis |
| Blokada gita | `.claude/hooks/blokada-gita.js` | zatrzymuje `push`, kasowanie zmian i historii, omijanie bramki | usuń wpis `PreToolUse` w ustawieniach |
| Bez podpisu Claude | `.claude/settings.json`, `attribution` | commity i PR bez `Co-Authored-By` | usuń klucz |
| Bramka przed commitem | `.githooks/pre-commit`, włączona przez `core.hooksPath` | sekrety (także gitleaks, gdy jest w systemie), style (`narzedzia/style-zmienne.js`) i pełne sprawdzenie `narzedzia/sprawdz`: `ruff format --check`, `ruff check`, `pytest -q` (ok. 40 s) | `git config --unset core.hooksPath` |
| Panel podglądu | `.claude/launch.json` | serwer próbny na porcie 8786 z danymi w folderze tymczasowym, `autoVerify: false` | usuń wpis |
| Kontener narzędzi | `./zbuduj` (zaślepka) | nie dobrany: narzędzia z `.venv` projektu | `/nowy-projekt`, krok 4 |
| Wersja centrali | `.claude/centrala-wersja` | commit centrali, z którego pochodzi wzór; od niego `./aktualizuj-projekt` liczy zmiany | usuń plik (aktualizacje z centrali przestaną działać) |
| Dziennik decyzji | `docs/decyzje.md` | decyzje o aplikacji z powodem i odrzuconymi opcjami | — |

Historia:
- 2026-12-11: zdjęta blokada zapisu `CLAUDE.md` (był `chmod 444`) na prośbę użytkownika; poprawiona pułapka o starych modułach JS (pliki statyczne mają teraz `Cache-Control: no-cache`).
- 2026-12-13: start z centrali (opis wyżej).
- 2026-12-16: propozycja `.claude/do-centrali/uprawnienia-odczyt-mcp.md` – 6 narzędzi tylko do odczytu (panel podglądu, artefakty) w `permissions.allow`; wgrana 2026-12-26 (`9045557`).
- 2026-12-29: post-mortem: prośba o ręczny test tylko z opisem własnej próby agenta; tekst objaśniający na ekranie najwyżej jednym zdaniem, reszta pod „i” (`CLAUDE.md`, „Praca z kodem”). Propozycje dla centrali: `zadania-oddawane-mnie`, `uwagi-przegladu-bez-poprawki`.

## Zmiany z edytora

- 2026-12-26: uprawnienia: propozycja Claude'a – Agent często czyta stan panelu podglądu i artefaktów, a te narzędzia niczego nie zmieniają, więc pytanie o zgodę tylko przerywa pracę.

- 2026-12-20: aktualizacja z centrali c69a011 → d2e30c8, naniesione proste zmiany: 2 (dla agenta zostały: 3)

- 2026-12-13: aktualizacja z centrali 7ce0c3c → 5f42e77, naniesione proste zmiany: 2 (dla agenta zostały: 2)

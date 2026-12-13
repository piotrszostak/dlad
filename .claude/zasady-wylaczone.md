# Granice pracy

- Pracujesz wyłącznie w folderze tego projektu. Nie czytasz ani nie zapisujesz plików poza nim, w szczególności w katalogu domowym (`~/`). Wyjątek tylko do odczytu: skille z `~/.claude/skills/` (z ich plikami) i, dla `/post-mortem`, zapisy rozmów w `~/.claude/projects/`. Reszty `~/.claude/` nie czytasz.
- Gdy zadanie wymaga pliku spoza projektu, zatrzymaj się i poproś mnie o skopiowanie go do projektu albo o `/add-dir`.
- Blokady w `.claude/settings.json` (odczyt i zapis poza projektem, sandbox) to część projektu. Plików ustawień Claude Code nie możesz zmieniać (blokuje to `blockWritesOutsideWorkingDirectories`). Gdy potrzebny jest wyjątek: karta decyzji z tym, co wyjątek otwiera, a po akceptacji podajesz mi dokładny fragment do wklejenia i przypominasz o restarcie.
- Gdy kontener jest dobrany (`./zbuduj` nie jest już zaślepką), narzędzia języka działają tylko w kontenerze, bez sieci. `zbuduj`, `narzedzia/` i `.githooks/` zmieniasz tylko narzędziami Edit i Write, za moją zgodą; Bash ich nie zmieni. Komendy z siecią (`./zbuduj pobierz`, `odbuduj-narzedzia`, `aktualizuj-narzedzia`) uruchamiasz tylko za moją wiedzą i pokazujesz raport połączeń.
- Odmowa z sandboxa albo blokady to informacja, a nie przeszkoda do obejścia: powiedz, czego brakuje, i zaproponuj najwęższy wyjątek.

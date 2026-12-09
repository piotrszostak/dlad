# HANDOVER — dlad (2026-12-09)

## Gdzie jesteśmy
- Koordynator realizuje `PROMPT.md` według `ZADANIA.md`. Szczegóły zadań i decyzji: `PROGRESS.md`, `docs/decyzje.md`.
- W `main` scalone: T00–T16 (fale 0–3). `pytest -q`: 625 passed, `ruff check`: czysto, `shellcheck dlad`: czysto.
- **M1 działa**: `python -m app.cli download <link do albumu YT Music>` pobrał prawdziwy album (opus, podstawowe tagi, okładka, ReplayGain) do folderu testowego.
- Środowisko deweloperskie: `.venv/` (Python 3.14, kod zgodny z 3.12). Testy: `.venv/bin/python -m pytest -q`.
- Folder biblioteki użytkownika: `/home/ps/sync/downloads/fonoteka/` — testy na prawdziwej sieci rób z XDG w folderze tymczasowym, nie w tej bibliotece.

## Rekomendowany następny krok: T17 (integracja M2, koordynator)
1. CLI: przełączyć `app/cli.py::_build_preview` na `preview.create_preview` + `wait_settled`.
2. Zbadać MusicBrainz „niepewne” dla OK Computer (4 utwory różnią się o > 3 s od YT Music): porównanie długości w `app/metadata/musicbrainz.py` / łączenie w `app/metadata/merge.py`.
3. Uruchomić `uvicorn app.main:app --port 8765` (XDG w folderze tymczasowym), przejść w przeglądarce panelu podglądu: wklej link → podgląd → Pobierz → Kolejka na żywo → gotowe; „Pobieraj od razu”; teledysk → oficjalne audio. Sprawdzić tagi pobranych plików.
4. Pierwsza wersja `TESTY_RECZNE.md` (kroki M1, M2), `/code-review low`, pokaz M2 użytkownikowi.

## Potem
- Fala 5 (P): T18, T19, T20, T22, T23; fala 6: T21; 7: T24; 8: T25, T26 (T26 agent, który nie pisał kodu); 9: T27.
- Agenci: `model: opus`, `effort: medium`, `isolation: worktree`, prompt wg ZADANIA.md §5 + uwagi o venv i „nie formatuj .md”.

## Otwarte sprawy
- T24 doda `pot: {"enabled"}` do `GET /system/status` (UI już czyta).
- `icons.svg`: brak ikon kopiuj / w górę / log (T16 użył zastępczych).
- Okładki w tabeli `covers` nie wygasają.
- `library.find_duplicate` to atrapa (T14 ma własne zapytanie SQL) — T20.
- Worktree agentów w `.claude/worktrees/` (gałęzie scalone) można usunąć; w `agent-a0eb97…` jest niezacommitowany przeformatowany `ZADANIA.md` do odrzucenia.

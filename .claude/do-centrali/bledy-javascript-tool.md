---
rodzaj: skill
skill: post-mortem
cel: ogólne
dlaczego: Skrót sesji gubi przyczynę błędów, które narzędzie owija w ogólne „X failed”, więc w tabeli tarcia widać tylko nazwę narzędzia.
---

Zmiana w `scripts/session_digest.py`, funkcja `error_head` (zrobiona już w `~/.claude/skills/post-mortem/`, do przejęcia komendą `przejmij-globalne`).

- Nowy wzorzec `WRAPPER_CLAUSE`: pierwsze zdanie komunikatu kończy się słowem „failed” albo „error” (wielkość liter bez znaczenia).
- W takim przypadku głowa błędu obejmuje też następne zdanie, czyli właściwą przyczynę. Szuka go tą samą regułą końca zdania i tym samym minimum długości. Maskowanie ścieżek i liczb oraz limit `ERROR_HEAD_LIMIT` się nie zmieniają, więc powtórzenia dalej się grupują.
- Komunikat bez takiego opakowania wychodzi bez zmian.
- Przy okazji usunięty podwójny `import re` (ruff F811).

Test na stałych przykładach (centrala nie ma jeszcze testów tego skryptu, więc warto dodać je do `testy/`):

- „javascript_tool failed: TypeError: Cannot read properties of null” daje głowę zaczynającą się od „javascript_tool failed: TypeError”, nie dłuższą niż limit.
- Dwa komunikaty „actions[2] … failed: No element ref_14 found.” i „actions[5] … failed: No element ref_99 found.” dają tę samą głowę z „No element”.
- „File does not exist. Current dir is /x/y.” daje „File does not exist”, czyli wynik bez zmian.
- Samo „javascript_tool failed” zostaje bez zmian.

Na sesjach dlad z 2026-12-10–13 tabela pokazuje teraz przyczyny, np. „TypeError: Cannot read properties of…”, „The tab is loading a new page” i „ref map not initial…” zamiast samego „javascript_tool failed”.

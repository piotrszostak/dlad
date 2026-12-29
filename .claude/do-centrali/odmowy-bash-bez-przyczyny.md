---
rodzaj: skill
skill: post-mortem
cel: ogólne
dlaczego: Skrót sesji podaje przy odmowach tylko rodzaj i narzędzie, więc nie widać, na czym agent się odbija.
---

Do zbudowania w centrali: zmiana w `scripts/session_digest.py` i test na stałym przykładzie.

- Tabela „Tool denials” dostaje kolumnę z początkiem komunikatu odmowy, skracanym i maskowanym tak samo jak początek błędu (`error_head`). Odmowy grupują się wtedy także według przyczyny.
- Samej komendy skrypt nie wypisuje, bo może zawierać dane.
- Suma odmów i liczniki w tabeli sesji zostają bez zmian. Pusty albo nieznany komunikat daje wiersz jak dotąd, bez przerywania skryptu.
- Test: dwie odmowy z różnych przyczyn dają dwa wiersze, dwie z tej samej – jeden wiersz z liczbą 2.
- Po wgraniu: skrypt uruchomiony w dlad z `--since 2026-12-13` ma pokazać przyczyny 13 odmów Basha w 12 sesjach; wynik do pokazania użytkownikowi.

Pełny opis: `/home/ps/sandbox/dlad/.post-mortem/candidates/odmowy-bash-bez-przyczyny.md`.

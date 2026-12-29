---
rodzaj: zasada
cel: ogólne
dlaczego: przypomnienie o długiej rozmowie widzi tylko użytkownik, więc musi sam zlecać agentowi przekazanie.
---

Zadanie dla sesji centrali, nie linia do zasad: rozszerzyć hook `skrypty/globalne/hooks/dlugosc-sesji.js`, tak żeby po przekroczeniu 200 tys. tokenów (próg wybrany przez użytkownika) komunikat trafiał też do kontekstu agenta. Treść: dokończ bieżący krok, sprawdź i zacommituj, napisz `HANDOVER.md` skillem `przekazanie`, nie zaczynaj następnego kroku, poleć nową sesję z „dalej”.

Komunikat ma dotrzeć także w środku długiej tury, raz na przekroczenie progu, bez zatrzymywania pracy; przy błędzie hook milczy. Zdarzenia hooków (`PostToolUse`, `UserPromptSubmit` z `additionalContext`) trzeba sprawdzić w aktualnej dokumentacji. Przypomnienie dla użytkownika zostaje przy 150 tys. (założenie).

Sprawdzenie: testy hooka (poniżej progu cisza, po przekroczeniu jeden komunikat, błędny zapis daje ciszę), wpis przez `./wgraj-ogolne` i próba w prawdziwej sesji, że agent widzi komunikat.

Pełny opis: `/home/ps/sandbox/dlad/.post-mortem/candidates/przekazanie-przy-dlugiej-rozmowie.md`.

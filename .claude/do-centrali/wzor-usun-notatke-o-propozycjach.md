---
rodzaj: zasada
cel: wzór
dlaczego: Na końcu `CLAUDE.md` wzoru (commity centrali 0fe5b89, 5c62298, ddbd1dc „zasada z przepisy”) trafiło otwarte pytanie o budowę edytora zamiast zasady, więc każdy projekt dostanie je przy aktualizacji jako polecenie bez treści do wykonania.
---

Usunąć z `CLAUDE.md` wzoru te trzy linie z końca pliku (pod sekcją „Granice pracy”, bez nagłówka):

```
Propozycje ustawień tylko dla tego projektu (`cel: projekt`) oddzielić z nazwy od tych, które idą do centrali. Możliwości (do wyboru w centrali):
1. Osobny folder, np. `.claude/do-projektu/<krótka-nazwa>.md`, czytany przez edytor tak samo jak `do-centrali/`; zasady wzoru („Granice pracy”, „Moje zasady i skille”) i skill `/aktualizuj-projekt` wskazują go przy `rodzaj: ustawienie`, `cel: projekt`.
2. Folder zostaje, ale edytor pokazuje takie propozycje w osobnej sekcji „Zmiany tylko w tym projekcie”, a w raporcie agent mówi „propozycja ustawień projektu (edytor ją tylko wgrywa, nic nie idzie do centrali)”.
```

Sam pomysł (rozdzielić propozycje `cel: projekt` od tych dla centrali) to zadanie dla edytora centrali, nie zasada dla agentów w projektach: warto go przenieść do listy zadań centrali. W dlad ten tekst pominięto przy aktualizacji 865477c → ddbd1dc (wpis w `docs/decyzje.md` z 2026-12-22).

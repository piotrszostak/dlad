---
name: aktualizuj-projekt
description: Nanosi na projekt zmiany wzoru centrali od wersji zapisanej w projekcie, po przygotowaniu skryptem ./aktualizuj-projekt – każda zmiana do akceptacji, nic nie ginie.
disable-model-invocation: true
---

Wzór centrali zmienił się od założenia projektu. Skrypt centrali `./aktualizuj-projekt` (uruchamiany przez edytor centrali przyciskiem „Aktualizuj”) położył w `.centrala-aktualizacja/` (poza gitem):
- `stary/` – wzór z wersji projektu, `nowy/` – obecny wzór; w obu wstawione nazwa i ścieżki projektu, a pliki takie, jakie dostaje projekt na swoim poziomie (`.claude/poziom`): `.claude/settings.json` z ustawień poziomu, przy kontenerze także `claude-w-kontenerze` i `.claude/kontener/Containerfile`;
- `zmiany.txt` – zmienione pliki: `A` nowy, `M` zmieniony (też prawo wykonania), `D` usunięty;
- `historia.txt` – commity centrali z tymi zmianami (po co je zrobiono);
- `wersja` – nowa wersja centrali.

Niczego nie zmieniasz bez akceptacji. Zmiany projektu (opis aplikacji, kontener, bramka, własne zasady i wyjątki) zostają.

Brak `.centrala-aktualizacja/` → powiedz, że najpierw trzeba w edytorze centrali, w „Do zrobienia” (krok 3), kliknąć „Aktualizuj” przy tym projekcie (zapasowo: w terminalu, w folderze centrali, `./aktualizuj-projekt <ścieżka do tego projektu>`), i przerwij.

## 1. Porównanie (tylko odczyt)

Dla każdego wiersza `zmiany.txt` porównaj plik projektu ze `stary/` i `nowy/`:
- Projekt jak `nowy/` → już naniesione (np. edytorem centrali, który nanosi pliki nieruszane przez projekt); pomiń bez pytania.
- `M`, projekt jak `stary/` → podmiana w całości.
- `M`, projekt zmieniony → nanieś tylko różnicę `stary/` → `nowy/` w miejscu, które jej odpowiada. Fragment, który zmieniły obie strony, zestaw obok siebie. Zmiana zaślepki (`zbuduj`, bramka, `narzedzia/`), którą projekt zastąpił własnym plikiem (np. przez `/nowy-projekt`), zwykle nie dotyczy projektu: powiedz to.
- `claude-w-kontenerze` po zmianie zostaje wykonywalny (`chmod +x claude-w-kontenerze`).
- `M` albo `D`, projekt nie ma pliku → projekt go usunął; nie przywracasz bez pytania.
- `A` → dodanie; gdy projekt ma już plik o tej nazwie, porównanie jak przy `M`.
- `D`, projekt jak `stary/` → usunięcie; zmieniony → zostaje, chyba że zdecydujesz inaczej z użytkownikiem.

Przy każdej zmianie sprawdź w `historia.txt`, po co ją zrobiono, i podaj to jednym zdaniem.

Pliki, których nie zmienisz sam:
- `.claude/settings.json`: plików ustawień nie zmieniasz wcale. Przygotuj scalony fragment do wklejenia (klucz po kluczu, tablice łączone bez usuwania wpisów projektu) i powiedz, co każda zmiana otwiera albo zamyka.
- `.claude/hooks/`, `.claude/skills/`, `zbuduj`, `narzedzia/`, `.githooks/`: tylko narzędziami Edit i Write, za zgodą w oknie Claude Code (Bash ich nie zmieni). Nowy plik wykonywalny w tych miejscach: po zapisie podaj użytkownikowi komendę `chmod +x <plik>` do uruchomienia w terminalu.

## 2. Plan i akceptacja

Krótki plan pogrupowany: podmiany w całości, naniesione fragmenty, dodane i usunięte pliki, fragment ustawień do wklejenia, zmiany wymagające zgody w oknie, pominięte (z powodem). Każdy fragment zmieniony po obu stronach i każda zmiana izolacji to osobna karta decyzji. Uprzedź, że pominięta zmiana nie wróci przy następnej aktualizacji, bo ta liczy od nowej wersji.

## 3. Po akceptacji

1. Nanieś zmiany.
2. Sprawdź: testy i sprawdzenie projektu przechodzą jak przed zmianą; fragment ustawień po wklejeniu parsuje się jako JSON.
3. Przenieś `.centrala-aktualizacja/wersja` do `.claude/centrala-wersja`; dawny plik `.claude/starter-wersja` (sprzed zmiany nazwy na „centrala”) usuń (`git rm`). Usuń `.centrala-aktualizacja/` i wymień to w raporcie.
4. Wpis w `docs/decyzje.md` (wersja centrali przed i po, pominięte zmiany z powodem), wiersze w `.claude/MOJA-KONFIGURACJA.md`, gdy zmieniło się coś z mapy. Commit według zasad projektu.
5. Gdy zmieniły się ustawienia albo hooki: powiedz, że zadziałają po restarcie Claude Code w tym folderze, a potem, gdy `.claude/poziom` to `izolacja`, warto wpisać `/sprawdz-izolacje`.

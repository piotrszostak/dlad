# Test dlad na Windows (przez WSL2)

Instrukcja dla osoby z Windowsem 10 albo 11. Znajomość Linuxa nie jest potrzebna.

dlad pobiera muzykę z YouTube Music i układa ją w albumy. Działa na Linuxie, więc na Windows uruchamia się w WSL2, czyli Linuxie wbudowanym w Windows. Nikt jeszcze tego na Windows nie próbował i właśnie to sprawdza ten test.

**Potrzebne:** prawa administratora, kilka GB wolnego miejsca na dysku C, internet.

Przy każdym kroku zapisz **OK** albo **NIE** w tabeli na końcu. Gdy coś się nie uda, zrób zrzut ekranu i przejdź do „Raport”.

## Instalacja

**1. Zainstaluj Ubuntu.** Kliknij Start, wpisz `PowerShell`, wybierz **Uruchom jako administrator** i wklej:

```powershell
wsl --install -d Ubuntu
```

Uruchom komputer ponownie, jeśli Windows o to poprosi. Potem otwórz **Ubuntu** z menu Start. Zapyta o nazwę użytkownika (małe litery, bez spacji) i dwa razy o hasło. Podczas wpisywania hasła nic nie widać i tak ma być.

*Oczekiwane:* linia kończąca się znakiem `$`.

**2. Zainstaluj Dockera** (program, w którym działa dlad). W oknie Ubuntu wklej i podaj hasło z kroku 1:

```bash
sudo apt update && sudo apt install -y git docker.io docker-compose-v2
```

**3. Pozwól swojemu użytkownikowi korzystać z Dockera:**

```bash
sudo usermod -aG docker "$USER"
```

**4. Uruchom WSL ponownie.** W oknie PowerShell wklej komendę niżej (zamknie też inne okna WSL), a potem otwórz **Ubuntu** z menu Start:

```powershell
wsl --shutdown
```

W Ubuntu sprawdź, czy Docker działa:

```bash
docker info --format '{{.ServerVersion}}'
```

*Oczekiwane:* sam numer wersji, np. `29.1.3`.

**5. Pobierz dlad:**

```bash
git clone https://github.com/piotrszostak/dlad.git
```

**6. Zainstaluj dlad:**

```bash
DLAD_ENGINE=docker ./dlad/dlad install container
```

Padnie jedno pytanie, `Music library folder` albo `Folder biblioteki muzyki`. Wpisz ścieżkę niżej, a zamiast `NAZWA` podaj nazwę swojego folderu z `C:\Users`:

```text
/mnt/c/Users/NAZWA/Music/dlad
```

*Oczekiwane:* po kilku minutach `Done.` albo `Gotowe.`.

## Sprawdzenie

**7. Uruchom dlad:**

```bash
~/.local/bin/dlad up
```

Otwórz w przeglądarce Windows adres `http://127.0.0.1:8765`. Jeśli strona się nie otwiera, odczekaj 5 sekund i odśwież.

*Oczekiwane:* ekran dlad. Okno Ubuntu zostaw otwarte do końca testu.

**8. Sprawdź stan:**

```bash
~/.local/bin/dlad doctor
```

*Oczekiwane:* przy każdej pozycji `[OK]`.

**9. Pobierz krótki album.** W dlad wejdź w **Pobieranie** (**Downloads**), wklej link, poczekaj na listę 6 utworów i kliknij **Pobierz** (**Download**):

```text
https://music.youtube.com/browse/MPREb_qcBQFrhPGhz
```

*Oczekiwane:* 6 z 6 utworów pobranych. Zapisz, ile to trwało (na Linuxie około pół minuty).

**10. Znajdź pliki w Windows.** W Eksploratorze otwórz **Muzyka** → `dlad` → `Radiohead` → `Paranoid Android`. Jeśli folderu tam nie ma, wpisz w pasku adresu `C:\Users\NAZWA\Music\dlad`.

*Oczekiwane:* 6 plików `.opus` i `cover.jpg`. Plik otwiera się i gra (np. w VLC; domyślny odtwarzacz Windows może nie znać formatu opus).

**11. Posłuchaj w dlad.** Wejdź w **Biblioteka** (**Library**), otwórz album i włącz utwór.

*Oczekiwane:* słychać muzykę, widać okładkę.

**12. Zmień okładkę albumu** w Bibliotece na inną z listy.

*Oczekiwane:* nowa okładka w dlad i nowy `cover.jpg` w folderze. To sprawdza, czy dlad może zmieniać pliki na dysku Windows.

**13. Sprawdź ponowne uruchomienie.** W PowerShellu wpisz `wsl --shutdown`, otwórz Ubuntu i wklej:

```bash
~/.local/bin/dlad up
```

*Oczekiwane:* dlad znów się otwiera, a album jest w Bibliotece.

**14. Sprawdź, czy dlad nie zasypia.** Zostaw okno Ubuntu otwarte, nie używaj dlad przez 15 minut i odśwież stronę. Potem zamknij okno Ubuntu, odczekaj 2 minuty i odśwież jeszcze raz.

*Oczekiwane:* za pierwszym razem strona działa. Za drugim zapisz, czy działa: nie wiemy, co się stanie.

## Raport

W Ubuntu wklej tę komendę, znów z własną nazwą zamiast `NAZWA`:

```bash
{ cat /etc/os-release; uname -r; ~/.local/bin/dlad doctor; ~/.local/bin/dlad logs --tail 300; } > /mnt/c/Users/NAZWA/Desktop/dlad-raport.txt 2>&1
```

Na pulpicie pojawi się `dlad-raport.txt`. Jeśli go nie ma (np. pulpit jest w OneDrive), zamień `Desktop` na `Music`. Plik może zawierać nazwę użytkownika i tytuły pobranych albumów, więc przejrzyj go przed wysłaniem. Odeślij go razem z tabelą i zrzutami ekranu.

| Krok | OK / NIE | Uwagi |
|---|---|---|
| Wersja Windows (Start → `winver`) | | |
| 1. Ubuntu | | |
| 2–4. Docker | | |
| 5–6. Instalacja dlad | | |
| 7. Strona się otwiera | | |
| 8. `doctor` | | |
| 9. Pobranie, czas | | |
| 10. Pliki w Windows | | |
| 11. Odtwarzanie | | |
| 12. Zmiana okładki | | |
| 13. Ponowne uruchomienie | | |
| 14. Zasypianie | | |

## Usunięcie po teście

Usuń dlad. Na pytanie o dane i konfigurację odpowiedz `y`. Pobrana muzyka zostaje w folderze Muzyka:

```bash
~/.local/bin/dlad uninstall
```

Ubuntu usuń tylko wtedy, gdy zostało zainstalowane do tego testu. Komenda w PowerShellu **bezpowrotnie kasuje wszystko, co jest w Ubuntu**:

```powershell
wsl --unregister Ubuntu
```

## Co już sprawdzono bez Windowsa

2026-12-31, czyste Ubuntu 26.04 z systemd w kontenerze, Docker 29.1.3: kroki 2–9 komendami z tej instrukcji (kod z komputera autora, pobranie przez API, nie kliknięciem), ponowne uruchomienie i `uninstall` z zachowaniem danych. `/mnt/c` był tam zwykłym folderem linuksowym.

Tylko prawdziwy Windows pokaże: krok 1, otwarcie strony w przeglądarce Windows, zapis na dysk Windows (prawa i szybkość) oraz usypianie WSL.

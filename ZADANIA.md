# ZADANIA.md: plan pracy dla agentów

Plan dzieli projekt z `PROMPT.md` na zadania, które da się powierzyć pojedynczym agentom. Najpierw koordynator ustala kontrakty (T00), potem agenci pracują równolegle w falach, a koordynator scala i sprawdza.

## 1. Rola koordynatora (sesja główna)

1. Przeczytaj `PROMPT.md`, `CLAUDE.md` i ten plik. Jeśli nie podałem folderu biblioteki w pierwszej wiadomości, zapytaj o niego (jedyne pytanie przed startem). Sprawdź, że folder projektu jest repozytorium git; jeśli nie, wykonaj `git init`.
2. Wykonaj **T00 sam**. Kontrakty muszą być jednolite, zanim ktokolwiek zacznie pracę równoległą.
3. Dla każdej fali uruchom agentów równolegle, po jednym na zadanie, każdego we własnym worktree git (`isolation: worktree`), z promptem z sekcji 5.
4. Po zakończeniu agenta: przejrzyj diff (czy zmienia tylko swoje pliki i nie łamie twardych zasad z `CLAUDE.md`), scal do `main`, przenieś `progress/Txx.md` do `PROGRESS.md`, uruchom `pytest -q` i `ruff check` na całości. Przy konflikcie lub czerwonych testach odeślij zadanie temu samemu agentowi z opisem problemu.
5. Gdy agent zgłasza potrzebę zmiany kontraktu: zdecyduj, zmień kontrakt sam w osobnym commicie, powiadom agentów pracujących na nim.
6. Prowadź `PROGRESS.md` (stan zadań, decyzje, otwarte sprawy). Gdy kontekst sesji się kończy, `PROGRESS.md` ma wystarczyć do podjęcia pracy w nowej sesji.
7. Po każdym kamieniu milowym uruchom aplikację, pokaż mi, co działa, i poczekaj na moją reakcję tylko wtedy, gdy coś wymaga decyzji.
8. Nie zaczynaj zadań P przed kamieniem M2. Wyjątek: T06 (ReplayGain) w fali 1, bo jest mały, niezależny i potrzebny w finalizacji z T13.
9. Pilnuj decyzji użytkownika z `PROMPT.md`: pliki audio mają tylko podstawowe tagi, a aplikacja nie zapisuje tekstów, `.lrc` ani `.m3u8`. Diff, który dodaje inne tagi albo pliki, odsyłasz.

## 2. Kamienie milowe

| Kamień | Po zadaniach | Co mi pokazujesz |
|---|---|---|
| **M1** | T13 i jego zależności (T00–T06, T09, T10, T11) | `python -m app.cli download <link do albumu YT Music>` pobiera natywnie album w opus, m4a i mp3: poprawne nazwy, podstawowe tagi z YouTube Music (i nic więcej), kwadratowa okładka z miniatury, ReplayGain, archiwum działa. |
| **M2** | T14–T17 | Interfejs webowy od wklejenia linku do gotowego albumu: podgląd przyrostowy z okładką, metadane z MusicBrainz i Deezera, panel „Do sprawdzenia”, kolejka na żywo, ustawienia, oficjalne audio dla teledysków. **To jest wersja używalna.** |
| **M3** | T18–T19 | Okładki z kilku źródeł (Cover Art Archive, iTunes, Deezer, YouTube) jako kafelki, SponsorBlock, albumy w jednym filmie z rozdziałami, linki do kanałów. |
| **M4** | T20–T23 | Biblioteka (skan, zmiana folderu, odśwież metadane, kompletność, odsłuch), aktualizacja yt-dlp z interfejsu, tryb kontenerowy z Dockerem i Podmanem. |
| **M5** | T24–T27 | Furtka na tokeny PO, przegląd bezpieczeństwa, README, `TESTY_RECZNE.md`, odbiór końcowy. |

## 3. Fale i zależności

| Fala | Zadania (równolegle) | Priorytet |
|---|---|---|
| 0 | T00 (koordynator) | M |
| 1 | T01, T02, T03, T04, T05, T06, T07, T08 | M (T06: P, ale tani i niezależny) |
| 2 | T09, T10, T11, T12, T15 | M |
| 3 | T13, T14, T16 | M |
| 4 | T17 | M → **M1 po T13, M2 po T17** |
| 5 | T18, T19, T20, T22, T23 | P |
| 6 | T21 | P |
| 7 | T24 | L |
| 8 | T25, T26 | P |
| 9 | T27 (koordynator) | — |

T26 jest po T24, żeby przegląd bezpieczeństwa objął też furtkę na tokeny PO.

Zależności szczegółowe są przy każdym zadaniu. Zadanie zależy od **kontraktu** innego zadania (sygnatury z T00), a nie od jego implementacji, chyba że napisano inaczej. Do testów używaj atrap zgodnych z kontraktem.

## 4. Kontrakty (ustala T00, potem zamrożone)

T00 zamienia ten szkic na kod: `app/models.py`, sygnatury w modułach (ciała `raise NotImplementedError`), `app/migrations/001_core.sql`, lista endpointów w `app/api/` (atrapy zwracające 501). Szczegóły mogą się zmienić w T00; po T00 zmienia je tylko koordynator.

### 4.1 Modele (`app/models.py`)

```python
class Format(StrEnum): OPUS = "opus"; M4A = "m4a"; MP3 = "mp3"   # mp3 = V0
class LinkKind(StrEnum): YTM_ALBUM; PLAYLIST; VIDEO; CHANNEL
class AudioOrigin(StrEnum): OFFICIAL; VIDEO; CHAPTER
class LayoutMode(StrEnum): ALBUM; SINGLE; PLAYLIST         # sztywne struktury dla SINGLE i PLAYLIST
class Source(StrEnum): YTMUSIC; DEEZER; MUSICBRAINZ; ITUNES; YOUTUBE; USER

@dataclass
class TrackMeta:
    key: str                    # "<video_id>" albo "<video_id>#c<n>" dla rozdziału
    video_id: str
    chapter_index: int | None
    title: str
    artist: str
    duration_s: float | None
    track_number: int | None
    disc_number: int | None      # ustawiane tylko, gdy total_discs > 1
    mb_recording_id: str | None = None      # tylko w bazie aplikacji, nigdy w tagach
    origin: AudioOrigin = AudioOrigin.OFFICIAL
    original_video_id: str | None = None    # wklejony film, gdy wybrano inne audio
    chapter_start_s: float | None = None
    chapter_end_s: float | None = None
    sponsorblock_cut_s: float = 0.0
    playlist_position: int | None = None
    release: "ReleaseMeta | None" = None    # dla playlist: prawdziwy album utworu
    selected: bool = True
    name_override: str | None = None

@dataclass
class ReleaseMeta:
    album: str
    album_artist: str
    release_year: int | None
    total_tracks: int
    total_discs: int
    compilation: bool
    mb_release_id: str | None               # tylko w bazie aplikacji, nigdy w tagach
    mb_release_group_id: str | None         # j.w.
    tracks: list[TrackMeta]
    cover_url: str | None = None            # adres okładki u źródła; do przeglądarki trafia tylko przez covers.py
    # Celowo bez gatunku, wytwórni, pełnej daty i ISRC: pliki mają tylko podstawowe tagi.
    # Do tagów trafiają: title, artist, album, album_artist, track_number/total_tracks,
    # disc_number/total_discs (gdy > 1), release_year, compilation.

@dataclass
class ReleaseCandidate:                    # kandydat do wyboru w „Do sprawdzenia”
    source: Source
    ref: str                                # MBID wydania albo ID albumu w Deezerze
    album: str
    album_artist: str
    release_year: int | None
    total_tracks: int
    total_discs: int
    differences: list[str]                  # po polsku, np. „2 utwory więcej”

@dataclass
class MatchResult:
    status: Literal["confident", "uncertain", "not_found", "pending"]
    chosen: Source
    candidates: list[ReleaseCandidate]      # do wyboru w „Do sprawdzenia”
    reasons: list[str]                      # po polsku, do UI

@dataclass
class IssueAction: id: str; label: str      # np. "use_mb" / „Użyj MusicBrainz”
@dataclass
class Issue:
    id: str
    kind: Literal["audio_match", "release_match", "mismatch", "collision", "duplicate", "cover_low_res"]
    message: str
    actions: list[IssueAction]
    track_key: str | None = None
    resolved: str | None = None            # id wybranej akcji

@dataclass
class CoverCandidate:
    id: str; source: Source; width: int; height: int
    thumb_url: str                          # zawsze adres serwera aplikacji
    full_url: str                           # zawsze adres serwera aplikacji

@dataclass
class Preview:
    id: str
    url: str
    kind: LinkKind
    layout: LayoutMode
    release: ReleaseMeta | None             # None dla playlist
    playlist_name: str | None
    tracks: list[TrackMeta]
    match: MatchResult
    sources: dict[Source, dict]             # surowe streszczenie każdego źródła do porównania
    source_status: dict[Source, Literal["pending", "ok", "empty", "error"]]
    covers: list[CoverCandidate]
    chosen_cover: str | None
    issues: list[Issue]
    auto_ready: bool                        # MusicBrainz zakończony (także błędem) i brak nierozstrzygniętych spraw
    paths: dict[str, "PathResult"]          # track_key -> wynik nazewnictwa
    folder_override: str | None
    full_info_path: str | None              # wynik pełnej ekstrakcji pojedynczego filmu
    full_info_fetched_at: float | None
    created_at: float

@dataclass
class PathResult:
    rel_path: str                           # względem folderu docelowego, z rozszerzeniem
    problems: list[str]                     # np. „skrócono tytuł”, „usunięto znaki”
    collision: bool

@dataclass
class JobSpec:
    preview_id: str
    preset_id: str
    format: Format
    target_root: str                        # jeden z dozwolonych folderów
    template: str                           # już rozstrzygnięty (zestaw lub globalny)
    collision_policy: Literal["skip", "overwrite", "number"]
    sponsorblock: list[str] | None          # kategorie albo None (wyłączony)
    replaygain: bool
    ydl_extra: dict                         # już przefiltrowane przez białą listę
    selected_keys: list[str]

class JobState(StrEnum): QUEUED; DOWNLOADING; PROCESSING; TAGGING; DONE; ERROR; CANCELLED
class TrackState(StrEnum): QUEUED; DOWNLOADING; DOWNLOADED; TAGGED; DONE; SKIPPED; ERROR

@dataclass
class ProgressEvent:
    job_id: str
    track_key: str | None
    stage: str                              # "download" | "postprocess" | "tag" | "replaygain" | "move"
    percent: float | None
    speed_bps: float | None
    eta_s: float | None
    message: str | None
```

### 4.2 Pula procesów (`app/pool.py`)

```python
class WorkerPool:
    async def run(self, kind: str, payload: dict, *, job_id: str,
                  on_event: Callable[[dict], None]) -> dict
    async def cancel(self, job_id: str) -> None          # zabija całą grupę procesów zadania
    async def helper(self, fn: str, payload: dict) -> dict   # stały proces pomocniczy
    async def recycle(self) -> None                       # po aktualizacji yt-dlp
    async def versions(self) -> dict                      # {"yt_dlp": ..., "yt_dlp_ejs": ..., "source": "pylib"|"base"}
```

Rodzaje zadań w procesie roboczym (`kind`): `extract_flat`, `extract_full`, `download_track`, `download_chapters`, `channel_list`. Funkcje procesu pomocniczego (`fn`): `naming.build_paths`, `naming.preview_template`, `naming.sanitize_component`. Wyjątki z procesu wracają jako `{"error": {"code": ..., "message_pl": ..., "detail": ...}}`; kody błędów (np. `bot_check`, `http_403`, `geo`, `login_required`, `no_js_runtime`, `no_ffmpeg`, `no_space`, `rate_limited`) są listą w `models.py`.

### 4.3 Nazewnictwo (`app/naming.py`, tylko w procesie pomocniczym)

```python
def build_paths(*, layout: LayoutMode, release: ReleaseMeta | None, tracks: list[TrackMeta],
                template: str, ext: str, playlist_name: str | None,
                folder_override: str | None, existing: set[str],
                collision_policy: Literal["skip", "overwrite", "number"] = "skip"
                ) -> dict[str, PathResult]
# "number": build_paths sam wybiera wolną nazwę „… (2).ext” w granicach limitów długości
# layout SINGLE: album_artist = pierwszy wykonawca utworu; PLAYLIST: bez szablonu, numer = playlist_position
def preview_template(template: str) -> list[str]   # przykłady: album 1-płytowy, 2-płytowy, bez roku
def sanitize_component(text: str) -> str
```

### 4.4 Szyna zdarzeń i SSE (`app/events.py`)

- Tematy: `preview:<id>`, `job:<id>`, `queue`, `system`.
- `publish(topic, type, data)`; zdarzenia z jednego tematu łączone tak, by wychodziły najwyżej 4 na sekundę (ostatni stan wygrywa, zdarzenia typu `done` i `error` nigdy nie są gubione).
- `GET /api/events?topics=…` (EventSource).
- Typy zdarzeń: `preview.updated` (pełny `Preview`), `job.progress` (`ProgressEvent`), `job.state`, `queue.changed`, `system.update_available`, `system.brake` (hamulec: przyczyna, czas do końca).

### 4.5 REST (`/api`, wszystkie zmieniające stan z CSRF)

| Metoda i ścieżka | Właściciel | Opis |
|---|---|---|
| `POST /preview` `{url}` | T14 | tworzy podgląd, zwraca `{id}`; dane przez SSE i `GET`. Link do kanału: 409 `{"code": "is_channel"}` (UI przechodzi wtedy do `POST /channels`) |
| `GET /preview/{id}` | T14 | aktualny `Preview` |
| `PATCH /preview/{id}` | T14 | poprawki: pola albumu, zaznaczenie, nazwy, folder, rozstrzygnięcie sprawy, okładka |
| `POST /jobs` `{preview_id, preset_id, format, target_root, overrides}` | T13 | tworzy zadanie |
| `GET /jobs?state=&q=&cursor=` | T13 | lista zadań (w toku, gotowe, błędy); z `q` i `cursor` służy też jako historia pobrań w Bibliotece |
| `POST /jobs/{id}/cancel`, `/retry` | T13 | |
| `POST /jobs/retry-failed`, `DELETE /jobs?state=done|error` | T13 | |
| `GET /jobs/{id}/log` | T13 | log zadania (tekst) |
| `POST /queue/start`, `PUT /queue/autostart`, `POST /queue/resume` | T13 | resume = zwolnienie hamulca |
| `GET/PUT /settings`, `POST /settings/template-preview` | T08 | |
| `GET/POST/PUT/DELETE /presets…` | T08 | |
| `POST /settings/cookies` (plik), `DELETE /settings/cookies` | T08 | |
| `GET /system/status` | T08 | to samo co `doctor` + tryb instalacji + foldery |
| `POST /system/update`, `GET /system/update` | T22 | |
| `GET /covers/{id}/thumb`, `GET /covers/{id}/full` | T11 | miniatura WebP 300 px i pełny obraz z pamięci podręcznej (plik `app/api/covers.py`) |
| `POST /covers/search` `{artist, album, preview_id?}` | T18 | plik `app/api/cover_sources.py` |
| `POST /covers/from-url`, `POST /covers/upload` | T18 | j.w. |
| `POST /channels` `{url}` | T19 | albumy i single kanału jako kafelki (plik `app/api/channels.py`) |
| `GET /library/folders?q=` | T20 | podpowiedzi istniejących folderów i pisowni wykonawców; do czasu T20 odpowiada 501, a UI po prostu nic nie podpowiada |
| `GET /library`, `GET /library/{id}`, `POST /library/scan` | T20 | lista z kursorem, wyszukiwaniem i filtrem |
| `POST /library/{id}/move`, `/refresh`, `/refresh/apply`, `/completeness`, `/cover`, `/open` | T20 | |
| `DELETE /library/{id}/archive` | T20 | |
| `GET /library/{id}/tracks/{track_id}/audio` | T20 | z obsługą `Range` |

Router w pliku zadania może obsługiwać ścieżki z innym prefiksem niż nazwa pliku (np. `app/api/updates.py` obsługuje `/system/update`). Jedna ścieżka ma zawsze dokładnie jednego właściciela.

### 4.6 Baza danych

`001_core.sql` (T00) zawiera tabele czytane przez kilka zadań:

- `settings(key PK, value JSON)`, `presets(id PK, name, data JSON, builtin, position)`,
- `previews(id PK, url, data JSON, created_at, updated_at)`,
- `jobs(id PK, preview_id, spec JSON, state, error, log_path, created_at, started_at, finished_at)`,
- `job_tracks(job_id, track_key, state, tmp_path, final_path, error_code, error_message, attempts, PK(job_id, track_key))`,
- `archive(video_id, chapter_index INTEGER NOT NULL DEFAULT -1, format, path, album_id, downloaded_at, PK(video_id, chapter_index, format))` (-1 = brak rozdziału, bo NULL w kluczu głównym SQLite źle się sprawdza),
- `library_albums(id PK, folder_path UNIQUE, layout 'album'|'single'|'playlist', album_artist, album, release_year, mb_release_id, mb_release_group_id, formats JSON, cover_path, origin 'dlad'|'scan', needs_review, review_reasons JSON, downloaded_at)` (jeden folder = jeden wpis, także gdy leżą w nim pliki w kilku formatach; `formats` to lista, np. `["opus", "mp3"]`),
- `library_tracks(id PK, album_id, path UNIQUE, format, disc, track, title, artist, duration_s, video_id, chapter_index, mb_recording_id)`.

Przydział numerów migracji: `002` T02 (pamięć podręczna HTTP), `003` T13, `004` T20, `005` T11 (okładki: pamięć podręczna i miniatury), `006` T22 (stan aktualizacji). Zadanie bez przydziału nie dodaje migracji.

### 4.7 Okładki: podstawa (`app/covers.py`, T11)

```python
async def register_remote(url: str, source: Source) -> CoverCandidate
    # adres z zaufanego źródła (YT Music, Deezer, iTunes, Cover Art Archive), pobierany przez fetch.py;
    # wymiary z nagłówka obrazu, miniatura WebP 300 px, wszystko w pamięci podręcznej
async def register_bytes(data: bytes, source: Source) -> CoverCandidate   # po verify_uploaded_image
async def full_image(cover_id: str) -> Path       # pełny obraz w pamięci podręcznej (pobiera, gdy brak)
def square_jpeg(src: Path, dst: Path, *, max_px: int = 1400) -> None       # przycięcie do środka, JPEG
```

### 4.8 Rozszerzenia interfejsu (T15)

Frontend nie ma kroku budowania, a kilka zadań dokłada elementy do cudzych ekranów. Żeby nie edytowały cudzych plików:

- `app.js` przy starcie importuje dynamicznie stałą listę modułów: `download`, `queue`, `settings`, `library`, `covers`, `channel`, `update`. Brak pliku (404) jest cichy, więc moduł późniejszego zadania zaczyna działać po scaleniu bez zmian w `app.js`.
- `ui.js` udostępnia `registerSlot(slot, render)`; ekran właściciela wywołuje `renderSlots(slot, container, ctx)`. Sloty: `download.details` (okładki, SponsorBlock), `download.preview` (rozdziały), `download.link` (kanał), `settings.sections` (aktualizacje, tokeny PO), `app.banner` (komunikat o aktualizacji).
- Style ekranu w osobnym pliku `app/static/css/<moduł>.css`, ładowanym przez `ui.loadCss('<moduł>')`. Wspólne style w `style.css` (właściciel T15).

## 5. Szablon promptu dla agenta

Koordynator wkleja to (z podstawionymi wartościami) przy uruchamianiu agenta:

```
Jesteś agentem realizującym zadanie {ID} „{nazwa}” w projekcie dlad.
1. Przeczytaj CLAUDE.md (zasady są wiążące), w PROMPT.md sekcje: {sekcje},
   w ZADANIA.md sekcję 4 (Kontrakty) i opis zadania {ID}.
2. Pracuj na gałęzi task/{ID}-{slug} w swoim worktree. Zmieniaj tylko pliki z listy zadania.
3. Kontrakt traktuj jako zamrożony. Jeśli nie wystarcza, zrób najprostsze obejście
   wewnątrz swoich plików i opisz potrzebę w raporcie.
4. Zanim użyjesz opcji yt-dlp lub parametru zewnętrznego API, sprawdź go w aktualnej
   dokumentacji i zostaw komentarz ze źródłem.
5. Na koniec: `pytest -q` i `ruff check` zielone dla całego repozytorium, commit
   „{ID}: …”, sekcja w progress/{ID}.md i raport końcowy według CLAUDE.md.
```

## 6. Zadania

Format: **zależy od** (kontrakt / implementacja), **pliki**, **zakres**, **testy**, **gotowe gdy**. Rozmiar: S (do ~300 linii), M (~300–800), L (powyżej).

---

### T00 Szkielet i kontrakty · M · fala 0 · koordynator · M

- **Pliki:** całe repozytorium (pierwszy commit), `pyproject.toml`, `progress/` (pusty, z `.gitkeep`), `app/models.py`, `app/config.py`, `app/db.py`, `app/migrations/001_core.sql`, atrapy wszystkich modułów z sygnaturami, `app/main.py` z automatyczną rejestracją routerów z `app/api/`, `tests/conftest.py`, `tests/test_isolation.py`, `PROGRESS.md`, `.gitignore`.
- **Zakres:**
  - struktura katalogów z `PROMPT.md`, zależności (fastapi, python-multipart (wymagany przez FastAPI do wgrywania plików: cookies, okładki), uvicorn, httpx, mutagen, Pillow, ytmusicapi, yt-dlp[default,secretstorage], pytest, ruff), `requires-python = ">=3.12"`,
  - `config.py`: ścieżki XDG, odczyt konfiguracji skryptu (format pliku konfiguracji: TOML; pola: `mode`, `port`, `library`, `folders`, `mb_contact`), `DLAD_PORT`,
  - `db.py`: połączenie WAL, uruchamianie migracji w kolejności, wersja schematu,
  - kontrakty z sekcji 4 jako kod,
  - `test_isolation.py`: import `app.main` nie ładuje `yt_dlp`; test uruchamia **świeży interpreter** (`subprocess` z `sys.executable`), bo w tym samym procesie pytest `yt_dlp` może już być w `sys.modules` po testach `naming.py`,
  - `app/static/`: pusty szkielet zgodny z 4.8 (T15 wypełnia), żeby `main.py` miał co serwować,
  - fixture `sine_files` w `conftest.py` (ffmpeg generuje 3 s sinusa w opus, m4a, mp3; pomijana, gdy brak ffmpeg).
- **Gotowe gdy:** `pytest -q` zielone (testy atrap), `uvicorn app.main:app` startuje, każdy endpoint z 4.5 odpowiada 501.

---

### T01 Ścieżki i folder tymczasowy · S · fala 1 · M

- **Zależy od:** T00.
- **Pliki:** `app/paths.py`, `tests/test_paths.py`.
- **Zakres:** lista dozwolonych folderów z `config.py`; `ensure_allowed(path)` po `resolve()` z odrzuceniem dowiązań wychodzących poza dozwolone foldery; `safe_join(root, rel)`; `atomic_move(src, dst)` (rename na tym samym systemie plików, inaczej kopia pod tymczasową nazwą + rename + usunięcie źródła); `safe_unlink`; `tmp_dir_for(target_root, job_id)` z regułą nośników wymiennych (sysfs `removable`, `/run/media`, `/media`, systemy plików `vfat`, `exfat`, `ntfs`, `fuseblk`; odczyt z `/proc/self/mountinfo`); `free_space(path)`; sprzątanie osieroconych `.dlad-tmp` starszych niż 7 dni.
- **Testy:** `../` w każdej pozycji, ścieżki bezwzględne w `rel`, dowiązania do `/etc` i do innego dozwolonego folderu, przeniesienie między systemami plików (atrapa), wybór folderu tymczasowego na sztucznym `mountinfo`.
- **Gotowe gdy:** żadna funkcja nie przepuszcza ścieżki spoza dozwolonych folderów i folderu danych.

---

### T02 Sieć: pobieranie, limity, pamięć podręczna, SSRF · M · fala 1 · M

- **Zależy od:** T00. **Migracja:** `002`.
- **Pliki:** `app/fetch.py`, `app/migrations/002_http_cache.sql`, `tests/test_fetch.py`.
- **Zakres:**
  - asynchroniczny klient `httpx` z User-Agentem aplikacji (dla MusicBrainz `dlad/<wersja> ( <kontakt> )`),
  - limity na hosta (MusicBrainz 1/s globalnie, iTunes ok. 20/min, Deezer 50/5 s, Cover Art Archive łagodnie, PyPI łagodnie), z kolejką zamiast odrzucania,
  - pamięć podręczna z TTL według rodzaju (`metadata` 30 dni, `cover` 90, `search` 1), odpowiedzi JSON w SQLite, obrazy w plikach,
  - `fetch_untrusted_image(url)`: tylko http/https, rozwiązanie DNS, odrzucenie adresów niepublicznych (lista z `PROMPT.md` → Bezpieczeństwo), połączenie do sprawdzonego IP z zachowaniem SNI i `Host` (w httpx np. rozszerzenie zapytania `sni_hostname`; sprawdź w dokumentacji), najwyżej 3 przekierowania z ponowną kontrolą, limit 20 MB liczony w trakcie, 15 s, weryfikacja w Pillow z limitem pikseli, ponowny zapis jako JPEG,
  - `verify_uploaded_image(bytes)`: te same kontrole dla wgranych plików.
- **Testy:** atrapa resolvera DNS: adres prywatny, IPv6 lokalny, IPv4 zapisany jako IPv6, CGNAT, przekierowanie na adres prywatny, rebinding (pierwsze rozwiązanie publiczne, drugie prywatne → połączenie i tak idzie do pierwszego), przekroczenie rozmiaru bez nagłówka `Content-Length`, plik niebędący obrazem; limity czasu na sztucznym zegarze; wygasanie pamięci podręcznej.

---

### T03 Nazewnictwo · M · fala 1 · M

- **Zależy od:** T00.
- **Pliki:** `app/naming.py`, `tests/test_naming.py`, `tests/fixtures/naming/*.json`, `tests/record/naming.py`.
- **Zakres:** kontrakt 4.3; `evaluate_outtmpl` na danych połączonych, tylko z polami podstawowymi; wartości pól czyszczone przed wstawieniem (`/` w wartości nie tworzy folderu); `disc_number` tylko dla wielu płyt; sztywne struktury `SINGLE` i `PLAYLIST` (bez `.m3u8`); reguły Windows z yt-dlp (zarezerwowane nazwy, końcowe kropki i spacje); limity: 255 bajtów na człon, 200 znaków na ścieżkę względną; skracanie: tytuł, potem album, potem folder wykonawcy, z zachowaniem numeru i rozszerzenia; `folder_override` i `name_override` też przechodzą czyszczenie i limity; wykrywanie kolizji z `existing` i polityka `number`.
- **Fixtures:** zapisane `ReleaseMeta`/`TrackMeta` w JSON (szablon działa na danych połączonych); `tests/record/naming.py` dodatkowo zbiera z `yt-dlp --dump-json` prawdziwe trudne tytuły jako przypadki czyszczenia.
- **Testy:** album 1- i 2-płytowy, brak roku (szablon z rokiem bez nawiasu), singiel dopasowany i niedopasowany, playlista, gość w tytule i w wykonawcy, polskie znaki przy limicie bajtów, emoji, `CON`, `..`, `/` w tytule, bardzo długa nazwa wykonawcy, „dodaj numer” przy limicie długości, trzy gotowe szablony.

---

### T04 Pula procesów i proces roboczy · M · fala 1 · M

- **Zależy od:** T00.
- **Pliki:** `app/pool.py`, `app/worker/entry.py`, `tests/test_pool.py`.
- **Zakres:** kontrakt 4.2; `spawn`; każdy proces zadania w nowej grupie procesów (`os.setsid` na starcie) i anulowanie przez `killpg` (najpierw SIGTERM, po 3 s SIGKILL); kolejka zdarzeń z procesu z dławieniem po stronie serwera; proces pomocniczy uruchamiany przy starcie i odtwarzany po awarii; wybór wersji yt-dlp w `entry.py` (para z `pylib/<wersja>` albo bazowa, nowsza wygrywa, przy błędzie importu bazowa + ostrzeżenie); wyłączenie ładowania wtyczek z katalogów użytkownika; `recycle()` czeka na zakończenie trwających zadań na starej wersji.
- **Testy:** atrapy zadań (bez yt-dlp): postęp, wynik, wyjątek → kod błędu, anulowanie procesu z dzieckiem `sleep` (dziecko też ginie), awaria procesu pomocniczego i jego odtworzenie, wybór wersji na sztucznym `pylib`.

---

### T05 Tagowanie i okładka · M · fala 1 · M

- **Zależy od:** T00.
- **Pliki:** `app/tagging.py`, `tests/test_tagging.py`.
- **Zakres:** zapis i odczyt **tylko podstawowych tagów** z `PROMPT.md` → „Tagi i okładka” dla opus (Vorbis comments, okładka jako `METADATA_BLOCK_PICTURE`), m4a (atomy MP4) i mp3 (ID3v2.4); przed zapisem usunięcie wszystkich innych tagów z pliku (zostają tylko pola podstawowe, okładka i ReplayGain); `write_replaygain(path, values)` dla T06 (tylko te pola, bez ruszania reszty); okładka: osadzenie gotowego kwadratowego JPEG (przycina `covers.square_jpeg` z T11; w testach atrapa) i `cover.jpg` tylko dla układu `ALBUM`; `read_tags(path)` używane też przez skan biblioteki: pola podstawowe plus identyfikatory MusicBrainz, jeśli inny program je zapisał (tylko odczyt).
- **Testy:** na `sine_files`: zapis, odczyt, kompilacja i „Various Artists”, nadpisanie tagów bez duplikatów, plik z obcymi tagami (gatunek, komentarz, ISRC, tekst) → po zapisie zostają tylko pola podstawowe, brak `cover.jpg` dla `SINGLE` i `PLAYLIST`.

---

### T06 ReplayGain · S · fala 1 · P

- **Zależy od:** T00.
- **Pliki:** `app/replaygain.py`, `tests/test_replaygain.py`.
- **Zakres:** algorytm z `PROMPT.md` → ReplayGain; `measure_track(path)`, `measure_album(paths)` (ffmpeg `ebur128=peak=true`, album przez `concat`), `apply(paths, results, format, layout)` zapisuje tagi przez `tagging.write_replaygain` (tylko funkcje publiczne T05; w testach atrapa, jeśli T05 nie jest scalone); tagi albumowe tylko dla `ALBUM`.
- **Testy:** sinus o znanej głośności → oczekiwane wartości z tolerancją; R128 w Q7.8; plik opus z niezerowym „output gain” w nagłówku → R128 nie liczy go podwójnie; album z dwóch utworów o różnej głośności ≠ średnia; `SINGLE` bez tagów albumowych.

---

### T07 Skrypt `dlad`: tryb natywny · M · fala 1 · M

- **Zależy od:** T00 (format konfiguracji).
- **Pliki:** `dlad`, `packaging/dlad.service`, `tests/test_dlad_script.bats` albo `tests/test_dlad_script.py` (uruchamianie skryptu z atrapami `pacman`, `systemctl`).
- **Zakres:** `install native`, `up`, `down`, `logs`, `update`, `doctor`, `folder add|remove|list` (z restartem `dlad.service`, jeśli działa), `autostart on|off`, `uninstall` dla trybu natywnego; szkielet rozgałęzienia na tryb kontenerowy (komunikat „jeszcze niedostępne”, implementacja w T23); pytanie o folder biblioteki i opcjonalny kontakt MusicBrainz; `doctor` z kolorowym statusem (Deno ≥ 2.3.0).
- **Testy:** `shellcheck`; scenariusze z atrapami poleceń: brak pakietów (pokazuje polecenie `pacman`, nie uruchamia), `folder add` na nieistniejącym i niezapisywalnym folderze, `uninstall` z odpowiedzią „nie” zostawia dane.

---

### T08 API: szkielet, bezpieczeństwo HTTP, SSE, ustawienia · M · fala 1 · M

- **Zależy od:** T00.
- **Pliki:** `app/security.py`, `app/events.py`, `app/settings.py`, `app/api/settings.py`, `app/api/system.py`, `tests/test_security.py`, `tests/test_events.py`, `tests/test_settings.py`.
- **Zakres:** middleware `Host` (z portem zewnętrznym), `Origin` i CSRF (ciasteczko `dlad_csrf`: `SameSite=Strict`, bez `HttpOnly`, ustawiane przy `GET /`; token w nagłówku `X-CSRF-Token`), nagłówki z `PROMPT.md`; serwowanie `static/` z poprawnymi typami MIME (`.js` jako `text/javascript`, bo moduły ES tego wymagają); szyna zdarzeń 4.4; ustawienia i zestawy (dwa wbudowane, dziedziczenie szablonu); biała lista opcji yt-dlp z kontrolą typów (`validate_ydl_extra`); cookies: zapis `0600`, usunięcie, nigdy w odpowiedzi; `GET /system/status` (wersje przez `pool.versions()`, ffmpeg, Deno, zapisywalność folderów).
- **Testy:** obcy `Host`, obcy `Origin`, brak tokenu, token nie z ciasteczka, poprawne zapytanie; CSP na stronie głównej; dławienie SSE; opcje spoza białej listy i złych typów; dziedziczenie szablonu.

---

### T09 Pobieranie przez yt-dlp · M · fala 2 · M

- **Zależy od:** T04 (implementacja), T00.
- **Pliki:** `app/worker/extract.py`, `app/worker/download.py`, `tests/test_download_opts.py`, `tests/fixtures/ytdlp/*.json`, `tests/record/ytdlp.py`.
- **Zakres:** `extract_flat`, `extract_full` (zapis info do pamięci podręcznej z czasem pobrania), `download_track` (selektory formatu, `FFmpegExtractAudio` z przepakowaniem dla opus i m4a, V0 dla mp3, informacja `reencoded`), hooki postępu, ponawianie z rosnącym odstępem, limit prędkości, cookies, klasyfikacja błędów do kodów z 4.2 z polskimi komunikatami; bez zakazanych opcji z `PROMPT.md`. Rozdziały, SponsorBlock i kanały robi T19 (zostaw punkty zaczepienia).
- **Testy:** budowanie słownika opcji dla każdego formatu (bez sieci), mapowanie przykładowych komunikatów błędów yt-dlp na kody, wybór formatu na zapisanych listach formatów.

---

### T10 YouTube Music: rozpoznawanie linków, podgląd albumu, oficjalne audio · M · fala 2 · M

- **Zależy od:** T00, T02 (pamięć podręczna, kontrakt).
- **Pliki:** `app/metadata/ytmusic.py`, `app/links.py`, `tests/test_links.py`, `tests/test_ytmusic.py`, `tests/fixtures/ytmusic/*`, `tests/record/ytmusic.py`.
- **Zakres:** rozpoznawanie typu linku i domen; album YT Music → `ReleaseMeta` (lista, długości, rok, adres okładki w największym rozmiarze); film → wyszukanie utworu typu „song” z dopasowaniem wykonawcy, tytułu i długości ±3 s, odrzucanie live/remix/sped up/cover/lyric video, chyba że są w oryginale; `track_release(video_id)`: prawdziwy album utworu z playlisty (pola podstawowe, `None`, gdy się nie da); ytmusicapi w wątkach; wynik w pamięci podręcznej.
- **Testy:** wszystkie warianty linków (też `m.`, `youtu.be`, parametry `si=`, `list=`), obca domena; dopasowanie na zapisanych wynikach wyszukiwania, w tym przypadki z wersją live i z gościem.

---

### T11 Deezer i okładki: podstawa · M · fala 2 · M

- **Zależy od:** T02 (kontrakt). **Migracja:** `005`.
- **Pliki:** `app/metadata/deezer.py`, `app/covers.py`, `app/api/covers.py`, `app/migrations/005_covers.sql`, `tests/test_deezer.py`, `tests/test_covers.py`, `tests/fixtures/deezer/*`, `tests/record/deezer.py`.
- **Zakres:**
  - Deezer: wyszukanie albumu, album z listą utworów (rok, numery płyt, długości, adres okładki `cover_xl`); 2–3 zapytania na album, bez zapytań o pojedyncze utwory; wynik jako `ReleaseMeta` i `ReleaseCandidate`,
  - okładki (kontrakt 4.7): rejestracja obrazu z zaufanego adresu lub z bajtów, wymiary, miniatura WebP 300 px, pełny obraz w pamięci podręcznej, `square_jpeg`; endpointy `GET /covers/{id}/thumb` i `/full`.
- **Testy:** parsowanie zapisanych odpowiedzi Deezera, brak wyników, album dwupłytowy, budżet zapytań (≤ 3); miniatura i przycięcie 16:9 → kwadrat; nieznane `id` → 404.

---

### T12 MusicBrainz i ocena dopasowania · M · fala 2 · M

- **Zależy od:** T02 (kontrakt).
- **Pliki:** `app/metadata/musicbrainz.py`, `tests/test_musicbrainz.py`, `tests/fixtures/musicbrainz/*`, `tests/record/musicbrainz.py`.
- **Zakres:** wyszukanie wydania, wstępny wybór kandydatów po wyszukiwaniu, pobranie najwyżej 3 kandydatów (`inc=…` z `PROMPT.md`), budżet najwyżej 4 zapytania; ocena „pewne / niepewne / brak” według reguły z `PROMPT.md` (z odjęciem SponsorBlock); kandydaci z tej samej grupy wydań przy innej liczbie utworów (z wyników wyszukiwania, a gdy ich brak, jedno zapytanie o wydania grupy w ramach limitu 4); mapowanie na `ReleaseMeta` (tylko pola podstawowe i identyfikatory do bazy) z wykonawcą albumu (pierwszy z kilku, „Various Artists” + kompilacja); `fetch_release(mbid)` do „Odśwież” i „Kompletność”.
- **Testy:** album pewny, deluxe z bonusami (kandydaci z grupy wydań), inny wykonawca o tym samym tytule, różnica długości 4 s, składanka, album dwupłytowy; licznik zapytań nigdy > 4.

---

### T13 Kolejka, archiwum, finalizacja, CLI · L · fala 3 · M

- **Zależy od:** T01, T03, T04, T05, T06, T09, T10, T11 (implementacja; wszystkie są w falach 1–2, więc są scalone przed falą 3). **Migracja:** `003`.
- **Pliki:** `app/jobs.py`, `app/api/jobs.py`, `app/cli.py`, `app/migrations/003_jobs.sql`, `tests/test_jobs.py`.
- **Zakres:** stany z 4.1; harmonogram (1–2 albumy, 3 utwory równolegle); start automatyczny / ręczny; archiwum z kluczem (video_id, chapter_index, format) i regułą „brak pliku = niepobrany”; kontrola miejsca na dysku; hamulec na `bot_check` i `rate_limited`; finalizacja albumu: czekanie na metadane (z limitem czasu), `naming.build_paths` (z polityką kolizji), okładka (`covers.full_image` + `covers.square_jpeg`), podstawowe tagi, ReplayGain, przeniesienie przez `paths.atomic_move`, `cover.jpg` tylko dla `ALBUM`, wpis do archiwum i `library_*` (jeden wpis na folder, lista formatów), sprzątanie folderu tymczasowego; na dysk trafiają tylko pliki audio i `cover.jpg`; wznawianie po restarcie; log zadania w pliku, czyszczenie logów po 30 dniach; `GET /jobs` z wyszukiwaniem i kursorem (historia); `python -m app.cli download <url> [--format]`. CLI w T13 składa minimalny `Preview` z danych T10 (T14 powstaje równolegle) i dalej idzie tą samą ścieżką co API; w T17 koordynator przełącza CLI na `preview.py`.
- **Testy:** atrapa puli: album z jednym nieudanym utworem kończy się z „Do sprawdzenia”, anulowanie w trakcie, wznowienie po restarcie (gotowe utwory nie są pobierane ponownie), archiwum w tym samym i innym formacie (ten sam folder → jeden wpis w `library_albums` z dwoma formatami), brak pliku, hamulec, brak miejsca, singiel i playlista bez `cover.jpg`.

---

### T14 Podgląd przyrostowy, łączenie metadanych, „Do sprawdzenia” · L · fala 3 · M

- **Zależy od:** T10, T11, T12 (implementacja), T03 (przez `pool.helper`), T08 (szyna zdarzeń).
- **Pliki:** `app/preview.py`, `app/metadata/merge.py`, `app/api/preview.py`, `tests/test_merge.py`, `tests/test_preview.py`.
- **Zakres:** `POST /preview` od razu tworzy podgląd z YT Music (albo płaskiej ekstrakcji / pełnej dla pojedynczego filmu) i wysyła go przez SSE; link do kanału → 409 `is_channel`; równolegle Deezer, potem MusicBrainz; łączenie tylko pól podstawowych z pierwszeństwem MusicBrainz → Deezer → YT Music; rozbieżności do porównania; wszystkie sprawy z `PROMPT.md` jako `Issue` z akcjami (także `cover_low_res`); ostrzeżenie o duplikacie (z `library_*`); dla playlist albumy utworów z `ytmusic.track_release` w tle; przeliczanie ścieżek po każdej zmianie; `PATCH` z poprawkami; `auto_ready` = MusicBrainz zakończony (także błędem) i brak nierozstrzygniętych spraw; okładki z YT Music i Deezera przez `covers.register_remote` (siatka z pozostałych źródeł w T18).
- **Punkty rozszerzeń:** w `preview.py` zostaw puste sekcje `# == T18: cover sources ==` (dodatkowe okładki po dopasowaniu MusicBrainz) i `# == T19: chapters, sponsorblock ==` (rozdziały jako utwory, długość wycięcia); tylko te zadania i tylko tam mogą dopisać kod.
- **Testy:** na zapisanych odpowiedziach: kolejność zdarzeń SSE, pierwszeństwo źródeł, każda sprawa i każda akcja, duplikat, `auto_ready`, link do kanału.

---

### T15 UI: szkielet, ekran Pobierz i podgląd · L · fala 2 · M

- **Zależy od:** T08 (kontrakt API i SSE), kontrakt 4.5.
- **Pliki:** `app/static/index.html`, `app/static/style.css`, `app/static/css/download.css`, `app/static/icons.svg`, `app/static/js/app.js`, `app/static/js/ui.js`, `app/static/js/api.js`, `app/static/js/download.js`, font (z licencją pozwalającą na dołączenie), `tests/ui_mock.py`, `tests/test_static_budget.py`.
- **Zakres:** pasek boczny z ikonkami i licznikiem kolejki; mechanizm rozszerzeń z 4.8 (lista modułów, sloty, `loadCss`); klient API z tokenem CSRF (odczyt ciasteczka `dlad_csrf`); klient SSE z ponownym łączeniem; wspólne komponenty w `ui.js` (rząd przycisków, przełącznik, kafelek, panel rozwijany, okno podglądu, lista z doładowywaniem, edycja tekstu w miejscu); ekran Pobierz: pole linków (wklejenie / Enter = podgląd), „Pobieraj od razu”, podgląd z okładką z serwera i listą utworów z zaznaczaniem z Shift, panel „Do sprawdzenia”, panel opcji z przyklejonym „Pobierz”, „Szczegóły” (edycja ścieżek z podpowiedziami z `GET /library/folders` (501 = brak podpowiedzi), porównanie źródeł w polach podstawowych, sloty na okładki i SponsorBlock); przy odpowiedzi `is_channel` przekazanie linku do slotu `download.link` (gdy pusty: komunikat, że kanały będą później); powiadomienia przeglądarki. Wyłącznie `textContent` dla danych; dynamiczne style tylko przez `element.style` lub klasy (CSP).
- **Testy:** ręczne w przeglądarce na atrapie API (prosty serwer atrap w `tests/ui_mock.py`); budżet rozmiaru: test sumuje rozmiar JS i CSS (< 100 kB).

---

### T16 UI: Kolejka i Ustawienia · M · fala 3 · M

- **Zależy od:** T15 (implementacja `ui.js`), kontrakt 4.5.
- **Pliki:** `app/static/js/queue.js`, `app/static/js/settings.js`, `app/static/css/queue.css`, `app/static/css/settings.css`.
- **Zakres:** ekran Kolejka (karty, dwa paski postępu, statusy łącznie z „anulowane”, anuluj / ponów / log, „W toku” i „Gotowe i błędy”, przyciski zbiorcze, „Start automatyczny”, pasek hamulca); ekran Ustawienia (foldery z poleceniem do skopiowania, domyślny format, szablon z podglądem na żywo, zestawy, kolejność źródeł okładek, ReplayGain, SponsorBlock, równoległość, limit prędkości, cookies, status narzędzi i tokenów PO z `GET /system/status`; slot `settings.sections` na aktualizacje).
- **Testy:** ręczne na atrapie API; budżet rozmiaru dalej spełniony.

---

### T17 Integracja M2 · M · fala 4 · koordynator · M

- **Zależy od:** T13, T14, T15, T16 (implementacja).
- **Zakres:** podpięcie prawdziwych usług pod API, przejście całej ścieżki wklej → podgląd → kolejka → gotowe; „Pobieraj od razu”; przełączenie CLI na `preview.py`; poprawki na stykach; sprawdzenie, że pobrany album ma tylko podstawowe tagi; pierwsza wersja `TESTY_RECZNE.md` (kroki dla M1 i M2).
- **Gotowe gdy:** wszystkie kryteria z `PROMPT.md` o priorytecie M działają ręcznie w trybie natywnym. **Pokazujesz mi M2.**

---

### T18 Okładki z kilku źródeł · M · fala 5 · P

- **Zależy od:** T02, T05, T11, T12, T14, T15 (implementacja). Bez migracji (pamięć podręczna okładek jest w `005` z T11).
- **Pliki:** `app/cover_sources.py`, `app/metadata/itunes.py`, `app/api/cover_sources.py`, `app/static/js/covers.js`, `app/static/css/covers.css`, sekcja `# == T18: cover sources ==` w `app/preview.py`, `tests/test_cover_sources.py`, `tests/fixtures/itunes/*`, `tests/record/itunes.py`.
- **Zakres:** wyszukiwanie w Cover Art Archive (po `mb_release_id` z dopasowania, bez dodatkowych zapytań do MusicBrainz), iTunes (dokładnie 1 zapytanie na album, największy rozmiar), Deezer, YouTube; rejestracja przez `covers.register_remote`; domyślny wybór według kolejności źródeł i progu 600×600; „Wklej adres obrazka” i „Wgraj własny plik” przez `fetch_untrusted_image` / `verify_uploaded_image` + `covers.register_bytes`; komponent siatki kafelków z podglądem w slocie `download.details` i jako eksport dla Biblioteki; ponowna ocena sprawy `cover_low_res` po nowych wynikach.
- **Testy:** wybór domyślny, budżet iTunes (1 zapytanie), brak `mb_release_id` → bez Cover Art Archive, odrzucenie niebezpiecznych adresów przez warstwę T02.

---

### T19 SponsorBlock, rozdziały, kanały · M · fala 5 · P

- **Zależy od:** T09, T10, T13, T14 (implementacja).
- **Pliki:** sekcje oznaczone w `app/worker/download.py` i `app/worker/extract.py` (T09), sekcja `# == T19: chapters, sponsorblock ==` w `app/preview.py` (T14), sekcja `# == T19: chapters ==` w `app/jobs.py` (T13; obsługa `download_chapters`), `app/metadata/channels.py`, `app/api/channels.py`, `app/static/js/channel.js`, `app/static/css/channel.css`, testy.
- **Zakres:** SponsorBlock tylko dla `AudioOrigin.VIDEO` i `CHAPTER`, kategorie z ustawień, długość wycięcia w podglądzie (slot `download.details`); `download_chapters` (cięcie bez kodowania, klucz z numerem rozdziału, rozpoznawanie tytułów rozdziałów typu „01. Tytuł”); `POST /channels` + `channel_list` → kafelki albumów i singli do zaznaczenia (slot `download.link`), każdy zaznaczony staje się osobnym podglądem.
- **Testy:** opcje SponsorBlock tylko dla filmów; parsowanie tytułów rozdziałów; mapowanie rozdziałów na `TrackMeta`.

---

### T20 Biblioteka: backend · L · fala 5 · P

- **Zależy od:** T03, T05, T12, T13 (implementacja). **Migracja:** `004`.
- **Pliki:** `app/library.py`, `app/api/library.py`, `app/migrations/004_library.sql`, testy.
- **Zakres:** skan istniejącej kolekcji (`read_tags`, pomijanie `.dlad-tmp`) przy pierwszym starcie i na żądanie, w tle; podpowiedzi pisowni wykonawców; wykrywanie duplikatów; `GET /library/folders` (podpowiedzi folderów i pisowni wykonawców); zmiana folderu (przeniesienie wszystkich plików audio we wszystkich formatach i `cover.jpg`, aktualizacja bazy i archiwum); odśwież metadane (diff pól podstawowych → zastosowanie: tagi i nazwy); sprawdź kompletność (brakujące utwory, „Dobierz brakujące” tworzy podgląd z tylko tymi utworami); filtr „Do sprawdzenia”; usuń z archiwum; odsłuch z `Range`; „Otwórz folder” przez D-Bus (`gdbus call … org.freedesktop.FileManager1.ShowFolders`) z zapasowym `xdg-open`, tylko w trybie natywnym.
- **Testy:** skan na wygenerowanych plikach, przeniesienie z kontrolą ścieżek, diff odświeżania, kompletność na fixtures MusicBrainz, `Range`.

---

### T21 Biblioteka: interfejs · M · fala 6 · P

- **Zależy od:** T20, T18, T15 (implementacja).
- **Pliki:** `app/static/js/library.js`, `app/static/css/library.css`.
- **Zakres:** siatka okładek z doładowywaniem (z listą formatów na kafelku), wyszukiwanie, filtr, karta albumu z akcjami z `PROMPT.md`, odtwarzacz, historia pobrań z ponowieniem (`GET /jobs` z `q` i `cursor`), siatka okładek z T18 pod „Zmień okładkę”, podpowiedzi folderów przy zmianie folderu (podgląd korzysta z tego samego endpointu już od T15).
- **Testy:** ręczne; budżet rozmiaru.

---

### T22 Aktualizacje yt-dlp · S · fala 5 · P

- **Zależy od:** T04, T07, T08 (implementacja). **Migracja:** `006`.
- **Pliki:** `app/updates.py`, `app/api/updates.py`, `app/migrations/006_updates.sql`, `app/static/js/update.js`, `app/static/css/update.css`, testy.
- **Zakres:** sprawdzanie PyPI przy starcie i raz na dobę; para yt-dlp + yt-dlp-ejs z `requires_dist`; instalacja według trybu (`pip` z listą argumentów, `--only-binary=:all:`, w kontenerze `--target pylib/<wersja> --no-deps`); `pool.recycle()`; zdarzenie `system.update_available`; sprzątanie starych katalogów `pylib`; banner w slocie `app.banner` i przycisk „Aktualizuj yt-dlp” w slocie `settings.sections`. Zapytania do PyPI przez `fetch.py`; sam `pip` łączy się z siecią sam (wyjątek w `CLAUDE.md`).
- **Testy:** parsowanie odpowiedzi PyPI (fixtures), wyliczenie pary, budowanie polecenia pip dla obu trybów, brak aktualizacji przy tej samej wersji.

---

### T23 Tryb kontenerowy · M · fala 5 · P

- **Zależy od:** T07 (implementacja), M2.
- **Pliki:** `packaging/Containerfile`, `packaging/compose.yaml`, gałąź kontenerowa w `dlad`, `tests/test_compose.py`.
- **Zakres:** wszystko z `PROMPT.md` → Tryb kontenerowy: obraz, Deno z oficjalnego obrazu, użytkownik `PUID:PGID` z wykrywaniem silnika i trybu bez roota, `0.0.0.0` w kontenerze i publikacja `127.0.0.1:${DLAD_PORT}:8765`, `DLAD_PORT`, montowanie pod tymi samymi ścieżkami, `compose.override.yaml` z `folder add`, `read_only`, `tmpfs`, `cap_drop`, `no-new-privileges`, `restart: always`, `podman-restart.service`, `update` z przebudową obrazu.
- **Testy:** walidacja YAML (wymagane klucze bezpieczeństwa, brak opcji jednego silnika), generowanie `compose.override.yaml`, wybór `PUID` na atrapach `docker info` i `podman info`; kroki ręczne w `TESTY_RECZNE.md` dla Dockera z rootem, Dockera bez roota i Podmana bez roota.

---

### T24 Furtka na tokeny PO · S · fala 7 · L

- **Zależy od:** T22, T23 (implementacja).
- **Pliki:** gałąź `pot` w `dlad`, profil `pot` w `compose.yaml`, `packaging/dlad-pot.service`, drobna zmiana w `app/worker/entry.py` (sekcja oznaczona), status w `app/api/system.py` (sekcja oznaczona).
- **Zakres:** jak w `PROMPT.md` → Tokeny PO; wersja wtyczki przypięta w kodzie; aktualny sposób uruchomienia serwera sprawdź w README wtyczki.
- **Testy:** `dlad pot status` na atrapach; proces roboczy nie ładuje innych wtyczek.

---

### T25 Dokumentacja i testy ręczne · S · fala 8 · P

- **Zależy od:** T01–T24 (implementacja).
- **Pliki:** `README.md`, `TESTY_RECZNE.md`, `tests/record/bench_preview.py`.
- **Zakres:** README po polsku (instalacja w obu trybach, foldery, uruchomienie, aktualizacja, typowe problemy, „Decyzje projektowe” z `PROMPT.md` i `PROGRESS.md`); `TESTY_RECZNE.md`: każde kryterium „ręcznie” z `PROMPT.md` jako kroki z oczekiwanym wynikiem; skrypt pomiaru czasu podglądu.

---

### T26 Przegląd bezpieczeństwa · M · fala 8 · P · **agent, który nie pisał kodu**

- **Zależy od:** M4 i T24.
- **Pliki:** `SECURITY_REVIEW.md`, nowe testy w `tests/security/` (bez zmian w kodzie aplikacji).
- **Zakres:** przejście przez każdy punkt sekcji „Bezpieczeństwo” z `PROMPT.md` i twarde zasady z `CLAUDE.md`; próby obejścia: CSRF, `Host`, ścieżki (także przez edycję nazw i zmianę folderu w Bibliotece), SSRF, opcje yt-dlp, XSS przez metadane i komunikaty błędów, ujawnienie cookies, uprawnienia plików, wtyczki yt-dlp spoza białej listy; każda znaleziona luka jako test, który na razie nie przechodzi (`xfail` z opisem), i wpis w raporcie z oceną wagi.
- **Gotowe gdy:** raport gotowy; koordynator naprawia luki (albo zleca naprawę) przed T27.

---

### T27 Odbiór końcowy · koordynator

- Wszystkie testy automatyczne zielone, luki z T26 naprawione, `TESTY_RECZNE.md` przejrzane; przejdź ze mną listę „Gotowe, gdy” z `PROMPT.md`. **Pokazujesz mi M5.**

# Wzór kontenera narzędzi

Skill `/nowy-projekt` kopiuje ten wzór do projektu: `zbuduj` do katalogu
głównego, `Containerfile` i `polaczenia.py` do `narzedzia/`. Potem dopasowuje
miejsca oznaczone `# DOPASUJ:` do języka wybranego kartą decyzji.

## Co daje

- Wszystkie narzędzia projektu w kontenerze Podmana; na komputerze potrzebny
  jest tylko Podman i `python3` (do raportu połączeń).
- Osobny magazyn obrazów projektu (`--root`/`--runroot` w
  `~/.cache/<projekt>-narzedzia/`): `./zbuduj usun-narzedzia` (z
  potwierdzeniem) czyści go w całości, nie ruszając innych obrazów.
- Kontener bez sieci (`--network=none`). Sieć dostają tylko komendy z
  „pobierz” w nazwie i budowa obrazu, a każdy ich ruch jest zapisywany
  (`pasta --pcap`). `polaczenia.py` robi z zapisu raport: zapytania DNS i nowe
  połączenia. Raport idzie na ekran i do `.narzedzia/logi/` w projekcie, żeby
  agent mógł go przeczytać.
- Do kontenera podpięty jest tylko folder projektu (`/projekt`) i cache
  (`HOME` kontenera to `~/.cache/<projekt>-narzedzia/home`). Pliki powstają z
  uprawnieniami użytkownika (`--userns=keep-id`).
- Telemetria i sprawdzanie aktualizacji wyłączone (`wylacz_telemetrie`).
- Bez argumentów `./zbuduj` wypisuje pomoc i nie uruchamia Podmana.
- Gdy projekt ma `.githooks/`, `./zbuduj` ustawia go jako folder hooków gita.

## Jak dopasować

1. `.gitignore` projektu: dopisz `.narzedzia/` (raporty połączeń).
2. `Containerfile`: obraz bazowy i pakiety.
3. `zbuduj`: komendy `sprawdz`, `testuj`, `formatuj`, `pobierz`;
   `ZMIENNE_OFFLINE`; `KATALOGI_CACHE` (tylko cache poza `HOME`);
   zmienne języka w `wylacz_telemetrie`. Nowe komendy z siecią nazywaj z
   „pobierz” w nazwie i uruchamiaj przez `z_siecia`, resztę przez `bez_sieci`.
4. Bramka przed commitem: `SPRAWDZENIE="./zbuduj sprawdz"`.
5. Sprawdź: `./zbuduj pobierz` (raport pokazuje tylko oczekiwane adresy),
   potem `./zbuduj sprawdz` bez sieci.

## Języki

| | Node.js / TypeScript | Python | Rust |
|---|---|---|---|
| Obraz bazowy | `docker.io/library/node:lts` | `docker.io/library/python:3-slim` | `docker.io/library/rust:latest` |
| `sprawdz` | `npx oxfmt --check && npx oxlint --deny-warnings && npx tsc --noEmit && npm test` | `.venv/bin/ruff format --check . && .venv/bin/ruff check . && .venv/bin/pytest` | `cargo fmt --check && cargo clippy --all-targets -- -D warnings && cargo test` |
| `testuj` | `npm test -- <nazwa>` | `.venv/bin/pytest -k <nazwa>` | `cargo test <nazwa>` |
| `formatuj` | `npx oxfmt` | `.venv/bin/ruff format .` | `cargo fmt` |
| `pobierz` | `npm ci` | `python -m venv .venv && .venv/bin/pip install -r requirements.txt` | `cargo fetch` |
| Cache | `~/.npm` (w `HOME`, nic nie dopisujesz) | `~/.cache/pip` (w `HOME`); biblioteki w `.venv/` projektu | `KATALOGI_CACHE=(cargo:/cache/cargo)` i w `Containerfile` `ENV CARGO_HOME=/cache/cargo` (jak w budżecie; cargo zapisuje też w samym `CARGO_HOME`, a `/usr/local/cargo` należy do roota) |
| Offline | `NPM_CONFIG_OFFLINE=true` | `PIP_NO_INDEX=1` (uv: `UV_OFFLINE=1`) | `CARGO_NET_OFFLINE=true` |
| Telemetria, aktualizacje | `NPM_CONFIG_UPDATE_NOTIFIER=false`, `NPM_CONFIG_FUND=false`, `NPM_CONFIG_AUDIT=false` (audyt wysyła listę bibliotek do rejestru); frameworki: `NEXT_TELEMETRY_DISABLED=1`, `ASTRO_TELEMETRY_DISABLED=1` | `PIP_DISABLE_PIP_VERSION_CHECK=1` | Cargo nie zbiera telemetrii; narzędzia dodatkowe sprawdź osobno (np. dx w budżecie) |

Inne języki: na tej samej zasadzie (obraz bazowy z bashem, komendy, cache,
offline, telemetria z dokumentacji narzędzia).

Wspólne dla każdego języka (już w `wylacz_telemetrie`): `DO_NOT_TRACK=1`,
`NO_UPDATE_NOTIFIER=1`.

Sprawdzone w dokumentacji (zmienne offline i telemetrii; obrazy i komendy to
przykłady, nie sprawdzone, poza Oxfmt i Oxlint: oxc.rs, „Oxfmt”, „Oxlint”,
strony „Command-line Interface”, Oxfmt 0.81.0 i Oxlint 1.96.0): npm (docs.npmjs.com, „config”), pip
(pip.pypa.io, „pip”, „pip install”), uv (docs.astral.sh, „Environment
variables”), Cargo (doc.rust-lang.org, „Configuration”), Next.js
(nextjs.org/telemetry), Astro (docs.astro.build, „CLI reference”), Bun
(bun.com, „Environment variables”: `DO_NOT_TRACK`), update-notifier
(github.com/sindresorhus/update-notifier).

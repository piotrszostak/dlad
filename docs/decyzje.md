# Decyzje

Decyzje projektowe sprzed startu są w `PROMPT.md` → „Decyzje projektowe” (trafią do README w T25).

- 2026-12-08 — Folder biblioteki: `/home/ps/sync/downloads/fonoteka/`. Powód: podany przez użytkownika.
- 2026-12-08 — (założenie) Środowisko deweloperskie w `.venv` na Pythonie 3.14 z Archa; kod zgodny z 3.12 (ruff `target-version = py312`). Odrzucone: instalacja 3.12 obok.
- 2026-12-08 — (założenie) `pytest-asyncio` jako zależność deweloperska do testów asynchronicznych. Odrzucone: ręczne `asyncio.run` w każdym teście.
- 2026-12-08 — (założenie) Kontrakt T00 doprecyzowany; lista zmian względem szkicu w `PROGRESS.md` → T00.
- 2026-12-09 — Szablon „Z rokiem” z PROMPT.md zawiera `)` w zamienniku, czego yt-dlp nie przyjmuje wprost. Wybór: `naming.py` maskuje nawiasy przed `evaluate_outtmpl`; szablony liczy wyłącznie `naming.py`, nigdy jako `outtmpl` yt-dlp. Odrzucone: zmiana szablonu użytkownika.
- 2026-12-09 — Projekt publikowany na GitHubie na licencji MIT, z sekcją „Zastrzeżenie prawne” w README i zakazem cudzych treści (audio, okładki, adresy strumieni) w repozytorium. Furtka na tokeny PO zostaje. Powód: decyzja użytkownika. Odrzucone: rezygnacja z tokenów PO.
- 2026-12-09 — Publiczne API pamięci podręcznej `fetch.cache_get_json/cache_put_json` dla ytmusicapi (własny klient HTTP). Odrzucone: używanie prywatnych funkcji fetch.py w innych modułach.
- 2026-12-09 — Limit JS+CSS 100 kB liczony po kompresji gzip; serwer kompresuje pliki statyczne i JSON (SSE wyłączone z kompresji). Powód: decyzja użytkownika (karta), po 3 ekranach surowo 98,5 kB. Odrzucone: limit 140 kB surowo, trzymanie 100 kB surowo.
- 2026-12-09 — (założenie) Migracje śledzone pojedynczo w tabeli `schema_migrations`, bo równoległe gałęzie scalają numery nie po kolei. Stare bazy: wszystko ≤ `user_version` uznane za zastosowane. Odrzucone: wymóg rosnących numerów przy scalaniu.
- 2026-12-09 — (założenie, T14) Klucz utworu z wklejonego filmu to zawsze wklejone video_id; `video_id` = audio do pobrania, `original_video_id` = wklejony film. Single nie odpytują Deezera ani MusicBrainz (okładka z miniatury filmu). Sprawy „rozbieżność” pojawiają się po MusicBrainz i blokują „Pobieraj od razu”. Okładka: Deezer, gdy ≥ 600 px, inaczej największa ≥ 600, inaczej YT Music.
- 2026-12-10 — Tolerancja długości przy dopasowaniu MusicBrainz (i łączeniu utworów ze źródeł): 3 s albo 2% długości utworu, co większe. Zmienia regułę „najwyżej 3 s” z `PROMPT.md` (plik tylko do odczytu, więc nie zmieniony). Powód: decyzja użytkownika (karta); audio z YouTube Music bywa o 3–4 s dłuższe od CD, przez co OK Computer wychodził „niepewny”. Odrzucone: porównanie z długościami z Deezera, zostawienie samych 3 s.
- 2026-12-10 — (założenie, T17) CLI buduje pełny podgląd jak UI (`create_preview` + `wait_settled`), przyjmuje linki do albumu, playlisty i filmu; nierozstrzygnięte sprawy idą do „Do sprawdzenia”, a duplikat z biblioteki zatrzymuje polecenie. Odrzucone: pytania interaktywne w terminalu.

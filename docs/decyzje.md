# Decyzje

Decyzje projektowe sprzed startu są w `PROMPT.md` → „Decyzje projektowe” (trafią do README w T25).

- 2026-12-08 — Folder biblioteki: `/home/ps/sync/downloads/fonoteka/`. Powód: podany przez użytkownika.
- 2026-12-08 — (założenie) Środowisko deweloperskie w `.venv` na Pythonie 3.14 z Archa; kod zgodny z 3.12 (ruff `target-version = py312`). Odrzucone: instalacja 3.12 obok.
- 2026-12-08 — (założenie) `pytest-asyncio` jako zależność deweloperska do testów asynchronicznych. Odrzucone: ręczne `asyncio.run` w każdym teście.
- 2026-12-08 — (założenie) Kontrakt T00 doprecyzowany; lista zmian względem szkicu w `PROGRESS.md` → T00.
- 2026-12-09 — Szablon „Z rokiem” z PROMPT.md zawiera `)` w zamienniku, czego yt-dlp nie przyjmuje wprost. Wybór: `naming.py` maskuje nawiasy przed `evaluate_outtmpl`; szablony liczy wyłącznie `naming.py`, nigdy jako `outtmpl` yt-dlp. Odrzucone: zmiana szablonu użytkownika.

# Testy ręczne

Pierwsza wersja (T17): kroki dla M1 (wiersz poleceń) i M2 (interfejs webowy). Pełną listę „ręcznie” z `PROMPT.md` uzupełnia T26.

## Przygotowanie: folder próbny

Testy na prawdziwej sieci rób w folderze tymczasowym, nie w swojej bibliotece.

```bash
export T=$(mktemp -d)
mkdir -p "$T/cfg/dlad" "$T/lib"
printf 'library = "%s/lib"\n' "$T" > "$T/cfg/dlad/config.toml"
export XDG_CONFIG_HOME=$T/cfg XDG_DATA_HOME=$T/data XDG_CACHE_HOME=$T/cache
```

Linki próbne: album OK Computer `https://music.youtube.com/browse/MPREb_yXhSI4FCUo6` (YT Music podaje w nim 3 teledyski zamiast audio), album Revival `https://music.youtube.com/browse/MPREb_4pL8gzRtw1p` (Deezer znajduje go dopiero zwykłym wyszukiwaniem), teledysk Paranoid Android `https://www.youtube.com/watch?v=fHiGbolFFGw`.

## M1: pobranie albumu z wiersza poleceń

1. `.venv/bin/python -m app.cli download https://music.youtube.com/browse/MPREb_yXhSI4FCUo6`
   - Oczekiwane: na początku podsumowanie `Radiohead – OK Computer (1997)`, `Utwory: 12 z 12`, `musicbrainz: ok; dopasowanie: confident`, potem postęp utworów i `[gotowe]`, kod wyjścia 0, bez linii „Do sprawdzenia”.
2. `ls "$T/lib/Radiohead/OK Computer"`
   - Oczekiwane: `01 - Airbag.opus` … `12 - The Tourist.opus` i `cover.jpg`, nic więcej.
3. `ffprobe -v quiet -show_entries stream_tags -of compact "$T/lib/Radiohead/OK Computer/02 - Paranoid Android.opus"`
   - Oczekiwane: tylko TITLE, ARTIST, ALBUM, album_artist, track, TRACKTOTAL, DATE, R128_TRACK_GAIN, R128_ALBUM_GAIN i okładka.
4. Utwory 2, 6 i 10 to oficjalne audio, nie teledyski: w logu zadania (ścieżka na końcu wyniku) przy „Paranoid Android” jest `Lt8AfIeJOxw`, nie `fHiGbolFFGw`; głośność utworów podobna (R128_TRACK_GAIN w tym samym rzędzie).
5. Ponowne uruchomienie tej samej komendy kończy się komunikatem „Ten album jest już w bibliotece…” i kodem 2.
6. Link do kanału (np. `https://www.youtube.com/@radiohead`) daje „To link do kanału…” i kod 2; zły link daje komunikat po polsku i kod 2.

## M2: interfejs webowy

Start: `.venv/bin/python -m uvicorn app.main:app --port 8765` (w powłoce z ustawionym folderem próbnym), w przeglądarce `http://localhost:8765`.

1. **Podgląd przyrostowy.** Ekran Pobierz, wklej link Revival (albo wpisz i naciśnij Enter).
   - Oczekiwane: w 1–3 s karta z tytułem, wykonawcą i listą 19 utworów; plakietki źródeł YouTube Music, Deezer, MusicBrainz po kolei przestają się kręcić i są aktywne (nie wyszarzone); dochodzi okładka.
   - Utwory, które YT Music podaje jako teledysk (np. 01 Walk on Water), mają „Oficjalne audio” i odnośnik „Użyj filmu”.
2. **Pobierz i Kolejka.** Kliknij „Pobierz”, przejdź do Kolejki.
   - Oczekiwane: karta „W toku” z postępem i nazwą bieżącego utworu, zmienia się bez odświeżania; na końcu przechodzi do „Gotowe i błędy” z „19 / 19” i stanem „gotowe”.
   - Na dysku: `Eminem/Revival/01 - Walk on Water.opus` … `19 - Arose.opus` i `cover.jpg`; tagi jak w M1 krok 3.
3. **Teledysk i „Pobieraj bez klikania”.** Włącz „Pobieraj bez klikania”, wklej link teledysku Paranoid Android.
   - Oczekiwane: karta z tytułem „Paranoid Android” i wykonawcą „Radiohead” (nie „Playlista”), utwór oznaczony „Film”; pojawia się „Do sprawdzenia” z opisem znalezionego oficjalnego audio i przyciskami „Użyj oficjalnego audio” / „Zostaw film”; pobieranie nie rusza samo, dopóki sprawa jest otwarta.
   - Kliknij „Użyj oficjalnego audio”: karta pokazuje wydanie z oficjalnym audio, utwór „Oficjalne audio”, pobieranie rusza samo („Dodano do kolejki”).
4. **„Pobieraj bez klikania” bez spraw.** Przy włączonym przełączniku wklej link albumu, którego nie ma w bibliotece próbnej (np. OK Computer).
   - Oczekiwane: album trafia do kolejki bez żadnego kliknięcia, gdy dopasowanie jest pewne i nie ma spraw.
5. **Ustawienia.** Ekran Ustawienia: zmiana formatu domyślnego i szablonu zapisuje się po odświeżeniu strony.

Znane braki na tym etapie: Biblioteka, okładki z kilku źródeł, kanały i aktualizacje (T18–T24) dają w konsoli przeglądarki 404 dla swoich modułów.

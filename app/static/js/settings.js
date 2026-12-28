// Screen "Ustawienia" (owner: T16). Settings: app/settings.py (presets are not shown, docs/decyzje.md); folders, tools and
// cookies: GET /system/status (app/api/system.py). Left: what is changed now and then; right: three groups of folded
// rows, with their state readable without opening. Slot "settings.sections" adds rows to the last group.
import * as api from './api.js';
import * as ui from './ui.js';
import * as autodownload from './autodownload.js';
import { askFolder, onChange as onFolderChange } from './musicfolder.js';
import { DEFAULT_TILES, joinTiles, parseTiles, tileEditor } from './template-tiles.js';
import { tr, locale } from './i18n.js';

const { el, icon, button } = ui;

const FORMATS = [
  { value: 'opus', label: 'opus', hint: tr('Bez ponownej konwersji: YouTube trzyma dźwięk w opusie.') },
  { value: 'm4a', label: 'm4a', hint: tr('Bez ponownej konwersji, gdy źródłem jest AAC.') },
  { value: 'mp3', label: 'mp3', hint: tr('Najbardziej zgodny ze sprzętem; jedyny format kodowany od nowa (V0).') },
];
// Same strings as TEMPLATE_* in app/models.py.
const TEMPLATES = [
  { value: '%(album_artist)s/%(album)s/%(disc_number&{}-|)s%(track_number)02d - %(title)s', label: tr('Domyślny'), hint: tr('Wykonawca/Album/01 - Tytuł') },
  { value: '%(album_artist)s/%(album)s%(release_year& ({})|)s/%(disc_number&{}-|)s%(track_number)02d - %(title)s', label: tr('Z rokiem'), hint: tr('Wykonawca/Album (Rok)/01 - Tytuł') },
  { value: '%(album_artist)s - %(album)s/%(disc_number&{}-|)s%(track_number)02d %(title)s', label: tr('Płaski'), hint: tr('Wykonawca - Album/01 Tytuł') },
];
const CUSTOM = '__custom';
const TILES = '__tiles';
const EXAMPLE_LABELS = ['Album', tr('Album dwupłytowy (płyta 2)'), tr('Album bez roku')];
const COVER_LABELS = { coverartarchive: 'Cover Art Archive', itunes: 'iTunes', deezer: 'Deezer', youtube: 'YouTube' };
// Names from the SponsorBlock interface, checked 2026-12-28: https://wiki.sponsor.ajay.app/w/Segment_Categories and
// https://github.com/ajayyy/ExtensionTranslations (pl/messages.json).
const SB_CATEGORIES = [
  ['music_offtopic', tr('Muzyka: Sekcja niemuzyczna'), tr('Części teledysku bez muzyki')],
  ['sponsor', 'Sponsor', tr('Płatna reklama cudzego produktu')],
  ['selfpromo', tr('Nieopłacona/Własna promocja'), tr('Własne produkty twórcy i niepłatne polecenia')],
  ['intro', tr('Przerwa/Animowane intro'), tr('Stała czołówka albo przerwa bez treści')],
  ['outro', tr('Ekran końcowy/Napisy'), tr('Napisy i plansze na końcu')],
  ['interaction', tr('Przypomnienie o interakcji (Subskrybuj)'), tr('Prośby o polubienie albo subskrypcję')],
  ['preview', tr('Zapowiedź/Podsumowanie'), tr('Urywki, które powtarzają się dalej albo w innym odcinku')],
  ['filler', tr('Wypełniacze/Żarty'), tr('Dygresje i żarty')],
  ['hook', tr('Zaczepka/Powitanie'), tr('Zajawka filmu, powitania i pożegnania')],
];
const TOOL_LABELS = { ffmpeg: 'ffmpeg', deno: 'Deno', ytmusicapi: 'ytmusicapi' };

const state = { settings: null, status: null, folder: null };
let root;
let offAutoChange = () => {};

// ---------------------------------------------------------------- helpers
// One request at a time, so quick clicks are saved in the order they were made.
let lastSave = Promise.resolve();
function save(patch) {
  lastSave = lastSave.then(() => send(patch));
  return lastSave;
}

async function send(patch) {
  try {
    state.settings = await api.put('/settings', patch);
    return true;
  } catch (err) {
    ui.toast(api.errorMessage(err, tr('Nie udało się zapisać ustawień.')), { kind: 'error' });
    return false;
  }
}

// The hint is folded behind an "i" button (ui.info) next to the heading or label.
function hintButton(hint, about, more = []) {
  return hint ? ui.info(hint, { label: tr('Wyjaśnienie: {about}', { about }), more }).el : null;
}

function section(title, hint, ...children) {
  return el('section', { class: 's-section' },
    el('div', { class: 's-head' }, el('h2', { text: title }), hintButton(hint, title)), ...children);
}

// The one sentence of a folded row; the rest is behind its "i".
function sentence(text, about, hint = null, more = []) {
  return el('div', { class: 's-head s-say' }, small(text), hintButton(hint, about, more));
}

// A folded row; note(text, bad) sets the state at the end of its line.
function fold(title, ...children) {
  const line = el('span', { class: 'collapsible-note' });
  return {
    el: ui.collapsible(title, el('div', { class: 's-fold' }, ...children), { note: line }),
    note(text, bad = false) {
      line.textContent = text;
      line.classList.toggle('bad', bad);
    },
  };
}

function warnLine(text) {
  return el('p', { class: 'warn-line' }, icon('alert'), el('span', { text }));
}

function small(text) {
  return el('p', { class: 'small muted', text });
}

function docLink(label, href) {
  return el('a', { class: 's-doc', attrs: { href, target: '_blank', rel: 'noopener noreferrer' } },
    el('span', { text: label }), icon('external-link'));
}

function copyCommand(text) {
  const code = el('code', { text });
  return el('div', { class: 's-cmd' }, code, button('', async () => {
    try {
      await navigator.clipboard.writeText(text);
      ui.toast(tr('Skopiowano polecenie.'), { kind: 'ok', timeout: 2500 });
    } catch {
      getSelection().selectAllChildren(code);
      ui.toast(tr('Zaznaczono polecenie: skopiuj je skrótem Ctrl+C.'));
    }
  }, { kind: 'ghost icon-only s-square', iconName: 'copy', title: tr('Kopiuj') }));
}

// Name and "i" on the left, the switch at the right edge.
function switchRow(label, hint, value, onChange) {
  const t = ui.toggle(label, value, onChange);
  return { el: el('div', { class: 's-switch' }, t.el, hintButton(hint, label)), set: t.set };
}

// Template chooser: built-in buttons, tiles (template-tiles.js) and own field, with a debounced live preview.
function templatePicker(initial, onValid) {
  const input = el('input', { class: 's-input mono', attrs: { type: 'text', spellcheck: 'false', 'aria-label': tr('Własny szablon nazwy') } });
  const out = el('div', { class: 's-examples', attrs: { 'aria-live': 'polite' } });
  const options = [...TEMPLATES, { value: TILES, label: tr('Z kafelków') }, { value: CUSTOM, label: tr('Własny') }];
  const isBuiltin = (v) => TEMPLATES.some((o) => o.value === v);
  const choiceOf = (v) => (isBuiltin(v) ? v : parseTiles(v) ? TILES : CUSTOM);
  let timer = null;
  let seq = 0;
  const schedule = (v) => {
    clearTimeout(timer);
    timer = setTimeout(() => check(v), 300);
  };
  const tiles = tileEditor(parseTiles(initial) || DEFAULT_TILES, (v) => { input.value = v; schedule(v); });
  const show = (choice) => {
    input.hidden = choice !== CUSTOM;
    tiles.el.hidden = choice !== TILES;
    tiles.warnings.hidden = choice !== TILES;
  };
  const buttons = ui.buttonRow(options, choiceOf(initial), (v) => {
    show(v);
    if (v === CUSTOM) { input.focus(); return; }
    if (v === TILES) {
      const keys = parseTiles(input.value) || DEFAULT_TILES;
      tiles.set(keys);
      input.value = joinTiles(keys);
      check(input.value);
      return;
    }
    input.value = v;
    check(v);
  }, { label: tr('Szablon nazwy') });
  async function check(v) {
    const n = ++seq;
    try {
      const res = await api.post('/settings/template-preview', { template: v });
      if (n !== seq) return;
      out.replaceChildren(...(res.examples || []).map((ex, i) => el('div', { class: 's-ex' },
        el('span', { class: 'muted small', text: EXAMPLE_LABELS[i] || '' }), el('span', { text: ex }))));
      onValid(v);
    } catch (err) {
      if (n !== seq) return;
      out.replaceChildren(warnLine(api.errorMessage(err, tr('Nieprawidłowy szablon nazwy.'))));
    }
  }
  input.value = initial || TEMPLATES[0].value;
  show(choiceOf(input.value));
  input.addEventListener('input', () => {
    if (isBuiltin(input.value)) buttons.set(input.value);
    schedule(input.value);
  });
  check(input.value);
  return el('div', { class: 's-template' }, buttons.el, tiles.el, input, out, tiles.warnings);
}

// ---------------------------------------------------------------- sections
// The whole app (server messages too) speaks the chosen language, so a change reloads the page.
// The title and the names of the languages stay readable for someone who does not know the current one.
function languageSection() {
  const saved = state.settings.language;
  const apply = async (v) => {
    if (!await save({ language: v })) { row.set(saved); return; }
    const { notice } = state.settings;
    if (!notice) { location.reload(); return; }
    // The server answers in the new language already; the page follows after the reload.
    ui.modal({
      title: 'Playlisty / Playlists',
      content: el('p', { text: notice }),
      actions: [{ label: 'OK', kind: 'primary', onClick: () => {} }],
    }).el.addEventListener('close', () => location.reload());
  };
  const row = ui.buttonRow([{ value: 'auto', label: tr('Automatycznie') }, { value: 'pl', label: 'Polski' }, { value: 'en', label: 'English' }],
    saved, (v) => {
      if (!document.querySelector('.screen-download .pcard:not(.sent)')) { apply(v); return; }
      let confirmed = false;
      const m = ui.modal({
        title: tr('Zmienić język?'),
        content: el('p', { text: tr('Strona wczyta się od nowa, a wklejone linki znikną. Pobierania w kolejce działają dalej.') }),
        actions: [
          { label: tr('Zmień język'), kind: 'primary', onClick: () => { confirmed = true; apply(v); } },
          { label: tr('Anuluj'), onClick: () => {} },
        ],
      });
      m.el.addEventListener('close', () => { if (!confirmed) row.set(saved); });
    }, { label: tr('Język') });
  return section('Język / Language',
    tr('Automatycznie: polski, gdy przeglądarka jest po polsku, a w innym wypadku angielski. Wybór dotyczy całej aplikacji i polecenia dlad. Zmiana języka zmienia też nazwę folderu z playlistami (Playlisty albo Playlists). Uwagi, logi i nazwy utworów zapisane wcześniej zostają w języku, w którym powstały.'),
    row.el);
}

// Kept in this browser (js/theme.js), so a phone and a computer can differ.
function themeSection() {
  const row = ui.buttonRow([{ value: 'auto', label: tr('Automatycznie') }, { value: 'light', label: tr('Jasny') }, { value: 'dark', label: tr('Ciemny') }],
    window.dladTheme.get(), window.dladTheme.set, { label: tr('Motyw') });
  return section(tr('Motyw'),
    tr('Automatycznie: taki jak w systemie. Wybór pamięta ta przeglądarka, więc telefon i komputer mogą mieć różne motywy.'),
    row.el);
}

function freeSpace(bytes) {
  const gb = bytes / 1e9;
  return tr('{n} GB wolne', { n: gb.toLocaleString(locale, { maximumFractionDigits: gb < 10 ? 1 : 0 }) });
}

// "Zmień" under the library: off while something is downloaded or waits in the queue.
let setFolderBusy = () => {}; // applies the state of the queue to the shown button
function changeFolder() {
  const change = button(tr('Zmień'), async () => {
    change.disabled = true;
    const current = await api.get('/music-folder').catch((err) => {
      ui.toast(api.errorMessage(err, tr('Nie udało się sprawdzić folderów.')), { kind: 'error' });
      return null;
    });
    setFolderBusy(current ? current.busy : false);
    if (current && !current.busy) askFolder(current);
  }, { kind: 'outline s-big s-change' });
  const why = small(tr('Folder zmienisz, gdy skończą się pobierania i opróżni się kolejka.'));
  why.id = 's-change-why';
  change.setAttribute('aria-describedby', why.id);
  setFolderBusy = (busy) => {
    change.disabled = busy;
    why.hidden = !busy;
  };
  setFolderBusy(state.folder.busy);
  return el('div', { class: 's-folder-change' }, change, why);
}

let foldersEl = null;
async function refreshFolders() {
  if (!foldersEl || !foldersEl.isConnected) return; // the screen reads it all when it opens
  const [status, folder] = await Promise.all([api.get('/system/status').catch(() => null), api.get('/music-folder').catch(() => null)]);
  Object.assign(state, { status, folder });
  const old = foldersEl;
  const focused = old.contains(document.activeElement) || document.activeElement === document.body;
  old.replaceWith(foldersSection());
  if (focused) foldersEl.querySelector('.s-change')?.focus();
}

function foldersSection() {
  const folders = state.status ? state.status.folders || [] : [];
  const list = el('ul', { class: 's-folders' }, folders.map((f) => {
    const ok = f.exists && f.writable;
    const name = f.role === 'library' ? tr('Biblioteka') : f.path.split('/').filter(Boolean).pop() || f.path;
    const facts = ok ? [tr('dostępny'), Number.isFinite(f.free) ? freeSpace(f.free) : null].filter(Boolean) : [];
    return el('li', {},
      el('span', {}, el('strong', { text: name }), facts.length ? `, ${facts.join(', ')}` : null),
      el('span', { class: 'muted', text: f.path }),
      ok ? null : warnLine(f.exists ? tr('Aplikacja nie może zapisywać w tym folderze.') : tr('Tego folderu nie ma na dysku.')),
      f.role === 'library' && state.folder && state.folder.can_change ? changeFolder() : null);
  }));
  foldersEl = section(tr('Foldery'), null,
    state.status ? list : warnLine(tr('Nie udało się sprawdzić folderów.')),
    small(tr('Nowy folder dodasz w terminalu. Aplikacja uruchomi się wtedy ponownie.')),
    copyCommand(tr('dlad folder add <ścieżka>')));
  return foldersEl;
}

function formatSection() {
  const about = small('');
  const explain = (v) => { about.textContent = (FORMATS.find((f) => f.value === v) || { hint: '' }).hint; };
  const row = ui.buttonRow(FORMATS.map(({ value, label }) => ({ value, label })), state.settings.default_format, async (v) => {
    explain(v);
    if (await save({ default_format: v })) return;
    row.set(state.settings.default_format);
    explain(state.settings.default_format);
  }, { label: tr('Domyślny format') });
  explain(state.settings.default_format);
  return section(tr('Domyślny format'), null, row.el, about);
}

function nameSection() {
  return section(tr('Nazwa pliku'), tr('Podgląd na przykładowym albumie. Rozszerzenie dochodzi samo.'),
    templatePicker(state.settings.template, (v) => { if (v !== state.settings.template) save({ template: v }); }));
}

function habitsSection() {
  const auto = switchRow(tr('Pobieraj bez klikania'), tr('Album sam trafia do kolejki, chyba że coś czeka na Twoją decyzję.'),
    autodownload.get(state.settings), autodownload.set);
  offAutoChange();
  offAutoChange = autodownload.onChange(auto.set);
  const gain = switchRow(tr('Wyrównanie głośności'),
    tr('Zapisuje w pliku, jak głośny jest album (tagi ReplayGain). Odtwarzacz, który je czyta, wyrówna głośność, a dźwięk w pliku się nie zmienia.'),
    state.settings.replaygain, async (on) => { if (!(await save({ replaygain: on }))) gain.set(!on); });
  const label = tr('Preferowane wydanie');
  const discs = ui.buttonRow([{ value: 'single', label: tr('Jednopłytowe') }, { value: 'multi', label: tr('Wielopłytowe') }], state.settings.release_discs,
    async (v) => { if (!(await save({ release_discs: v }))) discs.set(state.settings.release_discs); }, { label });
  return el('section', { class: 's-section s-habits' }, auto.el, gain.el,
    el('div', {},
      el('div', { class: 's-head' }, el('span', { class: 's-name', text: label }),
        hintButton(tr('Ten sam album bywa wydany na jednej płycie i na kilku, np. na podwójnym winylu. Przy tej samej liczbie utworów aplikacja wybierze wydanie wskazane tutaj. Jednopłytowe daje nazwy „01 - Tytuł”, wielopłytowe „1-01 - Tytuł”. Gdy Deezer dzieli album na płyty, zawsze pierwszeństwo ma wielopłytowe. Zmiana działa od następnego wklejonego linku.'), label)),
      discs.el));
}

// ---------------------------------------------------------------- folded rows: the control, one sentence, the rest behind "i"
// A short description of a chip: on hover, keyboard focus or a long press, which does not click the chip.
// The nearest positioned ancestor of the chip has to be its row.
let hideTip = () => {}; // one tip at a time
function tip(chip, text, id) {
  const bubble = el('span', { class: 's-tip info-text small', text, attrs: { id, role: 'tooltip' } });
  bubble.hidden = true;
  chip.setAttribute('aria-describedby', id);
  let timer = null;
  let held = false; // the click that ends a long press is still to come
  const hide = () => {
    clearTimeout(timer);
    bubble.hidden = true;
    document.removeEventListener('keydown', onKey);
    document.removeEventListener('pointerdown', hide, true);
  };
  const onKey = (e) => { if (e.key === 'Escape') hide(); };
  const show = () => {
    hideTip();
    hideTip = hide;
    bubble.hidden = false;
    const room = chip.offsetParent.clientWidth - bubble.offsetWidth;
    bubble.style.left = `${Math.max(0, Math.min(chip.offsetLeft, room))}px`;
    bubble.style.top = `${chip.offsetTop - bubble.offsetHeight}px`; // above, clear of the finger
    document.addEventListener('keydown', onKey);
    document.addEventListener('pointerdown', hide, true);
  };
  const later = (ms, fn) => { clearTimeout(timer); timer = setTimeout(fn, ms); };
  chip.addEventListener('pointerenter', (e) => { if (e.pointerType === 'mouse') later(300, show); });
  chip.addEventListener('pointerleave', (e) => { if (e.pointerType === 'mouse') hide(); else clearTimeout(timer); });
  chip.addEventListener('pointerdown', (e) => {
    held = false;
    if (e.pointerType !== 'mouse') later(500, () => { held = true; show(); });
  });
  chip.addEventListener('pointerup', () => clearTimeout(timer));
  chip.addEventListener('pointercancel', () => clearTimeout(timer)); // the page scrolls
  chip.addEventListener('contextmenu', (e) => { if (e.pointerType !== 'mouse') e.preventDefault(); });
  chip.addEventListener('click', (e) => {
    if (held && e.detail) e.stopImmediatePropagation(); // detail 0: the keyboard
    held = false;
  });
  chip.addEventListener('focus', () => { if (chip.matches(':focus-visible')) show(); });
  chip.addEventListener('blur', hide);
  return bubble;
}

function sponsorFold() {
  const on = new Set(state.settings.sponsorblock_categories || []); // ahead of the saved list during quick clicks
  const flip = (id) => { if (!on.delete(id)) on.add(id); };
  const chips = SB_CATEGORIES.map(([id, label, about]) => {
    const chip = el('button', { class: 's-chip', attrs: { type: 'button', role: 'checkbox' } }, icon('check'), el('span', { text: label }));
    const bubble = tip(chip, about, `s-tip-${id}`); // before the click below, which it may stop
    chip.addEventListener('click', async () => {
      flip(id);
      draw();
      if (await save({ sponsorblock_categories: [...on] })) return;
      flip(id);
      draw();
    });
    return [id, chip, bubble];
  });
  const f = fold('SponsorBlock',
    el('div', { class: 's-chips' }, chips.flatMap(([, chip, bubble]) => [chip, bubble])),
    sentence(tr('Zaznaczone fragmenty są wycinane z filmów.'), 'SponsorBlock',
      tr('Nie dotyczy oficjalnego audio z YouTube Music. Co znaczy kategoria, pokaże najechanie myszą albo przytrzymanie palcem.')));
  function draw() {
    for (const [id, chip] of chips) chip.setAttribute('aria-checked', String(on.has(id)));
    const n = SB_CATEGORIES.filter(([id]) => on.has(id)).length;
    f.note(n ? tr('{n} z {total} kategorii', { n, total: SB_CATEGORIES.length }) : tr('nic nie wycina'));
  }
  draw();
  return f.el;
}

function paceFold() {
  const kbOf = () => (state.settings.rate_limit_bps ? Math.round(state.settings.rate_limit_bps / 1024) : null);
  const albums = ui.buttonRow([{ value: 1, label: '1' }, { value: 2, label: '2' }], state.settings.parallel_albums, async (v) => {
    if (!(await save({ parallel_albums: v }))) albums.set(state.settings.parallel_albums);
    draw();
  }, { label: tr('Albumy naraz') });
  const rate = el('input', { class: 's-input', attrs: { type: 'number', min: 1, step: 1, inputmode: 'numeric', placeholder: tr('bez limitu') } });
  rate.addEventListener('change', async () => {
    const kb = rate.value.trim() ? Math.round(Number(rate.value)) : null;
    if ((kb === null || kb >= 1) && await save({ rate_limit_bps: kb === null ? null : kb * 1024 })) {
      ui.toast(tr('Zapisano limit prędkości.'), { kind: 'ok', timeout: 2500 });
    }
    draw();
  });
  const f = fold(tr('Tempo pobierania'),
    el('div', { class: 's-pace' },
      el('div', { class: 's-field' }, el('span', { class: 'small muted', text: tr('Albumy naraz') }), albums.el),
      el('label', { class: 's-field' }, el('span', { class: 'small muted', text: tr('Limit prędkości, kB/s') }), rate)),
    small(tr('W każdym albumie 3 utwory naraz.')));
  function draw() {
    const kb = kbOf();
    rate.value = kb === null ? '' : String(kb);
    f.note([state.settings.parallel_albums === 2 ? tr('2 albumy naraz') : tr('1 album naraz'),
      kb === null ? tr('bez limitu') : tr('do {n} kB/s', { n: kb })].join(', '));
  }
  draw();
  return f.el;
}

function coversFold() {
  const list = el('ol', { class: 's-rows' });
  const f = fold(tr('Kolejność źródeł okładek'), list, small(tr('Pierwsze źródło ma pierwszeństwo przy wyborze okładki.')));
  const nameOf = (src) => COVER_LABELS[src] || src;
  const arrow = (src, i, delta) => {
    const b = button('', () => move(i, delta), { kind: 'ghost icon-only s-square', iconName: delta < 0 ? 'arrow-up' : 'arrow-down', title: delta < 0 ? tr('W górę') : tr('W dół') });
    b.setAttribute('aria-label', `${b.title}: ${nameOf(src)}`);
    b.disabled = i + delta < 0 || i + delta >= state.settings.cover_sources_order.length;
    return b;
  };
  function draw() {
    const order = state.settings.cover_sources_order;
    list.replaceChildren(...order.map((src, i) => el('li', {},
      el('span', { class: 's-grow', text: `${i + 1}. ${nameOf(src)}` }), arrow(src, i, -1), arrow(src, i, 1))));
    f.note(tr('najpierw {source}', { source: nameOf(order[0]) }));
  }
  let moving = false;
  async function move(i, delta) {
    if (moving) return; // the rows still show the old order
    moving = true;
    const order = [...state.settings.cover_sources_order];
    const j = i + delta;
    [order[i], order[j]] = [order[j], order[i]];
    const moved = await save({ cover_sources_order: order });
    moving = false;
    draw();
    // The rows are new: keep the keyboard on the source that moved.
    const [up, down] = list.children[moved ? j : i].querySelectorAll('button');
    const [same, other] = delta < 0 ? [up, down] : [down, up];
    (same.disabled ? other : same).focus();
  }
  draw();
  return f.el;
}

function cookiesFold() {
  const file = el('input', { class: 'hidden', attrs: { type: 'file', accept: '.txt,text/plain' } });
  const actions = el('div', { class: 's-actions' });
  const f = fold(tr('Plik cookies'),
    actions, file,
    warnLine(tr('Używa Twojego konta YouTube. Przy nadużyciu blokada może dotknąć konto.')),
    sentence(tr('Potrzebny tylko przy treściach 18+, dla członków kanału albo gdy YouTube pisze „Sign in to confirm you’re not a bot”.'), tr('Plik cookies'),
      tr('cookies.txt to zapis Twojej zalogowanej sesji YouTube, wyeksportowany z przeglądarki. Eksportuj z okna prywatnego (incognito) i zamknij je, żeby YouTube nie unieważnił sesji. Plik zostaje na tym komputerze; aplikacja przekazuje go tylko do yt-dlp.'), [
      // Checked 2026-12-10: https://github.com/yt-dlp/yt-dlp/wiki/Extractors#exporting-youtube-cookies
      docLink(tr('Jak wyeksportować cookies z YouTube'), 'https://github.com/yt-dlp/yt-dlp/wiki/Extractors#exporting-youtube-cookies'),
      // Checked 2026-12-10: https://github.com/yt-dlp/yt-dlp/wiki/FAQ#how-do-i-pass-cookies-to-yt-dlp
      docLink(tr('Format pliku i dodatki do przeglądarek'), 'https://github.com/yt-dlp/yt-dlp/wiki/FAQ#how-do-i-pass-cookies-to-yt-dlp')]));
  file.addEventListener('change', async () => {
    const chosen = file.files[0];
    file.value = '';
    if (!chosen) return;
    const form = new FormData();
    form.append('file', chosen);
    try {
      await api.post('/settings/cookies', form);
      setPresent(true);
      ui.toast(tr('Wgrano plik cookies.'), { kind: 'ok', timeout: 3000 });
    } catch (err) {
      ui.toast(api.errorMessage(err, tr('Nie udało się wgrać pliku cookies.')), { kind: 'error' });
    }
  });
  // present: null when the status could not be read.
  function setPresent(present) {
    f.note(present === null ? tr('nie udało się sprawdzić') : present ? tr('wgrany') : tr('nie wgrano'));
    actions.replaceChildren(
      button(present ? tr('Wgraj nowy plik') : tr('Wgraj cookies.txt'), () => file.click(), { kind: 'outline s-big', iconName: 'file-text' }),
      ...(present ? [button(tr('Usuń'), async () => {
        try { await api.del('/settings/cookies'); setPresent(false); } catch (err) { ui.toast(api.errorMessage(err), { kind: 'error' }); }
      }, { kind: 'link', iconName: 'trash-2' })] : []));
  }
  setPresent(state.status && state.status.cookies ? !!state.status.cookies.present : null);
  return f.el;
}

function potFold() {
  const pot = state.status && state.status.pot;
  const plugin = pot && pot.plugin ? `${pot.plugin}${pot.version ? ` ${pot.version}` : ''}` : 'bgutil-ytdlp-pot-provider';
  const f = fold(tr('Tokeny PO'),
    // == T24: real status from GET /system/status (pot) ==
    pot && pot.problem ? warnLine(tr('Włączone poleceniem, ale nieczynne: {problem}. Uruchom ponownie polecenie poniżej.', { problem: pot.problem })) : null,
    copyCommand('dlad pot on'),
    sentence(tr('Włącz, gdy pobieranie kończy się błędem 403 albo komunikatem o tokenie PO, a aktualizacja yt-dlp nie pomogła.'), tr('Tokeny PO'),
      tr('Token PO (Proof of Origin) to dowód, że zapytanie wysyła prawdziwa aplikacja YouTube. YouTube może go żądać przy pobieraniu. Domyślnie wyłączone. Polecenie w terminalu dodaje wtyczkę {plugin} i uruchamia lokalny serwer tokenów; wyłącza je „dlad pot off”.', { plugin }), [
      // Checked 2026-12-10: https://github.com/yt-dlp/yt-dlp/wiki/PO-Token-Guide
      docLink(tr('Poradnik tokenów PO (yt-dlp)'), 'https://github.com/yt-dlp/yt-dlp/wiki/PO-Token-Guide')]));
  if (!pot) f.note(tr('nie udało się sprawdzić'));
  else if (pot.problem) f.note(tr('włączone, ale nie działa'), true);
  else f.note(pot.enabled ? tr('włączone') : tr('wyłączone'));
  return f.el;
}

function toolsFold() {
  const st = state.status;
  if (!st) {
    const f = fold(tr('Narzędzia i instalacja'), el('p', { text: tr('Nie udało się odczytać listy narzędzi. Przeładuj stronę, żeby spróbować ponownie.') }));
    f.note(tr('nie udało się sprawdzić'), true);
    return f.el;
  }
  // `source` (base | pylib) is shown in words on the update row, not here (user decision 2026-12-12).
  const versions = Object.entries(st.versions || {}).filter(([k, v]) => k !== 'source' && typeof v === 'string');
  const tools = [
    ...Object.entries(st.tools || {}).map(([k, t]) => ({
      name: TOOL_LABELS[k] || k,
      ok: t.ok,
      text: t.version ? `${t.version}${!t.ok && t.min ? ` (${tr('wymagane {min}', { min: t.min })})` : ''}` : tr('brak'),
    })),
    ...versions.map(([k, v]) => ({ name: k, ok: true, text: k === 'yt_dlp' ? ui.formatDateVersion(v) : v })),
    // The server sends yt_dlp: null when the helper process cannot load it.
    ...(st.versions && typeof st.versions.yt_dlp === 'string' ? [] : [{ name: 'yt-dlp', ok: false, text: tr('nie udało się sprawdzić') }]),
  ];
  const mode = st.mode === 'container' ? tr('kontenerowy') : st.mode === 'native' ? tr('natywny') : (st.mode || '?');
  const f = fold(tr('Narzędzia i instalacja'),
    el('ul', { class: 's-rows' }, tools.map((t) => el('li', {}, el('span', { class: 's-grow', text: t.name }),
      t.ok ? el('span', { class: 'muted', text: t.text }) : el('span', { class: 'warn-line' }, icon('alert'), el('span', { text: t.text }))))),
    small(`${tr('Tryb instalacji: {mode}', { mode })}${st.app_version ? `, dlad ${st.app_version}` : ''}`));
  const broken = tools.filter((t) => !t.ok).map((t) => t.name);
  if (broken.length) f.note(tr('wymaga uwagi: {names}', { names: broken.join(', ') }), true);
  else f.note(tr('wszystko działa'));
  return f.el;
}

// ---------------------------------------------------------------- screen
const group = (title, ...folds) => el('section', { class: 's-group' }, el('h2', { text: title }), el('div', { class: 's-folds' }, ...folds));

async function load() {
  root.replaceChildren(el('h1', { text: tr('Ustawienia') }), el('p', { class: 'muted', text: tr('Wczytywanie…') }));
  try {
    const [settings, status, folder] = await Promise.all([
      api.get('/settings'), api.get('/system/status').catch(() => null), api.get('/music-folder').catch(() => null)]);
    Object.assign(state, { settings, status, folder });
  } catch (err) {
    root.replaceChildren(el('h1', { text: tr('Ustawienia') }),
      warnLine(api.errorMessage(err, tr('Nie udało się wczytać ustawień.'))),
      el('div', {}, button(tr('Spróbuj ponownie'), load, { kind: 'outline s-big', iconName: 'rotate-ccw' })));
    return;
  }
  const slot = el('div', { class: 's-slot' });
  root.replaceChildren(el('div', { class: 's-cols' },
    el('div', { class: 's-main' },
      el('header', {}, el('h1', { text: tr('Ustawienia') }), small(tr('Zmiany zapisują się od razu.'))),
      formatSection(), nameSection(), foldersSection(), languageSection(), themeSection(), habitsSection()),
    el('div', { class: 's-groups' },
      group(tr('Pobieranie'), sponsorFold(), paceFold(), coversFold()),
      group(tr('Dostęp do YouTube'), cookiesFold(), potFold()),
      group(tr('Aktualizacje i narzędzia'), slot, toolsFold()))));
  ui.renderSlots('settings.sections', slot, { api, ui, settings: state.settings, status: state.status });
}

function render(container) {
  ui.loadCss('settings');
  root = container;
  load();
}

onFolderChange(refreshFolders);
api.subscribe('queue', (type, data) => {
  if (type === 'queue.changed' && data) setFolderBusy(Boolean(data.active || data.queued));
});

ui.registerScreen('settings', { render });

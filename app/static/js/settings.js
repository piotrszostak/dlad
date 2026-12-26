// Screen "Ustawienia" (owner: T16). Settings: app/settings.py (presets are not shown, docs/decyzje.md); folders, tools and
// cookies: GET /system/status (app/api/system.py). Extra sections via slot "settings.sections".
import * as api from './api.js';
import * as ui from './ui.js';
import { DEFAULT_TILES, joinTiles, parseTiles, tileEditor } from './template-tiles.js';
import { tr } from './i18n.js';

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
const SB_CATEGORIES = [
  ['music_offtopic', tr('Fragmenty bez muzyki')], ['sponsor', 'Sponsor'], ['selfpromo', tr('Autopromocja')],
  ['intro', tr('Wstęp')], ['outro', tr('Zakończenie')], ['interaction', tr('Prośby o subskrypcję')],
  ['preview', tr('Zapowiedź')], ['filler', tr('Wypełniacz')], ['hook', tr('Zajawka i powitanie')],
];
const TOOL_LABELS = { ffmpeg: 'ffmpeg', deno: 'Deno', ytmusicapi: 'ytmusicapi' };

const state = { settings: null, status: null };
let root;

// ---------------------------------------------------------------- helpers
async function save(patch) {
  try {
    state.settings = await api.put('/settings', patch);
    return true;
  } catch (err) {
    ui.toast(api.errorMessage(err, tr('Nie udało się zapisać ustawień.')), { kind: 'error' });
    return false;
  }
}

// Optional hint is folded behind an "i" button (ui.info) next to the heading or label.
function hintButton(hint, about) {
  return hint ? ui.info(hint, { label: tr('Wyjaśnienie: {about}', { about }) }).el : null;
}

function card({ title, iconName, hint = null }, ...children) {
  return el('section', { class: 's-card' },
    el('div', { class: 's-head' }, el('h2', {}, icon(iconName), el('span', { text: title })), hintButton(hint, title)),
    ...children);
}

function row(label, control, hint = null) {
  return el('div', { class: 's-row' },
    el('div', { class: 's-label' }, el('span', { text: label }), hintButton(hint, label)),
    control);
}

function dot(ok) {
  return el('span', { class: `s-dot ${ok ? 'ok' : 'bad'}`, attrs: { 'aria-label': ok ? tr('w porządku') : tr('problem') } });
}

function fact(iconName, text) {
  return el('li', {}, icon(iconName), el('span', { text }));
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
  }, { kind: 'ghost icon-only', iconName: 'copy', title: tr('Kopiuj') }));
}

function savingToggle(label, value, patchFor) {
  const t = ui.toggle(label, value, async (on) => { if (!(await save(patchFor(on)))) t.set(!on); });
  return t;
}

// Template chooser: built-in buttons, tiles (template-tiles.js) and own field, with a debounced live preview.
function templatePicker(initial, onValid) {
  const input = el('input', { class: 'input mono', attrs: { type: 'text', spellcheck: 'false', 'aria-label': tr('Własny szablon nazwy') } });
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
        el('span', { class: 'faint small', text: EXAMPLE_LABELS[i] || '' }), el('code', { text: ex }))));
      onValid(v);
    } catch (err) {
      if (n !== seq) return;
      out.replaceChildren(el('p', { class: 's-error', text: api.errorMessage(err, tr('Nieprawidłowy szablon nazwy.')) }));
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
function languageCard() {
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
        content: el('p', { text: tr('Strona wczyta się od nowa, a linki wklejone na ekranie Pobierz znikną. Pobierania w kolejce działają dalej.') }),
        actions: [
          { label: tr('Zmień język'), kind: 'primary', onClick: () => { confirmed = true; apply(v); } },
          { label: tr('Anuluj'), onClick: () => {} },
        ],
      });
      m.el.addEventListener('close', () => { if (!confirmed) row.set(saved); });
    }, { label: tr('Język') });
  return card({ title: 'Język / Language', iconName: 'languages',
    hint: tr('Automatycznie: polski, gdy przeglądarka jest po polsku, a w innym wypadku angielski. Wybór dotyczy całej aplikacji i polecenia dlad. Zmiana języka zmienia też nazwę folderu z playlistami (Playlisty albo Playlists). Uwagi, logi i nazwy utworów zapisane wcześniej zostają w języku, w którym powstały.') },
    row.el);
}

function foldersCard() {
  const folders = state.status ? state.status.folders || [] : [];
  const list = el('ul', { class: 's-list' }, folders.map((f) => el('li', {},
    dot(f.exists && f.writable),
    el('code', { class: 's-path', text: f.path }),
    el('span', { class: 'faint small', text: f.role === 'library' ? tr('biblioteka') : tr('dodatkowy') }),
    el('span', { class: 'small muted', text: !f.exists ? tr('nie istnieje') : f.writable ? tr('zapisywalny') : tr('brak zapisu') }))));
  return card({ title: tr('Foldery'), iconName: 'folder-open',
    hint: tr('Nowy folder dodasz w terminalu. Aplikacja uruchomi się wtedy ponownie.') },
    list,
    copyCommand(tr('dlad folder add <ścieżka>')));
}

function downloadCard() {
  const s = state.settings;
  const fmt = ui.buttonRow(FORMATS, s.default_format, async (v) => {
    if (!(await save({ default_format: v }))) fmt.set(state.settings.default_format);
  }, { label: tr('Domyślny format') });
  const tpl = templatePicker(s.template, (v) => { if (v !== state.settings.template) save({ template: v }); });
  const discs = ui.buttonRow([{ value: 'single', label: tr('Jednopłytowe') }, { value: 'multi', label: tr('Wielopłytowe') }], s.release_discs,
    async (v) => { if (!(await save({ release_discs: v }))) discs.set(state.settings.release_discs); }, { label: tr('Preferowane wydanie') });
  return card({ title: tr('Pobieranie'), iconName: 'download' },
    row(tr('Domyślny format'), fmt.el, tr('opus i m4a bez ponownej konwersji, mp3 najbardziej zgodny')),
    row(tr('Szablon nazwy'), tpl, tr('Podgląd na przykładowym albumie. Rozszerzenie dochodzi samo.')),
    row(tr('Preferowane wydanie'), discs.el, tr('Ten sam album bywa wydany na jednej płycie i na kilku, np. na podwójnym winylu. Przy tej samej liczbie utworów aplikacja wybierze wydanie wskazane tutaj. Jednopłytowe daje nazwy „01 - Tytuł”, wielopłytowe „1-01 - Tytuł”. Gdy Deezer dzieli album na płyty, zawsze pierwszeństwo ma wielopłytowe. Zmiana działa od następnego wklejonego linku.')));
}

function coversCard() {
  const list = el('ol', { class: 's-order' });
  const draw = () => list.replaceChildren(...state.settings.cover_sources_order.map((src, i, arr) => el('li', {},
    el('span', { class: 'faint s-num', text: String(i + 1) }),
    el('span', { class: 's-grow', text: COVER_LABELS[src] || src }),
    button('', () => move(i, -1), { kind: 'ghost icon-only up', iconName: 'arrow-up', title: tr('W górę') }),
    button('', () => move(i, 1), { kind: 'ghost icon-only down', iconName: 'arrow-down', title: tr('W dół') }))));
  const move = async (i, delta) => {
    const order = [...state.settings.cover_sources_order];
    const j = i + delta;
    if (j < 0 || j >= order.length) return;
    [order[i], order[j]] = [order[j], order[i]];
    await save({ cover_sources_order: order });
    draw();
  };
  draw();
  return card({ title: tr('Źródła okładek'), iconName: 'image', hint: tr('Pierwsze źródło ma pierwszeństwo przy wyborze okładki.') }, list);
}

function processingCard() {
  const s = state.settings;
  const cats = new Set(s.sponsorblock_categories || []);
  const toggles = SB_CATEGORIES.map(([id, label]) => {
    const t = ui.toggle(label, cats.has(id), async (on) => {
      const next = new Set(state.settings.sponsorblock_categories || []);
      if (on) next.add(id); else next.delete(id);
      if (!(await save({ sponsorblock_categories: [...next] }))) t.set(!on);
    });
    return t.el;
  });
  return card({ title: tr('Dźwięk'), iconName: 'volume-2' },
    row('ReplayGain', savingToggle(tr('Wyrównuj głośność (tagi ReplayGain)'), s.replaygain, (on) => ({ replaygain: on })).el),
    row('SponsorBlock', el('div', { class: 's-grid' }, toggles),
      tr('Wycinane fragmenty filmów. Nie dotyczy oficjalnego audio z YouTube Music.')));
}

function queueCard() {
  const s = state.settings;
  const par = ui.buttonRow([{ value: 1, label: '1 album' }, { value: 2, label: tr('2 albumy') }], s.parallel_albums,
    async (v) => { if (!(await save({ parallel_albums: v }))) par.set(state.settings.parallel_albums); });
  const rate = el('input', { class: 'input s-num-input', attrs: { type: 'number', min: 1, step: 1, placeholder: tr('bez limitu'), 'aria-label': tr('Limit prędkości w kB/s') } });
  rate.value = s.rate_limit_bps ? String(Math.round(s.rate_limit_bps / 1024)) : '';
  rate.addEventListener('change', async () => {
    const kb = rate.value.trim() ? Math.round(Number(rate.value)) : null;
    if (kb !== null && !(kb >= 1)) { rate.value = ''; return; }
    if (await save({ rate_limit_bps: kb === null ? null : kb * 1024 })) ui.toast(tr('Zapisano limit prędkości.'), { kind: 'ok', timeout: 2500 });
  });
  return card({ title: tr('Kolejka'), iconName: 'queue' },
    row(tr('Równolegle'), par.el, tr('W każdym albumie 3 utwory naraz.')),
    row(tr('Limit prędkości'), el('div', { class: 's-inline' }, rate, el('span', { class: 'muted', text: 'kB/s' })), tr('Puste pole = bez limitu.')));
}

function cookiesCard() {
  const box = el('div', { class: 's-cookies' });
  const file = el('input', { class: 'hidden', attrs: { type: 'file', accept: '.txt,text/plain' } });
  file.addEventListener('change', async () => {
    const f = file.files[0];
    file.value = '';
    if (!f) return;
    const form = new FormData();
    form.append('file', f);
    try {
      await api.post('/settings/cookies', form);
      setPresent(true);
      ui.toast(tr('Wgrano plik cookies.'), { kind: 'ok', timeout: 3000 });
    } catch (err) {
      ui.toast(api.errorMessage(err, tr('Nie udało się wgrać pliku cookies.')), { kind: 'error' });
    }
  });
  const setPresent = (present) => {
    if (state.status) state.status.cookies = { present };
    box.replaceChildren(
      el('div', { class: 's-inline' }, dot(present), el('span', { text: present ? tr('Plik cookies jest wgrany.') : tr('Brak pliku cookies.') })),
      el('div', { class: 's-inline' },
        button(present ? tr('Wgraj nowy plik') : tr('Wgraj cookies.txt'), () => file.click(), { kind: 'small', iconName: 'file-text' }),
        present ? button(tr('Usuń'), async () => {
          try { await api.del('/settings/cookies'); setPresent(false); } catch (err) { ui.toast(api.errorMessage(err), { kind: 'error' }); }
        }, { kind: 'small ghost', iconName: 'trash-2' }) : null));
  };
  setPresent(!!(state.status && state.status.cookies && state.status.cookies.present));
  return card({ title: 'Cookies', iconName: 'cookie',
    hint: tr('cookies.txt to zapis Twojej zalogowanej sesji YouTube, wyeksportowany z przeglądarki.') },
    el('ul', { class: 's-facts' },
      fact('check', tr('Potrzebny tylko przy treściach 18+, dla członków kanału albo gdy YouTube pisze „Sign in to confirm you’re not a bot”.')),
      fact('download', tr('Eksportuj z okna prywatnego (incognito) i zamknij je, żeby YouTube nie unieważnił sesji.')),
      fact('folder', tr('Plik zostaje na tym komputerze; aplikacja przekazuje go tylko do yt-dlp.'))),
    el('p', { class: 's-warn' }, icon('alert'), el('span', {
      text: tr('Używa Twojego konta YouTube. Przy nadużyciu blokada może dotknąć konto.'),
    })),
    el('div', { class: 's-links' },
      // Checked 2026-12-10: https://github.com/yt-dlp/yt-dlp/wiki/Extractors#exporting-youtube-cookies
      docLink(tr('Jak wyeksportować cookies z YouTube'), 'https://github.com/yt-dlp/yt-dlp/wiki/Extractors#exporting-youtube-cookies'),
      // Checked 2026-12-10: https://github.com/yt-dlp/yt-dlp/wiki/FAQ#how-do-i-pass-cookies-to-yt-dlp
      docLink(tr('Format pliku i dodatki do przeglądarek'), 'https://github.com/yt-dlp/yt-dlp/wiki/FAQ#how-do-i-pass-cookies-to-yt-dlp')),
    box, file);
}

function toolsCard() {
  const st = state.status || {};
  const tools = Object.entries(st.tools || {}).map(([k, t]) => el('li', {}, dot(t.ok),
    el('span', { class: 's-grow', text: TOOL_LABELS[k] || k }),
    el('span', { class: 'muted small', text: t.version ? `${t.version}${!t.ok && t.min ? ` (${tr('wymagane {min}', { min: t.min })})` : ''}` : tr('brak') })));
  // `source` (base | pylib) is shown in words on the update card, not here (user decision 2026-12-12).
  const versions = Object.entries(st.versions || {}).filter(([k, v]) => k !== 'source' && typeof v === 'string').map(([k, v]) => el('li', {},
    dot(true), el('span', { class: 's-grow', text: k }), el('span', { class: 'muted small', text: k === 'yt_dlp' ? ui.formatDateVersion(v) : v })));
  if (!st.versions) versions.push(el('li', {}, dot(false), el('span', { class: 's-grow', text: 'yt-dlp' }), el('span', { class: 'muted small', text: tr('nie udało się sprawdzić') })));
  const mode = st.mode === 'container' ? tr('kontenerowy') : st.mode === 'native' ? tr('natywny') : (st.mode || '?');
  return card({ title: tr('Narzędzia'), iconName: 'wrench' },
    el('p', { class: 'muted small', text: `${tr('Tryb instalacji: {mode}', { mode })}${st.app_version ? ` · dlad ${st.app_version}` : ''}` }),
    el('ul', { class: 's-list' }, tools, versions));
}

function potCard() {
  const pot = (state.status && state.status.pot) || {};
  const on = !!pot.enabled;
  const plugin = pot.plugin ? `${pot.plugin}${pot.version ? ` ${pot.version}` : ''}` : 'bgutil-ytdlp-pot-provider';
  return card({ title: tr('Tokeny PO'), iconName: 'key-round',
    hint: tr('Token PO (Proof of Origin) to dowód, że zapytanie wysyła prawdziwa aplikacja YouTube. YouTube może go żądać przy pobieraniu.') },
    el('div', { class: 's-inline' }, dot(on), el('span', { text: on ? tr('Włączone') : tr('Wyłączone') })),
    el('ul', { class: 's-facts' },
      // == T24: real status from GET /system/status (pot) ==
      pot.problem ? fact('alert', tr('Włączone poleceniem, ale nieczynne: {problem}. Uruchom ponownie polecenie poniżej.', { problem: pot.problem })) : null,
      fact('alert', tr('Włącz, gdy pobieranie kończy się błędem 403 albo komunikatem o tokenie PO, a aktualizacja yt-dlp nie pomogła.')),
      fact('settings', tr('Domyślnie wyłączone. Polecenie w terminalu dodaje wtyczkę {plugin} i uruchamia lokalny serwer tokenów; wyłącza je „dlad pot off”.', { plugin }))),
    copyCommand('dlad pot on'),
    el('div', { class: 's-links' },
      // Checked 2026-12-10: https://github.com/yt-dlp/yt-dlp/wiki/PO-Token-Guide
      docLink(tr('Poradnik tokenów PO (yt-dlp)'), 'https://github.com/yt-dlp/yt-dlp/wiki/PO-Token-Guide')));
}

// ---------------------------------------------------------------- screen
async function load() {
  root.replaceChildren(el('h1', { text: tr('Ustawienia') }), el('p', { class: 'muted', text: tr('Wczytywanie…') }));
  try {
    const [settings, status] = await Promise.all([
      api.get('/settings'), api.get('/system/status').catch(() => null)]);
    Object.assign(state, { settings, status });
  } catch (err) {
    root.replaceChildren(el('h1', { text: tr('Ustawienia') }),
      el('p', { class: 's-error', text: api.errorMessage(err, tr('Nie udało się wczytać ustawień.')) }),
      el('div', {}, button(tr('Spróbuj ponownie'), load, { kind: 'small', iconName: 'rotate-ccw' })));
    return;
  }
  const slot = el('div', { class: 's-slot' });
  root.replaceChildren(el('h1', { text: tr('Ustawienia') }),
    el('div', { class: 's-cols' }, languageCard(),
      el('div', { class: 's-col' }, foldersCard(), downloadCard(), processingCard()),
      el('div', { class: 's-col' }, queueCard(), coversCard(), cookiesCard(), toolsCard(), potCard(), slot)));
  ui.renderSlots('settings.sections', slot, { api, ui, settings: state.settings, status: state.status });
}

function render(container) {
  ui.loadCss('settings');
  root = container;
  load();
}

ui.registerScreen('settings', { render });

// Screen "Ustawienia" (owner: T16). Settings and presets: app/settings.py; folders, tools and
// cookies: GET /system/status (app/api/system.py). Extra sections via slot "settings.sections".
import * as api from './api.js';
import * as ui from './ui.js';

const { el, icon, button } = ui;

const FORMATS = [
  { value: 'opus', label: 'opus', hint: 'Bez ponownej konwersji: YouTube trzyma dźwięk w opusie.' },
  { value: 'm4a', label: 'm4a', hint: 'Bez ponownej konwersji, gdy źródłem jest AAC.' },
  { value: 'mp3', label: 'mp3', hint: 'Najbardziej zgodny ze sprzętem; jedyny format kodowany od nowa (V0).' },
];
// Same strings as TEMPLATE_* in app/models.py.
const TEMPLATES = [
  { value: '%(album_artist)s/%(album)s/%(disc_number&{}-|)s%(track_number)02d - %(title)s', label: 'Domyślny', hint: 'Wykonawca/Album/01 - Tytuł' },
  { value: '%(album_artist)s/%(album)s%(release_year& ({})|)s/%(disc_number&{}-|)s%(track_number)02d - %(title)s', label: 'Z rokiem', hint: 'Wykonawca/Album (Rok)/01 - Tytuł' },
  { value: '%(album_artist)s - %(album)s/%(disc_number&{}-|)s%(track_number)02d %(title)s', label: 'Płaski', hint: 'Wykonawca - Album/01 Tytuł' },
];
const CUSTOM = '__custom';
const INHERIT = '__inherit';
const EXAMPLE_LABELS = ['Album', 'Album dwupłytowy (płyta 2)', 'Album bez roku'];
const COVER_LABELS = { coverartarchive: 'Cover Art Archive', itunes: 'iTunes', deezer: 'Deezer', youtube: 'YouTube' };
const SB_CATEGORIES = [
  ['music_offtopic', 'Fragmenty bez muzyki'], ['sponsor', 'Sponsor'], ['selfpromo', 'Autopromocja'],
  ['intro', 'Wstęp'], ['outro', 'Zakończenie'], ['interaction', 'Prośby o subskrypcję'],
  ['preview', 'Zapowiedź'], ['filler', 'Wypełniacz'],
];
const TOOL_LABELS = { ffmpeg: 'ffmpeg', deno: 'Deno', ytmusicapi: 'ytmusicapi' };

const state = { settings: null, presets: [], status: null };
let root;

// ---------------------------------------------------------------- helpers
async function save(patch) {
  try {
    state.settings = await api.put('/settings', patch);
    return true;
  } catch (err) {
    ui.toast(api.errorMessage(err, 'Nie udało się zapisać ustawień.'), { kind: 'error' });
    return false;
  }
}

function card(title, ...children) {
  return el('section', { class: 's-card' }, el('h2', { text: title }), ...children);
}

function row(label, control, hint = null) {
  return el('div', { class: 's-row' },
    el('div', { class: 's-label' }, el('span', { text: label }), hint ? el('span', { class: 'faint small', text: hint }) : null),
    control);
}

function dot(ok) {
  return el('span', { class: `s-dot ${ok ? 'ok' : 'bad'}`, attrs: { 'aria-label': ok ? 'w porządku' : 'problem' } });
}

function copyCommand(text) {
  const code = el('code', { text });
  return el('div', { class: 's-cmd' }, code, button('Kopiuj', async () => {
    try {
      await navigator.clipboard.writeText(text);
      ui.toast('Skopiowano polecenie.', { kind: 'ok', timeout: 2500 });
    } catch {
      getSelection().selectAllChildren(code);
      ui.toast('Zaznaczono polecenie: skopiuj je skrótem Ctrl+C.');
    }
  }, { kind: 'small' }));
}

function savingToggle(label, value, patchFor) {
  const t = ui.toggle(label, value, async (on) => { if (!(await save(patchFor(on)))) t.set(!on); });
  return t;
}

// Template chooser: built-in buttons + own field with a debounced live preview.
// extra: [{value, label}] buttons placed first (e.g. "inherit"); onValid(template|INHERIT).
function templatePicker(initial, onValid, { extra = [] } = {}) {
  const input = el('input', { class: 'input mono', attrs: { type: 'text', spellcheck: 'false', 'aria-label': 'Własny szablon nazwy' } });
  const out = el('div', { class: 's-examples', attrs: { 'aria-live': 'polite' } });
  const options = [...extra, ...TEMPLATES, { value: CUSTOM, label: 'Własny' }];
  const choiceOf = (v) => (options.some((o) => o.value === v) ? v : CUSTOM);
  const buttons = ui.buttonRow(options, choiceOf(initial), (v) => {
    if (v === CUSTOM) { input.hidden = false; input.focus(); return; }
    if (v !== INHERIT) input.value = v;
    input.hidden = true;
    check(v);
  }, { label: 'Szablon nazwy' });
  let timer = null;
  let seq = 0;
  async function check(v) {
    const n = ++seq;
    if (v === INHERIT) {
      out.replaceChildren(el('p', { class: 'faint small', text: 'Zestaw użyje szablonu z ustawień ogólnych.' }));
      onValid(INHERIT);
      return;
    }
    try {
      const res = await api.post('/settings/template-preview', { template: v });
      if (n !== seq) return;
      out.replaceChildren(...(res.examples || []).map((ex, i) => el('div', { class: 's-ex' },
        el('span', { class: 'faint small', text: EXAMPLE_LABELS[i] || '' }), el('code', { text: ex }))));
      onValid(v);
    } catch (err) {
      if (n !== seq) return;
      out.replaceChildren(el('p', { class: 's-error', text: api.errorMessage(err, 'Nieprawidłowy szablon nazwy.') }));
    }
  }
  input.value = initial && initial !== INHERIT ? initial : TEMPLATES[0].value;
  input.hidden = choiceOf(initial) !== CUSTOM;
  input.addEventListener('input', () => {
    clearTimeout(timer);
    buttons.set(choiceOf(input.value));
    timer = setTimeout(() => check(input.value), 300);
  });
  check(initial || TEMPLATES[0].value);
  return el('div', { class: 's-template' }, buttons.el, input, out);
}

// ---------------------------------------------------------------- sections
function foldersCard() {
  const folders = state.status ? state.status.folders || [] : [];
  const list = el('ul', { class: 's-list' }, folders.map((f) => el('li', {},
    dot(f.exists && f.writable),
    el('code', { class: 's-path', text: f.path }),
    el('span', { class: 'faint small', text: f.role === 'library' ? 'biblioteka' : 'dodatkowy' }),
    el('span', { class: 'small muted', text: !f.exists ? 'nie istnieje' : f.writable ? 'zapisywalny' : 'brak zapisu' }))));
  return card('Foldery', list,
    el('p', { class: 'muted small', text: 'Nowy folder dodasz w terminalu. Aplikacja uruchomi się wtedy ponownie.' }),
    copyCommand('dlad folder add <ścieżka>'));
}

function downloadCard() {
  const s = state.settings;
  const presetBox = el('div', { class: 's-row' });
  state.drawDefault = () => {
    const r = ui.buttonRow(state.presets.map((p) => ({ value: p.id, label: p.name })), state.settings.default_preset,
      async (v) => { if (!(await save({ default_preset: v }))) r.set(state.settings.default_preset); },
      { label: 'Domyślny zestaw' });
    presetBox.replaceChildren(row('Domyślny zestaw', r.el));
  };
  state.drawDefault();
  const fmt = ui.buttonRow(FORMATS, s.default_format, async (v) => {
    if (!(await save({ default_format: v }))) fmt.set(state.settings.default_format);
  }, { label: 'Domyślny format' });
  const tpl = templatePicker(s.template, (v) => { if (v !== state.settings.template) save({ template: v }); });
  return card('Pobieranie',
    presetBox,
    row('Domyślny format', fmt.el, 'opus i m4a bez ponownej konwersji, mp3 najbardziej zgodny'),
    row('Szablon nazwy', tpl, 'Podgląd na przykładowym albumie. Rozszerzenie dochodzi samo.'));
}

function presetsCard() {
  const list = el('ul', { class: 's-list' });
  const draw = () => list.replaceChildren(...state.presets.map((p) => el('li', {},
    el('strong', { class: 's-grow', text: p.name }),
    el('span', { class: 'muted small', text: [p.data.format, p.builtin ? 'wbudowany' : ''].filter(Boolean).join(' · ') }),
    button('Edytuj', () => editPreset(p, draw), { kind: 'small', iconName: 'pencil' }),
    p.builtin ? null : button('', () => removePreset(p, draw), { kind: 'small ghost icon-only', iconName: 'x', title: 'Usuń zestaw' }))));
  draw();
  return card('Zestawy ustawień', list,
    el('div', {}, button('Nowy zestaw', () => editPreset(null, draw), { kind: 'small' })));
}

async function reloadPresets(draw) {
  [state.presets, state.settings] = await Promise.all([api.get('/presets'), api.get('/settings')]);
  draw();
  state.drawDefault();
}

function removePreset(p, draw) {
  ui.modal({
    title: 'Usunąć zestaw?',
    content: el('p', { text: `Zestaw „${p.name}” zniknie z listy. Pobrane pliki zostaną.` }),
    actions: [{ label: 'Anuluj', kind: 'ghost', onClick: () => {} }, {
      label: 'Usuń', kind: 'primary', onClick: () => {
        api.del(`/presets/${encodeURIComponent(p.id)}`).then(() => reloadPresets(draw))
          .catch((err) => ui.toast(api.errorMessage(err), { kind: 'error' }));
      },
    }],
  });
}

// Key-value editor for whitelisted yt-dlp options; values are parsed as JSON when possible.
function kvEditor(obj) {
  const rows = el('div', { class: 's-kv' });
  const add = (k = '', v = '') => {
    const key = el('input', { class: 'input mono', attrs: { placeholder: 'opcja, np. retries', 'aria-label': 'Nazwa opcji' } });
    const val = el('input', { class: 'input mono', attrs: { placeholder: 'wartość', 'aria-label': 'Wartość opcji' } });
    key.value = k;
    val.value = v;
    const line = el('div', { class: 's-kv-row' }, key, val,
      button('', () => line.remove(), { kind: 'ghost icon-only', iconName: 'x', title: 'Usuń opcję' }));
    rows.append(line);
  };
  for (const [k, v] of Object.entries(obj || {})) add(k, typeof v === 'string' ? v : JSON.stringify(v));
  const read = () => {
    const out = {};
    for (const line of rows.children) {
      const [key, val] = line.querySelectorAll('input');
      if (!key.value.trim()) continue;
      let v = val.value.trim();
      try { v = JSON.parse(v); } catch { /* plain string */ }
      out[key.value.trim()] = v;
    }
    return out;
  };
  const node = el('div', { class: 's-kv-wrap' }, rows,
    el('div', {}, button('Dodaj opcję', () => add(), { kind: 'small ghost' })),
    el('p', { class: 'faint small', text: 'Dozwolone: ratelimit, throttledratelimit, retries, fragment_retries, extractor_retries, '
      + 'file_access_retries, sleep_interval, max_sleep_interval, sleep_interval_requests, socket_timeout, extractor_args.' }));
  return { el: node, read };
}

function editPreset(preset, draw) {
  const d = preset ? structuredClone(preset.data) : { format: 'opus', template: null, target_root: null, sponsorblock: true, replaygain: true, ydl_extra: {} };
  const name = el('input', { class: 'input', attrs: { type: 'text', maxlength: 80, 'aria-label': 'Nazwa zestawu' } });
  name.value = preset ? preset.name : '';
  const fmt = ui.buttonRow(FORMATS, d.format, (v) => { d.format = v; });
  const tpl = templatePicker(d.template || INHERIT, (v) => { d.template = v === INHERIT ? null : v; },
    { extra: [{ value: INHERIT, label: 'Z ustawień' }] });
  const all = state.status ? state.status.folders || [] : [];
  const lib = all.find((f) => f.role === 'library');
  if (lib && d.target_root === lib.path) d.target_root = null;
  const folders = all.filter((f) => f.role !== 'library');
  const target = ui.buttonRow([{ value: '', label: 'Biblioteka' }, ...folders.map((f) => ({ value: f.path, label: f.path }))],
    d.target_root || '', (v) => { d.target_root = v || null; }, { label: 'Folder docelowy' });
  const sb = ui.toggle('SponsorBlock', d.sponsorblock, (v) => { d.sponsorblock = v; });
  const rg = ui.toggle('ReplayGain', d.replaygain, (v) => { d.replaygain = v; });
  const kv = kvEditor(d.ydl_extra);
  const error = el('p', { class: 's-error', attrs: { role: 'alert' } });
  const content = el('div', { class: 's-form' },
    row('Nazwa', name), row('Format', fmt.el), row('Szablon nazwy', tpl),
    folders.length ? row('Folder docelowy', target.el) : null,
    el('div', { class: 's-toggles' }, sb.el, rg.el),
    ui.collapsible('Zaawansowane opcje yt-dlp', kv.el, { open: Object.keys(d.ydl_extra || {}).length > 0 }),
    error);
  const dlg = ui.modal({
    title: preset ? `Zestaw: ${preset.name}` : 'Nowy zestaw',
    content,
    wide: true,
    actions: [{ label: 'Anuluj', kind: 'ghost', onClick: () => {} }, {
      label: 'Zapisz', kind: 'primary', onClick: () => {
        const body = { name: name.value.trim(), data: { ...d, ydl_extra: kv.read() } };
        const req = preset ? api.put(`/presets/${encodeURIComponent(preset.id)}`, body) : api.post('/presets', body);
        error.textContent = '';
        req.then(() => { dlg.close(); return reloadPresets(draw); })
          .catch((err) => { error.textContent = api.errorMessage(err, 'Nie udało się zapisać zestawu.'); });
        return false;
      },
    }],
  });
  if (!preset) name.focus();
}

function coversCard() {
  const list = el('ol', { class: 's-order' });
  const draw = () => list.replaceChildren(...state.settings.cover_sources_order.map((src, i, arr) => el('li', {},
    el('span', { class: 'faint s-num', text: String(i + 1) }),
    el('span', { class: 's-grow', text: COVER_LABELS[src] || src }),
    button('', () => move(i, -1), { kind: 'ghost icon-only up', iconName: 'chevron-down', title: 'W górę' }),
    button('', () => move(i, 1), { kind: 'ghost icon-only', iconName: 'chevron-down', title: 'W dół' }))));
  const move = async (i, delta) => {
    const order = [...state.settings.cover_sources_order];
    const j = i + delta;
    if (j < 0 || j >= order.length) return;
    [order[i], order[j]] = [order[j], order[i]];
    await save({ cover_sources_order: order });
    draw();
  };
  draw();
  return card('Źródła okładek', el('p', { class: 'muted small', text: 'Pierwsze źródło ma pierwszeństwo przy wyborze okładki.' }), list);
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
  return card('Dźwięk',
    row('ReplayGain', savingToggle('Wyrównuj głośność (tagi ReplayGain)', s.replaygain, (on) => ({ replaygain: on })).el),
    row('SponsorBlock', el('div', { class: 's-grid' }, toggles),
      'Wycinane fragmenty filmów. Nie dotyczy oficjalnego audio z YouTube Music.'));
}

function queueCard() {
  const s = state.settings;
  const par = ui.buttonRow([{ value: 1, label: '1 album' }, { value: 2, label: '2 albumy' }], s.parallel_albums,
    async (v) => { if (!(await save({ parallel_albums: v }))) par.set(state.settings.parallel_albums); });
  const rate = el('input', { class: 'input s-num-input', attrs: { type: 'number', min: 1, step: 1, placeholder: 'bez limitu', 'aria-label': 'Limit prędkości w kB/s' } });
  rate.value = s.rate_limit_bps ? String(Math.round(s.rate_limit_bps / 1024)) : '';
  rate.addEventListener('change', async () => {
    const kb = rate.value.trim() ? Math.round(Number(rate.value)) : null;
    if (kb !== null && !(kb >= 1)) { rate.value = ''; return; }
    if (await save({ rate_limit_bps: kb === null ? null : kb * 1024 })) ui.toast('Zapisano limit prędkości.', { kind: 'ok', timeout: 2500 });
  });
  return card('Kolejka',
    row('Równolegle', par.el, 'W każdym albumie 3 utwory naraz.'),
    row('Limit prędkości', el('div', { class: 's-inline' }, rate, el('span', { class: 'muted', text: 'kB/s' })), 'Puste pole = bez limitu.'));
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
      ui.toast('Wgrano plik cookies.', { kind: 'ok', timeout: 3000 });
    } catch (err) {
      ui.toast(api.errorMessage(err, 'Nie udało się wgrać pliku cookies.'), { kind: 'error' });
    }
  });
  const setPresent = (present) => {
    if (state.status) state.status.cookies = { present };
    box.replaceChildren(
      el('div', { class: 's-inline' }, dot(present), el('span', { text: present ? 'Plik cookies jest wgrany.' : 'Brak pliku cookies.' })),
      el('div', { class: 's-inline' },
        button(present ? 'Wgraj nowy plik' : 'Wgraj cookies.txt', () => file.click(), { kind: 'small' }),
        present ? button('Usuń', async () => {
          try { await api.del('/settings/cookies'); setPresent(false); } catch (err) { ui.toast(api.errorMessage(err), { kind: 'error' }); }
        }, { kind: 'small ghost', iconName: 'x' }) : null));
  };
  setPresent(!!(state.status && state.status.cookies && state.status.cookies.present));
  return card('Cookies',
    el('p', { class: 's-warn' }, icon('alert'), el('span', {
      text: 'Plik cookies.txt (np. dla treści z ograniczeniem wiekowym) używa sesji Twojego konta YouTube. '
        + 'Przy nadużyciu blokada może dotknąć konto.',
    })), box, file);
}

function toolsCard() {
  const st = state.status || {};
  const tools = Object.entries(st.tools || {}).map(([k, t]) => el('li', {}, dot(t.ok),
    el('span', { class: 's-grow', text: TOOL_LABELS[k] || k }),
    el('span', { class: 'muted small', text: t.version ? `${t.version}${!t.ok && t.min ? ` (wymagane ${t.min})` : ''}` : 'brak' })));
  const versions = Object.entries(st.versions || {}).filter(([, v]) => typeof v === 'string').map(([k, v]) => el('li', {},
    dot(true), el('span', { class: 's-grow', text: k }), el('span', { class: 'muted small', text: v })));
  if (!st.versions) versions.push(el('li', {}, dot(false), el('span', { class: 's-grow', text: 'yt-dlp' }), el('span', { class: 'muted small', text: 'nie udało się sprawdzić' })));
  const mode = st.mode === 'container' ? 'kontenerowy' : st.mode === 'native' ? 'natywny' : (st.mode || '?');
  return card('Narzędzia',
    el('p', { class: 'muted small', text: `Tryb instalacji: ${mode}${st.app_version ? ` · dlad ${st.app_version}` : ''}` }),
    el('ul', { class: 's-list' }, tools, versions));
}

function potCard() {
  const on = !!(state.status && state.status.pot && state.status.pot.enabled);
  return card('Tokeny PO',
    el('div', { class: 's-inline' }, dot(on), el('span', { text: on ? 'Włączone' : 'Wyłączone' })),
    el('p', { class: 'muted small', text: 'Furtka na wypadek, gdy YouTube zacznie wymagać tokenów PO. Włączysz ją w terminalu.' }),
    copyCommand('dlad pot on'));
}

// ---------------------------------------------------------------- screen
async function load() {
  root.replaceChildren(el('h1', { text: 'Ustawienia' }), el('p', { class: 'muted', text: 'Wczytywanie…' }));
  try {
    const [settings, presets, status] = await Promise.all([
      api.get('/settings'), api.get('/presets'), api.get('/system/status').catch(() => null)]);
    Object.assign(state, { settings, presets, status });
  } catch (err) {
    root.replaceChildren(el('h1', { text: 'Ustawienia' }),
      el('p', { class: 's-error', text: api.errorMessage(err, 'Nie udało się wczytać ustawień.') }),
      el('div', {}, button('Spróbuj ponownie', load, { kind: 'small' })));
    return;
  }
  const slot = el('div', { class: 's-slot' });
  root.replaceChildren(el('h1', { text: 'Ustawienia' }),
    el('div', { class: 's-cols' },
      el('div', { class: 's-col' }, foldersCard(), downloadCard(), presetsCard(), processingCard()),
      el('div', { class: 's-col' }, queueCard(), coversCard(), cookiesCard(), toolsCard(), potCard(), slot)));
  ui.renderSlots('settings.sections', slot, { api, ui, settings: state.settings, status: state.status });
}

function render(container) {
  ui.loadCss('settings');
  root = container;
  load();
}

ui.registerScreen('settings', { render });

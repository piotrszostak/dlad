// Screen "Pobieranie": links, incremental previews, "Do sprawdzenia", options, start (owner: T15). The albums being
// downloaded and the history next to them come from queue.js; a started album moves there from its preview.
// Data: Preview = models.to_dict (app/preview.py), job = app/jobs.py, SSE envelope (api.js).
import * as api from './api.js';
import * as ui from './ui.js';
import * as autodownload from './autodownload.js';
import * as queue from './queue.js';
import { askFolder, onChange as onFolderChange } from './musicfolder.js';
import { openAlbumFolder, showInLibrary } from './albumlinks.js';
import { tr, counted } from './i18n.js';

const { el, icon, button } = ui;

const FORMATS = [
  { value: 'opus', label: 'opus', hint: tr('Bez ponownej konwersji: YouTube trzyma dźwięk w opusie.') },
  { value: 'm4a', label: 'm4a', hint: tr('Bez ponownej konwersji, gdy źródłem jest AAC.') },
  { value: 'mp3', label: 'mp3', hint: tr('Najbardziej zgodny ze sprzętem; jedyny format kodowany od nowa (V0).') },
];
const FORMAT_HINT = tr('YouTube trzyma dźwięk w opusie lub AAC, więc opus i m4a omijają drugą stratną konwersję, a mp3 jest najbardziej zgodny ze sprzętem.');
const SAVE_AS = [{ value: 'album', label: tr('Album') }, { value: 'single', label: tr('Singiel') }];
const SAVE_AS_HINT = tr('Singiel trafia do folderu Single wykonawcy, a odtwarzacz pokazuje go pod tytułem utworu, nie albumu.');
const SOURCE_LABELS = {
  ytmusic: 'YouTube Music', deezer: 'Deezer', musicbrainz: 'MusicBrainz', itunes: 'iTunes',
  youtube: 'YouTube', user: tr('Ręcznie'), coverartarchive: 'Cover Art Archive',
};
const SLOW_MS = 5000; // after that the preview says which source it still waits for
const COMPARE_FIELDS = [
  ['album', 'Album'], ['album_artist', tr('Wykonawca albumu')], ['release_year', tr('Rok')],
  ['total_tracks', tr('Utwory')], ['total_discs', tr('Płyty')],
];

const finePointer = matchMedia('(pointer: fine)'); // touch: focus would open the keyboard

const state = {
  entries: new Map(), // preview id -> entry
  active: null,
  settings: null,
  roots: [], // [{path, role}], only folders that can be written to now
  library: null, // the library from the config, also when its disk is not connected
  auto: false,
  folderHints: true, // false after 501 from /library/folders
  notifyAsked: false,
  editPushed: false, // "Popraw" was opened from the preview, so closing it is one step back
};
let linksInput;
let linkArea;
let helpEl; // under the link box when no preview is active
let stripEl; // thumbnails of the open previews
let stageEl; // the active preview

// ---------------------------------------------------------------- helpers
const baseName = (path) => String(path || '').split('/').pop();
const dirName = (path) => String(path || '').split('/').slice(0, -1).join('/');
const stripExt = (name) => name.replace(/\.[^./]+$/, '');

function duration(s) {
  if (s === null || s === undefined) return '';
  const t = Math.round(s);
  return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, '0')}`;
}

function trackNo(t) {
  if (!t.track_number) return '';
  const n = String(t.track_number).padStart(2, '0');
  return t.disc_number ? `${t.disc_number}-${n}` : n;
}

function coverOf(p) {
  if (!p || !p.covers || !p.covers.length) return null;
  return p.covers.find((c) => c.id === p.chosen_cover) || p.covers[0];
}

function libraryRoot() {
  const lib = state.roots.find((r) => r.role === 'library') || state.roots[0];
  return lib ? lib.path : null;
}

// Presets are not offered in the UI (docs/decyzje.md): every job uses the built-in preset
// (FALLBACK_PRESET in app/settings.py), so a hidden default_preset cannot change it; the format comes from the settings. `provisional` marks options made before settings loaded.
const BASE_PRESET = 'album-opus';

function defaultOptions() {
  return {
    format: (state.settings && state.settings.default_format) || 'opus',
    target_root: libraryRoot(),
    provisional: !state.settings,
  };
}

// The folder kept by the server for a preview opened by id; a folder that is gone gives the library.
function keptRoot(entry) {
  const user = (entry.preview && entry.preview.sources && entry.preview.sources.user) || {};
  return state.roots.some((r) => r.path === user.target_root) ? user.target_root : libraryRoot();
}

// The server checks existing files in its own folder of the preview. When that disk is gone, the screen
// shows another folder, so the server has to check that one before anything is downloaded.
function checkedRoot(entry) {
  const user = (entry.preview && entry.preview.sources && entry.preview.sources.user) || {};
  return user.target_root || state.library;
}

function rootDiffers(entry) {
  const checked = checkedRoot(entry);
  return !!(entry.preview && checked && entry.opts.target_root && entry.opts.target_root !== checked);
}

// The folder that this preview had to leave. Kept by the tab, because after syncRoot the server no longer knows it.
const goneKey = (entry) => `dlad.goneRoot.${entry.id}`;

function goneRoot(entry) {
  const path = sessionStorage.getItem(goneKey(entry));
  return path && !state.roots.some((r) => r.path === path) ? path : null;
}

function syncRoot(entry) {
  if (entry.submitting || entry.rootSyncing || !rootDiffers(entry)) return;
  // Only for a folder that is gone: two tabs with different choices would keep changing each other's.
  if (state.roots.some((r) => r.path === checkedRoot(entry))) return;
  sessionStorage.setItem(goneKey(entry), checkedRoot(entry));
  entry.rootSyncing = true;
  renderCard(entry);
  // The error is shown by patchPreview, and startJob tries again before the download.
  patchPreview(entry, { target_root: entry.opts.target_root }).catch(() => {}).finally(() => { entry.rootSyncing = false; });
}

async function patchPreview(entry, body) {
  try {
    const p = await api.patch(`/preview/${encodeURIComponent(entry.id)}`, body);
    if (p && p.id) setPreview(entry, p);
    return p;
  } catch (err) {
    ui.toast(api.errorMessage(err, tr('Nie udało się zapisać zmiany.')), { kind: 'error' });
    throw err;
  }
}

// ---------------------------------------------------------------- links
const ADDRESS = /^(https?:\/\/|[\w-]+(\.[\w-]+)+\/)/i;

// Addresses out of any pasted text, also from the middle of a sentence. A single word goes to the server as it is,
// because its answer says what is wrong with it.
function parseLinks(text) {
  const words = text.split(/\s+/).filter(Boolean);
  if (words.length === 1) return words;
  return [...new Set(words.map((w) => w.replace(/^\W+|[^\p{L}\p{N}_/=-]+$/gu, '')).filter((w) => ADDRESS.test(w)))];
}

async function submitLinks(textarea) {
  const text = textarea.value;
  const links = parseLinks(text);
  textarea.value = '';
  if (!links.length && text.trim()) {
    ui.toast(tr('To nie jest link. Wklej adres z YouTube albo YouTube Music.'), { kind: 'error' });
    return;
  }
  if (links.length && !finePointer.matches) textarea.blur(); // the keyboard would cover the preview
  let first = null; // of several links the first one opens, the rest wait in the strip
  let repeated = false;
  const errors = []; // one notice for the whole paste
  for (const url of links) {
    let entry = [...state.entries.values()].find((e) => e.url === url);
    if (entry) {
      repeated = true;
    } else {
      try {
        const res = await api.post('/preview', { url });
        entry = addEntry(res.id, url);
      } catch (err) {
        if (api.errorCode(err) === 'is_channel') {
          if (!first) setActive(null, { push: true });
          showChannel(url);
        }
        else errors.push(api.errorMessage(err, tr('Nie udało się otworzyć linku.')));
        continue;
      }
    }
    if (first) continue;
    first = entry;
    setActive(entry, { push: true });
  }
  if (repeated) ui.toast(tr('Ten link jest już na liście.'));
  if (errors.length) {
    const reasons = [...new Set(errors)].join(' ');
    ui.toast(links.length === 1 ? reasons : tr('Nie otwarto: {what}. {reasons}', { what: counted(errors.length, 'link', 'linki', 'linków'), reasons }), { kind: 'error' });
  }
}

function showChannel(url) {
  ui.clear(linkArea);
  ui.renderSlots('download.link', linkArea, { url, api, ui });
}

// ---------------------------------------------------------------- entries
// `manual`: a preview opened by id (Library "Dobierz brakujące", page reload) never starts by itself.
function addEntry(id, url, { manual = false } = {}) {
  const entry = {
    id, url, manual, preview: null, cover: createCover(), side: el('div', { class: 'dl-side' }), body: el('div', { class: 'dl-body' }),
    opts: defaultOptions(), submitting: false, lastIndex: null,
    reopened: new Set(), compareOpen: false,
    showFiles: false, rootsOpen: false, editing: false, nameOpen: null, pendingRender: false, slow: false, slowTimer: null,
  };
  entry.card = el('article', { class: 'dl-preview', attrs: { hidden: true } }, el('div', { class: 'dl-cover-col' }, entry.cover.el, entry.side), entry.body);
  entry.cover.el.addEventListener('click', () => openCover(entry));
  entry.body.addEventListener('focusout', () => afterPress(() => { if (entry.pendingRender) renderCard(entry); }));
  state.entries.set(id, entry);
  stageEl.append(entry.card);
  renderCard(entry);
  api.get(`/preview/${encodeURIComponent(id)}`).then((p) => {
    if (p && p.id && !entry.preview) setPreview(entry, p);
  }).catch((err) => {
    // A pasted link's preview data arrives via SSE; a preview opened by id may have expired.
    if (entry.manual && err.status === 404 && !entry.preview) {
      removeEntry(entry);
      ui.toast(tr('Ten podgląd już wygasł. Otwórz go jeszcze raz.'), { kind: 'error' });
    }
  });
  if (manual) findJob(entry);
  return entry;
}

// An old address of a preview that was started already: the album is in the list next to it.
async function findJob(entry) {
  try {
    const { items } = await api.get('/jobs?limit=200');
    const job = (items || []).find((j) => j.preview_id === entry.id && j.state !== 'cancelled');
    if (!job || !state.entries.has(entry.id)) return;
    removeEntry(entry);
    ui.toast(tr('Ten album już się pobiera albo jest w historii pobrań.'));
  } catch (err) {
    console.warn('jobs of the preview', err);
  }
}

// Every preview has its own address (#/download?preview=<id>), so "Pobieranie" and the browser's
// "Back" lead to the empty link box and a reload opens the same preview.
const PREVIEW_ROUTE = /^#\/?download\?(?:.*&)?preview=([^&]+)/;
const onScreen = () => /^#\/?(download|queue)(\?|$)/.test(location.hash);

function openFromHash() {
  const m = location.hash.match(PREVIEW_ROUTE);
  let id = null;
  try {
    id = m && decodeURIComponent(m[1]);
  } catch { /* malformed id in a hand-typed address: show the link box */ }
  const edit = !!id && /[?&]edit=1(&|$)/.test(location.hash);
  if (!edit) state.editPushed = false;
  setActive(id ? state.entries.get(id) || addEntry(id, '', { manual: true }) : null, { edit });
}

function removeEntry(entry) {
  const all = [...state.entries.values()];
  const at = all.indexOf(entry);
  if (at < 0) return;
  clearTimeout(entry.slowTimer);
  state.entries.delete(entry.id);
  entry.card.remove();
  if (state.active === entry) setActive(all[at + 1] || all[at - 1] || null);
  else renderStrip();
}

function setActive(entry, { push = false, edit = false } = {}) {
  const changed = state.active !== entry || (entry && entry.editing !== edit);
  state.active = entry;
  if (entry && entry.editing !== edit) {
    entry.editing = edit;
    entry.nameOpen = null;
    renderCard(entry);
  }
  for (const e of state.entries.values()) e.card.hidden = e !== entry;
  helpEl.hidden = !!entry;
  linkArea.hidden = !!entry;
  renderStrip();
  if (!onScreen()) return;
  const hash = entry ? `#/download?preview=${encodeURIComponent(entry.id)}${edit ? '&edit=1' : ''}` : '#/download';
  if (location.hash !== hash) history[push ? 'pushState' : 'replaceState'](null, '', hash);
  if (changed) window.scrollTo(0, 0);
  if (!entry && finePointer.matches) linksInput.focus({ preventScroll: true });
}

// Thumbnails of the open previews; one preview alone needs none, except to get back to it.
function renderStrip() {
  const all = [...state.entries.values()];
  stripEl.hidden = !all.length || (all.length === 1 && !!state.active);
  stripEl.replaceChildren(...all.map((entry) => {
    const p = entry.preview;
    const cover = coverOf(p);
    const name = p && !isLoading(p) && !isFailed(p) ? titleOf(p) : entry.url || tr('Wczytuję podgląd…');
    return el('button', {
      class: 'dl-thumb',
      attrs: { type: 'button', title: name, 'aria-label': name, 'aria-current': entry === state.active ? 'true' : null },
      on: { click: () => setActive(entry, { push: !state.active }) },
    }, cover ? ui.img(cover.thumb_url) : icon(!p || isLoading(p) ? 'loader' : isFailed(p) ? 'alert' : 'music', !p || isLoading(p) ? 'icon spin' : 'icon'));
  }));
}

function setPreview(entry, p) {
  entry.preview = p;
  if (!entry.url && p.url) entry.url = p.url;
  if (entry.manual && !entry.opts.touched) {
    entry.opts.target_root = keptRoot(entry);
    // Opened by id: the server keeps the chosen format only in the file names.
    const path = Object.values(p.paths || {})[0];
    const ext = path && path.rel_path.split('.').pop();
    if (FORMATS.some((f) => f.value === ext)) entry.opts.format = ext;
  }
  const waiting = pendingSource(p);
  if (!waiting) {
    clearTimeout(entry.slowTimer);
    entry.slowTimer = null;
    entry.slow = false;
  } else if (entry.slowTimer === null) {
    entry.slowTimer = setTimeout(() => { entry.slow = true; renderCard(entry); }, SLOW_MS);
  }
  renderCard(entry);
  syncRoot(entry);
  maybeAutoStart(entry);
}

function maybeAutoStart(entry) {
  const p = entry.preview;
  if (!state.auto || entry.manual || entry.folderLater || entry.submitting || !p) return;
  if (p.auto_ready && openIssues(entry).length === 0) startJob(entry);
}

function onPreviewEvent(type, data) {
  if (type !== 'preview.updated' || !data) return;
  const entry = state.entries.get(data.id);
  if (entry) setPreview(entry, data);
}

// ---------------------------------------------------------------- cover
function createCover() {
  const cover = ui.risingCover();
  const node = el('button', { class: 'dl-cover', attrs: { type: 'button' } }, cover.el);
  function show(c) {
    const label = c ? tr('Okładka {width}×{height}', { width: c.width, height: c.height }) : tr('Brak okładki');
    node.disabled = !c;
    node.title = label;
    node.setAttribute('aria-label', label);
    cover.show(c && c.thumb_url, c && c.full_url);
  }
  return { el: node, show };
}

function openCover(entry) {
  const cover = coverOf(entry.preview);
  if (!cover) return;
  const change = entry.editing || entry.preview.layout === 'playlist' ? [] : [{ label: tr('Zmień okładkę'), onClick: () => openEdit(entry) }];
  ui.modal({
    actions: change,
    title: tr('Okładka · {source} · {width}×{height}', { source: SOURCE_LABELS[cover.source] || cover.source, width: cover.width, height: cover.height }),
    content: ui.img(cover.full_url, tr('Okładka'), 'full'),
    wide: true,
  });
}

// ---------------------------------------------------------------- preview
// A redraw between press and release would replace the button under the finger and lose the click
// (leaving a changed field saves it, and the answer arrives within milliseconds).
let pressed = false;
const afterPress = (fn) => {
  if (pressed) document.addEventListener('pointerup', () => setTimeout(fn, 60), { once: true });
  else setTimeout(fn, 60);
};
document.addEventListener('pointerdown', (e) => { pressed = e.pointerType === 'mouse'; }, true);
for (const type of ['pointerup', 'pointercancel', 'dragend']) document.addEventListener(type, () => { pressed = false; }, true);

function renderCard(entry) {
  const focused = entry.body.contains(document.activeElement) ? document.activeElement : null;
  if (pressed || (focused && focused.matches('input:not([type=checkbox]), textarea'))) {
    entry.pendingRender = true;
    if (pressed) afterPress(() => { if (entry.pendingRender) renderCard(entry); });
    return;
  }
  entry.pendingRender = false;
  const focusKey = focused && focused.dataset.fk;
  const p = entry.preview;
  const loading = !p || isLoading(p);
  const failed = !loading && isFailed(p);
  entry.cover.show(loading ? null : coverOf(p));
  entry.card.classList.toggle('dl-skel', loading);
  entry.card.classList.toggle('dl-failed', failed);
  const editing = entry.editing && !loading && !failed;
  entry.card.classList.toggle('dl-editing', editing);
  entry.card.classList.toggle('dl-waiting', !editing && !loading && !failed && openIssues(entry).length > 0);
  entry.card.setAttribute('aria-busy', String(loading));
  entry.body.replaceChildren(...(loading ? renderSkeleton() : failed ? renderFailure(entry) : editing ? renderEdit(entry) : renderBody(entry)).filter(Boolean));
  entry.side.replaceChildren(...[editing ? slotBox('download.cover', entry) : null].filter(Boolean));
  if (focusKey) {
    const again = entry.body.querySelector(`[data-fk="${CSS.escape(focusKey)}"]`);
    if (again) again.focus({ preventScroll: true });
  }
  renderStrip();
}

// Keeps the keyboard focus on the same control when the preview is redrawn.
function keyed(node, key) {
  node.dataset.fk = key;
  return node;
}

// Until the first stage ends, the preview has no tracks and its main source is still pending.
function isLoading(p) {
  return p.tracks.length === 0 && (p.source_status || {})[mainSource(p)] === 'pending';
}

// The whole preview failed (missing video, extraction error): no tracks, main source "error",
// the Polish reason in match.reasons (app/preview.py docstring).
function isFailed(p) {
  return p.tracks.length === 0 && (p.source_status || {})[mainSource(p)] === 'error';
}

function mainSource(p) {
  return p.kind === 'ytm_album' ? 'ytmusic' : 'youtube';
}

function pendingSource(p) {
  if (!p.tracks.length) return null;
  return ['musicbrainz', 'deezer', 'ytmusic', 'youtube'].find((s) => (p.source_status || {})[s] === 'pending') || null;
}

const hasRelease = (p) => !!p.release && p.layout !== 'playlist';

function titleOf(p) {
  if (hasRelease(p)) return p.release.album || 'Album';
  if (p.layout === 'single' && p.tracks.length) return p.tracks[0].title;
  return p.playlist_name || tr('Playlista');
}

function renderFailure(entry) {
  const reasons = (entry.preview.match && entry.preview.match.reasons) || [];
  return [el('h2', { class: 'dl-title', text: tr('Nie udało się otworzyć linku') }),
    ...(reasons.length ? reasons : [tr('Sprawdź, czy link jest poprawny i czy film jest dostępny.')])
      .map((text) => warnLine(text)),
    el('p', { class: 'faint small dl-fail-url', text: entry.url }),
    dropButton(entry)];
}

function warnLine(text, cls = '') {
  return el('p', { class: `warn-line ${cls}`.trim() }, icon('alert'), el('span', { text }));
}

// Grey bars in the shape of the finished preview, so nothing jumps when the data arrives.
function renderSkeleton() {
  const bar = (cls) => el('div', { class: `dl-skel-bar ${cls}` });
  return [el('span', { class: 'dl-sr', text: tr('Wczytuję podgląd…') }),
    el('div', { class: 'dl-skel-body', attrs: { 'aria-hidden': 'true' } }, bar('title'), bar('artist'), bar('go'), bar(''), bar(''), bar('short'))];
}

function slotCtx(entry) {
  return { preview: entry.preview, patch: (body) => patchPreview(entry, body), api, ui };
}

function slotBox(name, entry) {
  const box = el('div', { class: 'slot' });
  ui.renderSlots(name, box, slotCtx(entry));
  return box.childElementCount ? box : null;
}

function dropButton(entry) {
  return keyed(button(tr('Odrzuć podgląd'), () => removeEntry(entry), { kind: 'link', iconName: 'x' }), 'drop');
}

function renderBody(entry) {
  const p = entry.preview;
  return [el('h2', { class: 'dl-title', text: titleOf(p) }),
    el('div', { class: 'dl-meta' }, el('div', {}, bylineOf(p) ? el('p', { text: bylineOf(p) }) : null, renderWhere(entry)),
      keyed(button(tr('Popraw'), () => openEdit(entry), { kind: 'link', iconName: 'pencil', title: tr('Popraw tytuł, okładkę, folder i nazwy plików') }), 'edit')),
    slotBox('download.preview', entry),
    renderIssues(entry),
    renderGo(entry),
    renderOptions(entry),
    renderTracks(entry),
    dropButton(entry)];
}

function bylineOf(p) {
  if (hasRelease(p)) return [p.release.album_artist, p.release.release_year].filter(Boolean).join(', ');
  return p.layout === 'single' && p.tracks.length ? p.tracks[0].artist : '';
}

// One line under the artist: what the preview still waits for, or whether the album is already there.
function renderWhere(entry) {
  const p = entry.preview;
  const source = pendingSource(p);
  const text = source
    ? (entry.slow ? tr('{source} odpowiada wolno, czekam…', { source: SOURCE_LABELS[source] })
      : tr('Sprawdzam dane w {source}…', { source: SOURCE_LABELS[source] }))
    : knownMissing(p) ? tr('Jeszcze nie w bibliotece') : countedTracks(p.tracks.length);
  return el('p', { class: 'muted', attrs: { role: 'status' }, text });
}

// The server looks for the album in the library only for whole albums, and not when the preview
// completes one (allow_duplicate); elsewhere silence does not mean "not in the library".
function knownMissing(p) {
  const user = (p.sources && p.sources.user) || {};
  return p.layout === 'album' && !!p.release && !isSingle(p) && !user.allow_duplicate && !p.issues.some((i) => i.kind === 'duplicate');
}

const countedTracks = (n) => counted(n, 'utwór', 'utwory', 'utworów');

function renderGo(entry) {
  const p = entry.preview;
  const selected = p.tracks.filter((t) => t.selected).length;
  const skipping = (p.issues || []).some((i) => i.kind === 'collision' && i.resolved === 'skip');
  const n = selected - (skipping ? clashing(p).length : 0);
  const waiting = openIssues(entry).length;
  const go = keyed(button(waiting ? tr('Pobierz czeka na {what}', { what: counted(waiting, 'odpowiedź', 'odpowiedzi', 'odpowiedzi') }) : n ? tr('Pobierz {what}', { what: countedTracks(n) }) : selected ? tr('Wszystkie pliki już masz') : tr('Zaznacz choć jeden utwór'), () => startJob(entry),
    { kind: 'primary dl-go', iconName: n ? 'download' : null }), 'go');
  go.disabled = !n || waiting > 0 || entry.submitting;
  return go;
}

// ---------------------------------------------------------------- format and target folder
function rootLabel(path) {
  const root = state.roots.find((r) => r.path === path);
  return !root || root.role === 'library' ? tr('Biblioteka') : baseName(path) || path;
}

function setOption(entry, change) {
  Object.assign(entry.opts, change, { touched: true });
  if (change.target_root) sessionStorage.removeItem(goneKey(entry));
  renderCard(entry);
  patchPreview(entry, change).catch(() => {});
}

// "Zapisz jako" is offered for one track of an album; the same rule as saves_as_single in app/preview.py.
const canBeSingle = (p) => p.layout === 'album' && !!p.release && p.tracks.filter((t) => t.selected).length === 1;
const isSingle = (p) => canBeSingle(p) && p.sources?.user?.save_as === 'single';
// Tracks that say where the music goes: next to a single, the other tracks still show the album's folder.
const placedTracks = (p) => (isSingle(p) ? p.tracks.filter((t) => t.selected) : p.tracks);

function setSaveAs(entry, value) {
  const { sources } = entry.preview;
  const before = sources.user;
  sources.user = { ...before, save_as: value };
  renderCard(entry);
  // startJob waits for it: the job saves what the server knows.
  entry.savingAs = patchPreview(entry, { save_as: value }).then(() => true, () => {
    sources.user = before;
    renderCard(entry);
    return false;
  });
}

function renderOptions(entry) {
  const p = entry.preview;
  const { opts } = entry;
  const formats = ui.buttonRow(FORMATS, opts.format, (format) => setOption(entry, { format }), { label: 'Format' }).el;
  for (const b of formats.children) keyed(b, `format:${b.dataset.value}`);
  const box = el('section', { class: 'dl-options' },
    el('div', { class: 'dl-option' },
      el('div', { class: 'dl-option-head small muted' }, el('span', { text: 'Format' }), ui.info(FORMAT_HINT, { label: tr('Jak wybrać format') }).el),
      formats));
  if (canBeSingle(p)) {
    const saveAs = ui.buttonRow(SAVE_AS, isSingle(p) ? 'single' : 'album', (value) => setSaveAs(entry, value), { label: tr('Zapisz jako') }).el;
    for (const b of saveAs.children) keyed(b, `save-as:${b.dataset.value}`);
    box.append(el('div', { class: 'dl-option' },
      el('div', { class: 'dl-option-head small muted' }, el('span', { text: tr('Zapisz jako') }), ui.info(SAVE_AS_HINT, { label: tr('Czym różni się singiel od albumu') }).el),
      saveAs));
  }
  if (state.roots.length > 1) {
    const toggle = keyed(el('button', {
      class: 'dl-root', attrs: { type: 'button', 'aria-expanded': String(entry.rootsOpen), 'aria-label': tr('Folder docelowy: {folder}. Zmień', { folder: rootLabel(opts.target_root) }) },
      on: { click: () => { entry.rootsOpen = !entry.rootsOpen; renderCard(entry); } },
    }, el('span', { text: rootLabel(opts.target_root) }), icon('chevron-down', 'icon chevron')), 'root');
    box.append(el('div', { class: 'dl-option grow' }, el('div', { class: 'dl-option-head small muted' }, el('span', { text: tr('Folder') })), toggle));
    if (entry.rootsOpen) {
      box.append(el('div', { class: 'dl-roots' }, state.roots.map((r) => keyed(el('button', {
        class: 'dl-root-pick', attrs: { type: 'button', 'aria-pressed': String(r.path === opts.target_root) },
        on: { click: () => { entry.rootsOpen = false; setOption(entry, { target_root: r.path }); } },
      }, el('strong', {}, rootLabel(r.path), r.path === opts.target_root ? icon('check') : null),
      el('span', { class: 'muted small', text: r.path })), `root:${r.path}`))));
    }
  }
  const gone = goneRoot(entry);
  if (gone && opts.target_root) {
    box.append(el('p', { class: 'warn-line small dl-root-gone', attrs: { role: 'status' } }, icon('alert'),
      el('span', { text: tr('Folder {gone} jest odłączony albo niedostępny. Muzyka trafi do: {folder}.', { gone, folder: rootLabel(opts.target_root) }) })));
  }
  return box;
}

// ---------------------------------------------------------------- issues ("sprawy do sprawdzenia")
// Every issue is a question with one button per answer. "Pobierz" waits for all of them; an answer
// folds into one line with "Zmień", which only reopens the question here (entry.reopened).
const FIELD_QUESTIONS = {
  album: [tr('Jaki tytuł albumu wpisać?'), 'Album'],
  album_artist: [tr('Którego wykonawcę wpisać?'), tr('Wykonawca albumu')],
  release_year: [tr('Który rok wydania wpisać?'), tr('Rok wydania')],
  total_tracks: [tr('Ile utworów ma album?'), tr('Liczba utworów')],
};

const openIssues = (entry) => (entry.preview.issues || []).filter((i) => !i.resolved || entry.reopened.has(i.id));

const clashing = (p) => p.tracks.filter((t) => t.selected && p.paths && p.paths[t.key] && p.paths[t.key].collision);

// {title: the question, short: its name once answered, detail, answers: [{id, title, sub}], list: full-width rows}
function describeIssue(p, issue) {
  const plain = (subs = {}) => (issue.actions || []).map((a) => ({ id: a.id, title: a.label, sub: subs[a.id] }));
  const track = p.tracks.find((t) => t.key === issue.track_key);
  if (issue.kind === 'duplicate') {
    const at = issue.message.indexOf(': '); // "Ten album jest już w bibliotece: <folder>."
    return { title: tr('Ten album już masz'), short: tr('Ten album już masz'), detail: at < 0 ? issue.message : issue.message.slice(at + 2).replace(/\.$/, ''),
      answers: plain({ download: tr('trafi do tego samego folderu'), cancel: tr('nic nie pobieram') }) };
  }
  if (issue.kind === 'collision') {
    const files = clashing(p);
    const n = files.length;
    const exist = files.every((t) => (p.paths[t.key].problems || []).includes(tr('plik już istnieje')));
    return {
      title: !n ? tr('Pliki już istnieją') : exist ? counted(n, 'plik już istnieje', 'pliki już istnieją', 'plików już istnieje')
        : counted(n, 'plik ma zajętą nazwę', 'pliki mają zajętą nazwę', 'plików ma zajętą nazwę'),
      short: tr('Zajęte nazwy plików'), detail: files.map((t) => t.title).join(', ') || issue.message,
      answers: plain({ skip: n ? tr('pobiorę {n}', { n: p.tracks.filter((t) => t.selected).length - n }) : null, overwrite: tr('stare pliki znikną'), number: tr('zapiszę obok starych') }),
    };
  }
  if (issue.kind === 'mismatch') {
    const field = issue.id.split(':')[1];
    const [title, short] = FIELD_QUESTIONS[field] || [issue.message, field];
    const byValue = new Map(); // sources that agree share one answer
    for (const a of issue.actions || []) {
      const source = a.id.split(':')[1];
      const value = ((p.sources || {})[source] || {})[field];
      if (value === null || value === undefined) byValue.set(a.label, { id: a.id, title: a.label });
      else if (byValue.has(String(value))) byValue.get(String(value)).sub += `, ${SOURCE_LABELS[source]}`;
      else byValue.set(String(value), { id: a.id, title: String(value), sub: SOURCE_LABELS[source] || source });
    }
    return { title, short, detail: tr('Źródła podają różne wartości.'), answers: [...byValue.values()] };
  }
  if (issue.kind === 'release_match') {
    const candidates = new Map(((p.match && p.match.candidates) || []).map((c) => [`use:${c.ref}`, c]));
    // "manual" would offer the same candidates once more, so it stays only when none are listed.
    const answers = plain().filter((a) => a.id !== 'manual' || !candidates.size).map((a) => {
      const c = candidates.get(a.id);
      return c ? { id: a.id, title: `${c.album_artist} – ${c.album}`, sub: [SOURCE_LABELS[c.source], c.release_year, countedTracks(c.total_tracks),
        c.total_discs > 1 ? counted(c.total_discs, 'płyta', 'płyty', 'płyt') : null, ...(c.differences || [])].filter(Boolean).join(', ') } : a;
    });
    return { title: issue.id === 'deezer_artist' ? tr('Użyć danych z Deezera?') : tr('Które to wydanie?'), short: tr('Wydanie'), detail: issue.message, answers, list: candidates.size > 0 };
  }
  if (issue.kind === 'audio_match') {
    const name = track ? track.title : '';
    return { title: (issue.actions || []).length > 1 ? tr('„{title}”: oficjalne audio czy film?', { title: name }) : tr('„{title}” to film', { title: name }),
      short: name, detail: issue.message, answers: plain() };
  }
  if (issue.kind === 'cover_low_res') {
    return { title: p.covers.length ? tr('Okładka jest mała') : tr('Nie ma okładki'), short: tr('Okładka'), detail: issue.message, answers: plain() };
  }
  return { title: issue.message, short: issue.message, answers: plain() };
}

function renderIssues(entry) {
  const p = entry.preview;
  if (!p.issues || !p.issues.length) return null;
  const open = openIssues(entry);
  const box = el('section', { class: 'dl-issues' });
  if (open.length) box.append(warnLine(counted(open.length, 'sprawa do sprawdzenia', 'sprawy do sprawdzenia', 'spraw do sprawdzenia')));
  // The album being there already decides about the rest, so it goes first.
  const first = (i) => (i.kind === 'duplicate' ? 0 : 1);
  for (const issue of [...p.issues].sort((a, b) => first(a) - first(b))) {
    const d = describeIssue(p, issue);
    if (open.includes(issue)) {
      box.append(el('div', { class: 'dl-issue' }, el('h2', { class: 'dl-question', text: d.title }),
        d.detail ? el('p', { class: 'small muted', text: d.detail }) : null,
        el('div', { class: `dl-answers${d.list ? ' list' : ''}` }, d.answers.map((a) => keyed(el('button', {
          class: 'dl-answer', attrs: { type: 'button' }, on: { click: () => answerIssue(entry, issue, a.id) },
        }, el('strong', { text: a.title }), a.sub ? el('span', { class: 'small muted', text: a.sub }) : null), `answer:${issue.id}:${a.id}`)))));
    } else {
      const chosen = d.answers.find((a) => a.id === issue.resolved) || (issue.actions || []).find((a) => a.id === issue.resolved);
      box.append(el('div', { class: 'dl-answered' }, icon('check'), el('span', {}, `${d.short}: `, el('strong', { text: chosen ? chosen.title || chosen.label : '' })),
        keyed(button(tr('Zmień'), () => { entry.reopened.add(issue.id); renderCard(entry); }, { kind: 'link', title: tr('Zmień odpowiedź: {short}', { short: d.short }) }), `reopen:${issue.id}`)));
    }
  }
  if (open.some((i) => ['mismatch', 'release_match'].includes(i.kind))) {
    const table = renderCompare(entry);
    if (table) box.append(table);
  }
  return box;
}

function answerIssue(entry, issue, action) {
  if (issue.kind === 'duplicate' && action === 'cancel') { removeEntry(entry); return; }
  const send = (value) => patchPreview(entry, { issue: { id: issue.id, action, value } })
    .then(() => { entry.reopened.delete(issue.id); renderCard(entry); maybeAutoStart(entry); }).catch(() => {});
  if (issue.kind === 'cover_low_res' && action === 'choose' && entry.preview.covers.length) pickCover(entry, send);
  else send(null);
}

function pickCover(entry, onPick) {
  const p = entry.preview;
  const grid = el('div', { class: 'tiles' });
  const m = ui.modal({ title: tr('Wybierz okładkę'), content: grid, wide: true });
  for (const c of p.covers) {
    grid.append(ui.tile({
      src: c.thumb_url,
      title: SOURCE_LABELS[c.source] || c.source,
      subtitle: `${c.width}×${c.height}`,
      selected: c.id === p.chosen_cover,
      onClick: () => { m.close(); Promise.resolve(onPick(c.id)).catch(() => {}); },
    }));
  }
}

// Problem of the folder, the same for every track (FOLDER_CHARS_PROBLEM in models.py): shown once
// at the folder field, not in the track rows.
const folderCharsProblem = () => tr('zamieniono niedozwolone znaki w nazwie folderu');

function folderCharsChanged(p) {
  return placedTracks(p).some((t) => p.paths && p.paths[t.key] && (p.paths[t.key].problems || []).includes(folderCharsProblem()));
}

// Track list with selection (all, Shift range, single). "Wersje i nazwy plików" swaps the titles
// for file names and shows which audio each track uses.
function renderTracks(entry) {
  const p = entry.preview;
  const { tracks } = p;
  const every = tracks.every((t) => t.selected);
  const all = keyed(button(every ? tr('Odznacz wszystkie') : tr('Zaznacz wszystkie'),
    () => setSelected(entry, tracks.map((t) => t.key), !every), { kind: 'link' }), 'all');
  const files = keyed(button(entry.showFiles ? tr('Ukryj wersje i nazwy plików') : tr('Wersje i nazwy plików'),
    () => { entry.showFiles = !entry.showFiles; renderCard(entry); }, { kind: 'link', iconName: 'list-ordered' }), 'files');
  files.setAttribute('aria-expanded', String(entry.showFiles));
  return el('section', { class: 'dl-tracks' },
    el('div', { class: 'dl-tracks-head' }, el('h2', { text: tr('Utwory') }), all),
    el('ol', { class: 'dl-track-list' }, tracks.map((t, index) => renderTrack(entry, t, index))),
    files);
}

function renderTrack(entry, t, index) {
  const p = entry.preview;
  const { tracks } = p;
  const box = keyed(el('input', { attrs: { type: 'checkbox', 'aria-label': tr('Pobierz: {title}', { title: t.title }) } }), `track:${t.key}`);
  box.checked = !!t.selected;
  let shift = false; // the click passed on from the label does not carry Shift in every browser
  box.addEventListener('click', (e) => {
    const range = (e.shiftKey || shift) && entry.lastIndex !== null;
    const from = range ? entry.lastIndex : index;
    entry.lastIndex = index;
    setSelected(entry, tracks.slice(Math.min(from, index), Math.max(from, index) + 1).map((x) => x.key), box.checked);
  });
  const path = p.paths && p.paths[t.key];
  // One note per problem from the server. naming.py appends the clash reason last ("plik już
  // istnieje", "ta sama nazwa co…").
  const problems = path ? [...(path.problems || [])] : [];
  const clash = path && path.collision ? (problems.pop() || tr('plik już istnieje')) : null;
  const main = el('span', { class: 'dl-track-main' });
  if (entry.showFiles && path) {
    main.append(el('span', { class: 'dl-track-title', text: baseName(path.rel_path) }));
    for (const text of problems) {
      if (text !== folderCharsProblem()) main.append(el('span', { class: 'small muted', text }));
    }
  } else {
    main.append(el('span', { class: 'dl-track-title', text: t.title }));
    const albumArtist = p.release ? p.release.album_artist : null;
    if (t.artist && t.artist !== albumArtist && p.layout !== 'single') main.append(el('span', { class: 'small muted', text: t.artist }));
  }
  if (clash) {
    const answer = ((p.issues || []).find((i) => i.kind === 'collision') || {}).resolved;
    if (t.selected && !CLASH_NOTES[answer]) main.append(el('span', { class: 'warn-line small' }, icon('alert'), el('span', { text: clash })));
    else main.append(el('span', { class: 'small muted', text: (t.selected && CLASH_NOTES[answer]) || clash }));
  }
  const no = trackNo(t);
  return el('li', { class: `dl-track${t.selected ? '' : ' off'}` },
    el('label', { class: 'dl-track-pick', on: { click: (e) => { if (e.target !== box) shift = e.shiftKey; } } }, box,
      no && !entry.showFiles ? el('span', { class: 'dl-track-no small muted', text: no }) : null, main,
      entry.showFiles ? null : el('span', { class: 'dl-track-dur small muted', text: duration(t.duration_s) })),
    entry.showFiles ? renderVersion(entry, t) : null);
}

const CLASH_NOTES = { skip: tr('plik już masz, pomijam'), overwrite: tr('stary plik zostanie nadpisany') };
const VERSIONS = { official: ['music', 'Audio'], chapter: ['film', tr('Rozdział')], video: ['film', tr('Film')] };

function renderVersion(entry, t) {
  const [iconName, label] = VERSIONS[t.origin] || VERSIONS.video;
  // The server switches versions only for the pasted video, not for album tracks with swapped audio.
  const pasted = entry.preview.sources?.youtube?.track?.key === t.key;
  const official = entry.preview.sources?.ytmusic?.track;
  const swappable = pasted && official && official.video_id !== t.key; // the key is the pasted video id
  if (!swappable) return el('span', { class: 'dl-version' }, icon(iconName), el('span', { text: label }));
  const toOriginal = t.origin === 'official';
  const node = keyed(button(label, () => patchPreview(entry, { track_version: { [t.key]: toOriginal ? 'original' : 'official' } }).catch(() => {}),
    { kind: 'dl-version', iconName }), `version:${t.key}`);
  const hint = toOriginal ? tr('Wróć do wklejonego filmu') : tr('Użyj oficjalnego audio');
  node.title = hint;
  node.setAttribute('aria-label', `${label}. ${hint}`);
  return node;
}

function setSelected(entry, keys, value) {
  const selected = {};
  for (const t of entry.preview.tracks) {
    if (keys.includes(t.key)) {
      t.selected = value;
      selected[t.key] = value;
    }
  }
  renderCard(entry);
  patchPreview(entry, { selected }).catch(() => {});
}

// ---------------------------------------------------------------- "Popraw"
// A view of the same preview with its own address (&edit=1), so "Back" returns to the preview.
// Fields save when left; "Gotowe" only closes the view.
function openEdit(entry) {
  state.editPushed = true;
  setActive(entry, { push: true, edit: true });
}

function closeEdit(entry) {
  if (state.editPushed) history.back();
  else setActive(entry);
}

function editField(label, value, onSave, { cls = '', key, inputmode = null } = {}) {
  // The title wraps like the heading it is; where the browser cannot size it to the text, it gets two rows.
  const long = cls === 'big';
  const input = keyed(el(long ? 'textarea' : 'input', { class: 'dl-input', attrs: { type: long ? null : 'text', rows: long ? (CSS.supports('field-sizing', 'content') || value.length < 24 ? 1 : 2) : null, spellcheck: 'false', autocomplete: 'off', inputmode } }), key);
  const error = el('p', { class: 'warn-line small', attrs: { id: `dl-error-${key}`, role: 'alert', hidden: true } });
  let accepted = value; // Escape brings this back
  input.value = value;
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); input.blur(); }
    if (e.key !== 'Escape') return;
    e.preventDefault();
    input.value = accepted;
    error.hidden = true;
    input.removeAttribute('aria-describedby');
    input.blur();
  });
  input.addEventListener('change', () => {
    const next = input.value.replace(/\s+/g, ' ').trim();
    const problem = onSave(next);
    if (!problem) accepted = next;
    error.hidden = !problem;
    error.replaceChildren(...(problem ? [icon('alert'), el('span', { text: problem })] : []));
    if (problem) input.setAttribute('aria-describedby', error.id);
    else input.removeAttribute('aria-describedby');
  });
  return { el: el('div', { class: `dl-field ${cls}`.trim() }, el('label', {}, el('span', { class: 'small muted', text: label }), input), error), input };
}

function renderEdit(entry) {
  const p = entry.preview;
  const done = () => keyed(button(tr('Gotowe'), () => closeEdit(entry), { kind: 'primary dl-done', iconName: 'check' }), 'done');
  return [
    el('div', { class: 'dl-edit-head' }, el('h2', { class: 'dl-title', text: tr('Popraw') }), done()),
    hasRelease(p) ? renderReleaseEdit(entry) : null,
    el('div', { class: 'dl-edit-rest' }, renderFolderEdit(entry), slotBox('download.details', entry), renderNamesEdit(entry))];
}

function renderReleaseEdit(entry) {
  const r = entry.preview.release;
  // The fields stay on screen while one of them has focus, so `r` may be older than the last save.
  const save = (change) => {
    const now = Object.assign(entry.preview.release, change);
    patchPreview(entry, { release: { album: now.album, album_artist: now.album_artist, release_year: now.release_year } }).catch(() => {});
  };
  const required = (key) => (v) => (v ? save({ [key]: v }) : tr('To pole nie może być puste.'));
  const year = (v) => {
    if (v && !/^[1-9]\d{3}$/.test(v)) return tr('Rok musi być liczbą czterocyfrową.');
    return save({ release_year: v ? Number(v) : null });
  };
  return el('section', { class: 'dl-edit-release' },
    editField(tr('Tytuł'), r.album || '', required('album'), { cls: 'big', key: 'album' }).el,
    el('div', { class: 'dl-fields' },
      editField(tr('Wykonawca'), r.album_artist || '', required('album_artist'), { key: 'artist' }).el,
      editField(tr('Rok'), r.release_year || '', year, { cls: 'year', key: 'year', inputmode: 'numeric' }).el),
    el('p', { class: 'small muted', text: sourcesSentence(entry.preview) }),
    renderCompare(entry));
}

// The state of every source in words (once a row of badges).
function sourcesSentence(p) {
  const known = Object.entries(p.sources || {}).filter(([src, v]) => src !== 'user' && v && v.album).map(([src]) => src);
  const names = known.map((src) => SOURCE_LABELS[src]);
  const out = [];
  if (names.length > 1) {
    const differing = COMPARE_FIELDS.filter(([key]) => new Set(known.map((src) => p.sources[src][key]).filter((v) => v != null).map(String)).size > 1);
    const list = tr('{first} i {last}', { first: names.slice(0, -1).join(', '), last: names.at(-1) });
    out.push(differing.length ? tr('Źródła podają co innego w polach: {fields}.', { fields: differing.map(([, label]) => label.toLowerCase()).join(', ') })
      : tr('{sources} podają to samo.', { sources: list }));
  } else if (names.length) out.push(tr('Dane z {source}.', { source: names[0] }));
  for (const [src, status] of Object.entries(p.source_status || {})) {
    if (status === 'pending') out.push(tr('Sprawdzam dane w {source}…', { source: SOURCE_LABELS[src] }));
    if (status === 'empty') out.push(tr('{source} nie ma tego albumu.', { source: SOURCE_LABELS[src] }));
    if (status === 'error') out.push(tr('{source} nie odpowiada.', { source: SOURCE_LABELS[src] }));
  }
  return out.join(' ');
}

function autoFolder(p) {
  const first = placedTracks(p).find((t) => p.paths && p.paths[t.key]);
  return first ? dirName(p.paths[first.key].rel_path) : '';
}

function renderFolderEdit(entry) {
  const p = entry.preview;
  const now = p.folder_override || autoFolder(p);
  let saved = now; // the field may outlive several saves
  const hints = el('div', { class: 'dl-hints' });
  const save = (v) => {
    hints.replaceChildren();
    if (v === saved) return;
    saved = v;
    patchPreview(entry, { folder: v || null }).catch(() => { saved = null; });
  };
  const field = editField(tr('Folder w {root}', { root: entry.opts.target_root || tr('Biblioteka') }), now, save, { key: 'folder' });
  let timer = null;
  field.input.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(() => loadHints(field.input, hints), 250);
  });
  field.input.addEventListener('keydown', (e) => { if (e.key === 'Escape') { clearTimeout(timer); hints.replaceChildren(); } });
  return el('section', { class: 'dl-section' }, el('h2', { text: tr('Folder') }), field.el,
    folderCharsChanged(p) ? el('p', { class: 'small muted', text: tr('Zamieniono znaki niedozwolone w nazwach folderów.') }) : null,
    hints,
    p.folder_override ? keyed(button(tr('Wróć do automatycznego'), () => patchPreview(entry, { folder: null }).catch(() => {}), { kind: 'link', iconName: 'rotate-ccw' }), 'folder-auto') : null);
}

async function loadHints(input, hints) {
  if (!state.folderHints) return;
  const q = input.value.trim();
  if (q.length < 2) { hints.replaceChildren(); return; }
  let data;
  try {
    data = await api.get(`/library/folders?q=${encodeURIComponent(q)}`);
  } catch (err) {
    if (err.status === 501 || err.status === 404) state.folderHints = false;
    return;
  }
  const items = (Array.isArray(data) ? data : (data && data.items) || [])
    .map((x) => (typeof x === 'string' ? x : x && (x.path || x.name))).filter(Boolean).slice(0, 8);
  hints.replaceChildren(...(items.length ? [el('span', { class: 'small muted', text: tr('Istniejące foldery') })] : []), ...items.map((h) => el('button', {
    class: 'btn dl-hint', attrs: { type: 'button' },
    on: { mousedown: (e) => e.preventDefault(), click: () => { input.value = h; input.dispatchEvent(new Event('change')); input.blur(); } },
  }, icon('folder'), el('span', { text: h }))));
}

function renderNamesEdit(entry) {
  const p = entry.preview;
  const list = el('ul', { class: 'dl-names' });
  for (const t of p.tracks) {
    const path = p.paths && p.paths[t.key];
    if (!path) continue;
    const file = baseName(path.rel_path);
    const name = t.name_override || stripExt(file);
    if (entry.nameOpen === t.key) {
      const close = () => { entry.nameOpen = null; renderCard(entry); };
      let saved = name;
      const field = editField(tr('Nazwa pliku'), name, (v) => {
        if (v === saved) return;
        saved = v;
        patchPreview(entry, { names: { [t.key]: v || null } }).catch(() => { saved = null; });
      }, { key: `name:${t.key}` });
      list.append(el('li', { class: 'dl-name open' }, field.el, el('div', { class: 'dl-name-actions' },
        keyed(button(tr('Gotowe'), close, { kind: 'link', iconName: 'check' }), 'name-done'),
        t.name_override ? keyed(button(tr('Nazwa automatyczna'), () => { patchPreview(entry, { names: { [t.key]: null } }).then(close).catch(() => {}); }, { kind: 'link', iconName: 'rotate-ccw' }), 'name-auto') : null)));
      continue;
    }
    const open = keyed(el('button', { class: 'dl-name-open', attrs: { type: 'button', 'aria-label': tr('Nazwa pliku: {title}', { title: t.title }) }, on: { click: () => {
      entry.nameOpen = t.key;
      renderCard(entry);
      entry.body.querySelector(`[data-fk="${CSS.escape(`name:${t.key}`)}"]`).focus();
    } } }, el('span', {}, stripExt(file), el('span', { class: 'muted', text: file.slice(stripExt(file).length) })), icon('pencil')), `rename:${t.key}`);
    list.append(el('li', { class: 'dl-name' }, open));
  }
  return el('section', { class: 'dl-section' }, el('h2', { text: tr('Nazwy plików') }), list);
}

// "Porównaj źródła": every value side by side, also the differences the app does not ask about.
function renderCompare(entry) {
  const sources = Object.entries(entry.preview.sources || {}).filter(([src, v]) => src !== 'user' && v && COMPARE_FIELDS.some(([key]) => v[key] != null));
  if (sources.length < 2) return null;
  const rows = COMPARE_FIELDS.map(([key, label]) => {
    const values = sources.map(([, v]) => (v[key] == null ? '' : String(v[key])));
    const differs = new Set(values.filter(Boolean)).size > 1;
    return el('tr', { class: differs ? 'differs' : '' }, el('th', { attrs: { scope: 'row' }, text: label }), values.map((v) => el('td', { text: v || '—' })));
  });
  const table = el('div', { class: 'table-wrap', attrs: { tabindex: '0', role: 'group', 'aria-label': tr('Porównaj źródła') } }, el('table', { class: 'compare' },
    el('thead', {}, el('tr', {}, el('td'), sources.map(([src]) => el('th', { attrs: { scope: 'col' }, text: SOURCE_LABELS[src] || src })))), el('tbody', {}, rows)));
  return ui.collapsible(tr('Porównaj źródła'), table, { open: entry.compareOpen, onToggle: (open) => { entry.compareOpen = open; } });
}

// ---------------------------------------------------------------- job
// The album leaves its preview and goes on in the list of downloads.
async function startJob(entry) {
  if (entry.submitting) return;
  entry.submitting = true;
  askNotifications();
  renderCard(entry);
  try {
    const res = await sendJob(entry);
    if (!res) return;
    watchJob(res.id);
    await queue.refresh();
    removeEntry(entry);
  } catch (err) {
    ui.toast(api.errorMessage(err, tr('Nie udało się dodać do kolejki.')), { kind: 'error' });
  } finally {
    entry.submitting = false;
    if (state.entries.has(entry.id)) renderCard(entry);
  }
}

// The disk may have been disconnected since the page was opened. Then the card says where the music would go
// instead, and the download waits for another click.
async function folderGone(entry) {
  const wanted = entry.opts.target_root;
  takeFolders(await api.get('/system/status'));
  if (!wanted || !state.roots.length || state.roots.some((r) => r.path === wanted)) return false;
  sessionStorage.setItem(goneKey(entry), wanted);
  entry.opts.target_root = libraryRoot();
  setPreview(entry, await api.patch(`/preview/${encodeURIComponent(entry.id)}`, { target_root: entry.opts.target_root }));
  return true;
}

// Without a music folder the server refuses, so its window opens and the download goes on by itself.
// null: "Później", or the new folder brought a question (e.g. the album is already there).
async function sendJob(entry) {
  const send = () => {
    const { format, target_root } = entry.opts;
    return api.post('/jobs', { preview_id: entry.id, preset_id: BASE_PRESET, format, target_root, overrides: {} });
  };
  if (entry.savingAs) {
    const saved = await entry.savingAs;
    entry.savingAs = null;
    if (!saved || openIssues(entry).length) return null;
  }
  if (await folderGone(entry)) return null;
  if (rootDiffers(entry)) {
    setPreview(entry, await api.patch(`/preview/${encodeURIComponent(entry.id)}`, { target_root: entry.opts.target_root }));
    if (openIssues(entry).length) return null;
  }
  try {
    return await send();
  } catch (err) {
    if (api.errorCode(err) !== 'no_music_folder') throw err;
  }
  const folder = await askFolder();
  if (!folder) {
    entry.folderLater = true; // "Pobieraj bez klikania" asks once for each album
    return null;
  }
  entry.opts.target_root ||= folder;
  setPreview(entry, await api.patch(`/preview/${encodeURIComponent(entry.id)}`, { target_root: entry.opts.target_root }));
  return openIssues(entry).length ? null : send();
}

// The library moved: previews aimed at it follow. The server checks their files again (preview.library_changed).
onFolderChange((path) => {
  const old = libraryRoot();
  for (const entry of state.entries.values()) {
    if (sessionStorage.getItem(goneKey(entry)) === state.library) sessionStorage.removeItem(goneKey(entry));
  }
  state.library = path;
  state.roots = [{ path, role: 'library' }, ...state.roots.filter((r) => r.role !== 'library' && r.path !== path)];
  for (const entry of state.entries.values()) {
    if (entry.opts.target_root === old) entry.opts.target_root = path;
    renderCard(entry);
  }
});

const FINAL = ['done', 'error', 'cancelled'];

// Says when a job started here ends, whatever screen is open.
function watchJob(id) {
  let ended = false;
  const onJob = (job) => {
    if (ended || !FINAL.includes(job.state)) return;
    ended = true;
    stop();
    const title = [job.artist, job.title].filter(Boolean).join(' — ') || 'Album';
    if (job.state === 'done') {
      const count = job.progress ? job.progress.total : (job.tracks || []).length;
      notify(count === 1 ? tr('Pobrano utwór') : tr('Pobrano album'), title, job);
    } else if (job.state === 'error') {
      ui.toast(tr('Błąd pobierania: {title}. {reason}', { title, reason: (job.error && job.error.message_pl) || '' }).trim(), { kind: 'error', timeout: 0 });
    }
  };
  const stop = api.subscribe(`job:${id}`, (type, job) => { if (type === 'job.state' && job) onJob(job); });
  // The job may have ended before the subscription was open.
  api.get(`/jobs/${encodeURIComponent(id)}`).then(onJob, (err) => console.warn('job', err));
}

// ---------------------------------------------------------------- notifications
function askNotifications() {
  // Mobile browsers have no `new Notification()` (MDN), so asking there leads nowhere; the toast stays.
  if (/Android/i.test(navigator.userAgent)) return;
  if (state.notifyAsked || !('Notification' in window)) return;
  state.notifyAsked = true;
  if (Notification.permission === 'default') Notification.requestPermission().catch(() => {});
}

function notify(title, body, job) {
  const albumId = job.album_id;
  const cover = job.cover_thumb;
  if ('Notification' in window && Notification.permission === 'granted' && document.hidden) {
    try { new Notification(title, { body, icon: '/static/icons.svg' }); return; } catch { /* fall back to toast */ }
  }
  if (albumId == null) {
    ui.toast(body, { kind: 'ok', title, cover });
    return;
  }
  const actions = [
    { label: tr('W bibliotece'), onClick: () => showInLibrary(albumId) },
    { label: tr('Otwórz folder'), onClick: () => openAlbumFolder(albumId) },
  ];
  ui.toast(body, { kind: 'ok', timeout: 10000, title, cover, actions });
}

// ---------------------------------------------------------------- screen
function takeFolders(status) {
  if (!status || !Array.isArray(status.folders)) return;
  const library = status.folders.find((f) => f && f.role === 'library');
  state.library = library ? library.path : null;
  state.roots = status.folders.filter((f) => f && f.path && f.exists !== false && f.writable !== false);
}

async function loadOptions() {
  const [settings, status] = await Promise.allSettled([api.get('/settings'), api.get('/system/status')]);
  if (settings.status === 'fulfilled' && settings.value) state.settings = settings.value;
  if (status.status === 'fulfilled') takeFolders(status.value);
  state.auto = autodownload.get(state.settings);
  for (const entry of state.entries.values()) {
    if (entry.opts.provisional) {
      entry.opts = { ...defaultOptions(), ...(entry.opts.touched || entry.manual ? { format: entry.opts.format, touched: entry.opts.touched } : {}) };
      if (entry.manual) entry.opts.target_root = keptRoot(entry);
    } else if (!state.roots.some((r) => r.path === entry.opts.target_root)) {
      entry.opts.target_root = libraryRoot(); // its disk was disconnected while another screen was open
    }
    renderCard(entry);
    syncRoot(entry);
  }
}

function render(container) {
  ui.loadCss('download');
  state.auto = autodownload.get();
  linksInput = el('textarea', {
    class: 'input links',
    attrs: { rows: 2, placeholder: tr('Wklej link z YouTube albo YouTube Music'), 'aria-label': tr('Linki'), spellcheck: 'false' },
  });
  linksInput.addEventListener('paste', () => setTimeout(() => submitLinks(linksInput), 0));
  linksInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); submitLinks(linksInput); }
  });
  const autoToggle = ui.toggle(tr('Pobieraj bez klikania'), state.auto, autodownload.set);
  autodownload.onChange((v) => {
    state.auto = v;
    autoToggle.set(v);
    if (v) for (const entry of state.entries.values()) maybeAutoStart(entry);
  });
  linkArea = el('div', { class: 'link-slot' });
  helpEl = el('div', { class: 'dl-help' },
      el('div', { class: 'auto-box' }, autoToggle.el,
        ui.info(tr('Pyta tylko wtedy, gdy trzeba coś wybrać.'),
          { label: tr('Co robi „Pobieraj bez klikania”') }).el));
  stripEl = el('nav', { class: 'dl-strip', attrs: { 'aria-label': tr('Otwarte podglądy'), hidden: true } });
  stageEl = el('div', { class: 'dl-stage' });
  const downloads = el('div', { class: 'dl-queue' });
  container.append(el('h1', { class: 'dl-screen-title', text: tr('Pobieranie') }),
    el('div', { class: 'dl-main' }, el('div', { class: 'dl-ask' }, el('div', { class: 'link-bar' }, linksInput), helpEl), linkArea, stripEl, stageEl),
    downloads);
  queue.render(downloads);
  api.subscribe('preview:*', onPreviewEvent);
  loadOptions().then(() => autoToggle.set(state.auto));
}

// The screen is drawn once, so choices made in Ustawienia (default format) are read again on every return.
function onShow() {
  const toHistory = /\?history$/.test(location.hash);
  openFromHash();
  if (toHistory) queue.openHistory();
  else queue.refresh();
  api.get('/settings').then((settings) => { state.settings = settings; }, () => {}); // offline: the last known ones stay
}

ui.registerScreen('download', { render, onShow });

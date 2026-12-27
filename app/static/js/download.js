// Screen "Pobierz": links, incremental previews, "Do sprawdzenia", options, start (owner: T15).
// Data: Preview = models.to_dict (app/preview.py), job = app/jobs.py, SSE envelope (api.js).
import * as api from './api.js';
import * as ui from './ui.js';
import { openAlbumFolder, showInLibrary } from './albumlinks.js';
import { tr, counted } from './i18n.js';

const { el, icon, button } = ui;

const AUTO_KEY = 'dlad.downloadImmediately';
const FORMATS = [
  { value: 'opus', label: 'opus', hint: tr('Bez ponownej konwersji: YouTube trzyma dźwięk w opusie.') },
  { value: 'm4a', label: 'm4a', hint: tr('Bez ponownej konwersji, gdy źródłem jest AAC.') },
  { value: 'mp3', label: 'mp3', hint: tr('Najbardziej zgodny ze sprzętem; jedyny format kodowany od nowa (V0).') },
];
const FORMAT_HINT = tr('YouTube trzyma dźwięk w opusie lub AAC, więc opus i m4a omijają drugą stratną konwersję, a mp3 jest najbardziej zgodny ze sprzętem.');
const SOURCE_LABELS = {
  ytmusic: 'YouTube Music', deezer: 'Deezer', musicbrainz: 'MusicBrainz', itunes: 'iTunes',
  youtube: 'YouTube', user: tr('Ręcznie'), coverartarchive: 'Cover Art Archive',
};
const SLOW_MS = 5000; // after that the preview says which source it still waits for
const COMPARE_FIELDS = [
  ['album', 'Album'], ['album_artist', tr('Wykonawca albumu')], ['release_year', tr('Rok')],
  ['total_tracks', tr('Utwory')], ['total_discs', tr('Płyty')],
];

const state = {
  entries: new Map(), // preview id -> entry
  active: null,
  settings: null,
  roots: [], // [{path, role}]
  auto: false,
  folderHints: true, // false after 501 from /library/folders
  notifyAsked: false,
};
let linksInput;
let linkArea;
let pasteEl; // link box, shown when no preview is active
let stripEl; // thumbnails of the open previews
let stageEl; // the active preview

// ---------------------------------------------------------------- helpers
const unresolved = (p) => (p && p.issues ? p.issues.filter((i) => !i.resolved) : []);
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
function parseLinks(text) {
  return [...new Set(text.split(/\s+/).map((s) => s.trim()).filter(Boolean))];
}

async function submitLinks(textarea) {
  const links = parseLinks(textarea.value);
  textarea.value = '';
  let first = null; // of several links the first one opens, the rest wait in the strip
  for (const url of links) {
    let entry = [...state.entries.values()].find((e) => e.url === url);
    if (entry) {
      ui.toast(tr('Ten link jest już na liście.'));
    } else {
      try {
        const res = await api.post('/preview', { url });
        entry = addEntry(res.id, url);
      } catch (err) {
        if (api.errorCode(err) === 'is_channel') showChannel(url);
        else ui.toast(api.errorMessage(err, tr('Nie udało się otworzyć linku.')), { kind: 'error' });
        continue;
      }
    }
    if (first) continue;
    first = entry;
    setActive(entry, { push: true });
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
    id, url, manual, preview: null, cover: createCover(), body: el('div', { class: 'dl-body' }),
    opts: defaultOptions(), job: null, stopJob: null, submitting: false, lastIndex: null,
    showFiles: false, rootsOpen: false, detailsOpen: false, pendingRender: false, slow: false, slowTimer: null,
  };
  entry.card = el('article', { class: 'dl-preview', attrs: { hidden: true } }, el('div', { class: 'dl-cover-col' }, entry.cover.el), entry.body);
  entry.cover.el.addEventListener('click', () => openCover(entry));
  entry.body.addEventListener('focusout', () => setTimeout(() => {
    if (entry.pendingRender && !entry.body.contains(document.activeElement)) renderCard(entry);
  }, 0));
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

// After a reload the preview comes back by its address; without its job it would offer "Pobierz" again.
async function findJob(entry) {
  try {
    const { items } = await api.get('/jobs?limit=200');
    const job = (items || []).find((j) => j.preview_id === entry.id && j.state !== 'cancelled');
    if (job && !entry.job) watchJob(entry, job);
  } catch (err) {
    console.warn('jobs of the preview', err);
  }
}

// Every preview has its own address (#/download?preview=<id>), so "Wklej link" and the browser's
// "Back" lead to the link box and a reload opens the same preview.
const PREVIEW_ROUTE = /^#\/?download\?(?:.*&)?preview=([^&]+)/;
const onScreen = () => /^#\/?download(\?|$)/.test(location.hash);

function openFromHash() {
  const m = location.hash.match(PREVIEW_ROUTE);
  let id = null;
  try {
    id = m && decodeURIComponent(m[1]);
  } catch { /* malformed id in a hand-typed address: show the link box */ }
  setActive(id ? state.entries.get(id) || addEntry(id, '', { manual: true }) : null);
}

function removeEntry(entry) {
  const all = [...state.entries.values()];
  const at = all.indexOf(entry);
  if (at < 0) return;
  if (entry.stopJob) entry.stopJob();
  clearTimeout(entry.slowTimer);
  state.entries.delete(entry.id);
  entry.card.remove();
  if (state.active === entry) setActive(all[at + 1] || all[at - 1] || null);
  else renderStrip();
}

function setActive(entry, { push = false } = {}) {
  const changed = state.active !== entry;
  state.active = entry;
  for (const e of state.entries.values()) e.card.hidden = e !== entry;
  pasteEl.hidden = !!entry;
  renderStrip();
  if (!onScreen()) return;
  const hash = entry ? `#/download?preview=${encodeURIComponent(entry.id)}` : '#/download';
  if (location.hash !== hash) history[push ? 'pushState' : 'replaceState'](null, '', hash);
  if (changed) window.scrollTo(0, 0);
  if (!entry) linksInput.focus();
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
  maybeAutoStart(entry);
}

function maybeAutoStart(entry) {
  const p = entry.preview;
  if (!state.auto || entry.manual || entry.job || entry.submitting || !p) return;
  if (p.auto_ready && unresolved(p).length === 0) startJob(entry);
}

function onPreviewEvent(type, data) {
  if (type !== 'preview.updated' || !data) return;
  const entry = state.entries.get(data.id);
  if (entry) setPreview(entry, data);
}

// ---------------------------------------------------------------- cover
// The same element for the whole life of the preview: once queued, the grey print regains its
// colour from the bottom with the progress, which a redrawn element would not animate.
function createCover() {
  const layers = ['dl-cover-img', 'dl-cover-img dl-cover-color'].map((cls) => el('img', { class: cls, attrs: { alt: '' } }));
  const empty = icon('music', 'icon big');
  const node = el('button', { class: 'dl-cover', attrs: { type: 'button' } }, empty, ...layers);
  let shown;
  function show(cover) {
    const label = cover ? tr('Okładka {width}×{height}', { width: cover.width, height: cover.height }) : tr('Brak okładki');
    node.disabled = !cover;
    node.title = label;
    node.setAttribute('aria-label', label);
    const id = cover ? cover.id : null;
    if (id === shown) return;
    shown = id;
    const use = (url) => { for (const img of layers) { img.hidden = !url; if (url) img.src = url; } };
    use(cover && ui.safeUrl(cover.thumb_url));
    empty.classList.toggle('hidden', !!cover);
    const full = cover && ui.safeUrl(cover.full_url);
    if (!full) return;
    const loader = new Image();
    loader.onload = () => { if (shown === id) use(full); };
    loader.src = full;
  }
  function progress(job) {
    node.classList.toggle('on', !!job);
    const percent = !job ? 0 : job.state === 'done' ? 100 : (job.progress && job.progress.percent) || 0;
    layers[1].style.clipPath = `inset(${100 - percent}% 0 0 0)`;
  }
  progress(null);
  return { el: node, show, progress };
}

function openCover(entry) {
  const cover = coverOf(entry.preview);
  if (!cover) return;
  ui.modal({
    title: tr('Okładka · {source} · {width}×{height}', { source: SOURCE_LABELS[cover.source] || cover.source, width: cover.width, height: cover.height }),
    content: ui.img(cover.full_url, tr('Okładka'), 'full'),
    wide: true,
  });
}

// ---------------------------------------------------------------- preview
function renderCard(entry) {
  const focused = entry.body.contains(document.activeElement) ? document.activeElement : null;
  if (focused && focused.matches('input:not([type=checkbox]), textarea')) {
    entry.pendingRender = true;
    return;
  }
  entry.pendingRender = false;
  const focusKey = focused && focused.dataset.fk;
  const p = entry.preview;
  const loading = !p || isLoading(p);
  const failed = !loading && isFailed(p);
  entry.cover.show(loading ? null : coverOf(p));
  entry.cover.progress(entry.job);
  entry.card.classList.toggle('dl-skel', loading);
  entry.card.classList.toggle('dl-failed', failed);
  entry.card.setAttribute('aria-busy', String(loading));
  entry.body.replaceChildren(...(loading ? renderSkeleton() : failed ? renderFailure(entry) : renderBody(entry)).filter(Boolean));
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
  return [el('h1', { class: 'dl-title', text: tr('Nie udało się otworzyć linku') }),
    ...(reasons.length ? reasons : [tr('Sprawdź, czy link jest poprawny i czy film jest dostępny.')])
      .map((text) => warnLine(text)),
    el('p', { class: 'faint small dl-fail-url', text: entry.url }),
    dropButton(entry)];
}

function warnLine(text, cls = '') {
  return el('p', { class: `dl-warn ${cls}`.trim() }, icon('alert'), el('span', { text }));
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
  return keyed(button(entry.job ? tr('Zamknij podgląd') : tr('Odrzuć podgląd'), () => removeEntry(entry), { kind: 'link', iconName: 'x' }), 'drop');
}

function renderBody(entry) {
  const p = entry.preview;
  const head = [el('h1', { class: 'dl-title', text: titleOf(p) }),
    el('div', { class: 'dl-meta' }, el('div', {}, bylineOf(p) ? el('p', { text: bylineOf(p) }) : null, renderWhere(entry))),
    slotBox('download.preview', entry)];
  if (entry.job) return [...head, ...renderJob(entry), dropButton(entry)];
  const issues = unresolved(p);
  return [...head,
    issues.length ? renderIssues(entry, issues) : null,
    renderGo(entry),
    renderOptions(entry),
    renderTracks(entry),
    ui.collapsible(tr('Szczegóły'), () => renderDetails(entry), {
      open: entry.detailsOpen,
      onToggle: (open) => { entry.detailsOpen = open; },
    }),
    dropButton(entry)];
}

function bylineOf(p) {
  if (hasRelease(p)) return [p.release.album_artist, p.release.release_year].filter(Boolean).join(', ');
  return p.layout === 'single' && p.tracks.length ? p.tracks[0].artist : '';
}

// One line under the artist: what the preview still waits for, or whether the album is already there.
function renderWhere(entry) {
  const p = entry.preview;
  const { job } = entry;
  if (job) {
    if (FINAL.includes(job.state)) return null;
    const { done = 0, total = 0 } = job.progress || {};
    return el('p', { class: 'muted', text: job.state === 'queued' ? tr('W drodze do biblioteki')
      : tr('W drodze do biblioteki, {done} z {total}', { done, total }) });
  }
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
  return p.layout === 'album' && !!p.release && !user.allow_duplicate && !p.issues.some((i) => i.kind === 'duplicate');
}

const countedTracks = (n) => counted(n, 'utwór', 'utwory', 'utworów');

function renderGo(entry) {
  const n = entry.preview.tracks.filter((t) => t.selected).length;
  const go = keyed(button(n ? tr('Pobierz {what}', { what: countedTracks(n) }) : tr('Zaznacz choć jeden utwór'), () => startJob(entry),
    { kind: 'primary dl-go', iconName: n ? 'download' : null }), 'go');
  go.disabled = !n || entry.submitting;
  return go;
}

function renderJob(entry) {
  const { job } = entry;
  const running = !['done', 'error'].includes(job.state);
  const undo = running ? keyed(button(tr('Cofnij'), () => cancelJob(entry), { kind: 'link' }), 'undo') : null;
  const label = job.state === 'done' ? tr('W bibliotece') : job.state === 'error' ? tr('Nie udało się pobrać')
    : job.state === 'queued' ? tr('W kolejce') : tr('Pobieram');
  const inLibrary = job.state === 'done' && job.album_id != null;
  const parts = [
    el('div', { class: `dl-state${job.state === 'error' ? ' error' : ''}`, attrs: { role: 'status' } },
      icon(job.state === 'error' ? 'alert' : 'check'), el('span', { text: label }), undo),
    keyed(button(inLibrary ? tr('Zobacz w bibliotece') : tr('Zobacz kolejkę'),
      () => { if (inLibrary) showInLibrary(job.album_id); else location.hash = '#/queue'; }, { kind: 'primary dl-go' }), 'see')];
  if (job.state === 'error') parts.push(el('p', { text: (job.error && job.error.message_pl) || tr('Powód znajdziesz w Kolejce.') }));
  else {
    parts.push(el('p', {}, tr('{tracks}, {format}, folder {folder}.', {
      tracks: countedTracks((job.progress && job.progress.total) || 0), format: job.format, folder: rootLabel(job.target_root) }),
    el('span', { class: 'muted dl-line', text: running ? tr('Okładka nabiera koloru razem z pobieraniem. Możesz wkleić następny link.') : tr('Możesz wkleić następny link.') })));
  }
  return parts;
}

// ---------------------------------------------------------------- format and target folder
function rootLabel(path) {
  const root = state.roots.find((r) => r.path === path);
  return !root || root.role === 'library' ? tr('Biblioteka') : baseName(path) || path;
}

function setOption(entry, change) {
  Object.assign(entry.opts, change, { touched: true });
  renderCard(entry);
  patchPreview(entry, change).catch(() => {});
}

function renderOptions(entry) {
  const { opts } = entry;
  const formats = ui.buttonRow(FORMATS, opts.format, (format) => setOption(entry, { format }), { label: 'Format' }).el;
  for (const b of formats.children) keyed(b, `format:${b.dataset.value}`);
  const box = el('section', { class: 'dl-options' },
    el('div', { class: 'dl-option' },
      el('div', { class: 'dl-option-head small muted' }, el('span', { text: 'Format' }), ui.info(FORMAT_HINT, { label: tr('Jak wybrać format') }).el),
      formats));
  if (state.roots.length > 1) {
    const toggle = keyed(el('button', {
      class: 'dl-root', attrs: { type: 'button', 'aria-expanded': String(entry.rootsOpen), 'aria-label': tr('Folder docelowy: {folder}. Zmień', { folder: rootLabel(opts.target_root) }) },
      on: { click: () => { entry.rootsOpen = !entry.rootsOpen; renderCard(entry); } },
    }, el('span', { text: rootLabel(opts.target_root) }), icon('chevron-down', 'icon chevron')), 'root');
    box.append(el('div', { class: 'dl-option grow' }, el('div', { class: 'dl-option-head small muted', text: tr('Folder') }), toggle));
    if (entry.rootsOpen) {
      box.append(el('div', { class: 'dl-roots' }, state.roots.map((r) => keyed(el('button', {
        class: 'dl-root-pick', attrs: { type: 'button', 'aria-pressed': String(r.path === opts.target_root) },
        on: { click: () => { entry.rootsOpen = false; setOption(entry, { target_root: r.path }); } },
      }, el('strong', {}, rootLabel(r.path), r.path === opts.target_root ? icon('check') : null),
      el('span', { class: 'muted small', text: r.path })), `root:${r.path}`))));
    }
  }
  return box;
}

// "Do sprawdzenia"
function renderIssues(entry, issues) {
  const p = entry.preview;
  const box = el('section', { class: 'issues' },
    el('h3', {}, icon('alert'), el('span', { text: tr('Do sprawdzenia ({n})', { n: issues.length }) })));
  for (const issue of issues) {
    const track = issue.track_key ? p.tracks.find((t) => t.key === issue.track_key) : null;
    const actions = el('div', { class: 'issue-actions' });
    for (const action of issue.actions || []) {
      actions.append(button(action.label, () => resolveIssue(entry, issue, action), { kind: 'small' }));
    }
    box.append(el('div', { class: 'issue' },
      el('div', {}, track ? el('span', { class: 'issue-track', text: `${trackNo(track)} ${track.title}` }) : null,
        el('p', { text: issue.message })),
      actions));
  }
  return box;
}

const MANUAL_ACTION = /manual|choose|pick|select/i;

function resolveIssue(entry, issue, action) {
  const p = entry.preview;
  const send = (value) => patchPreview(entry, { issue: { id: issue.id, action: action.id, value } });
  if (MANUAL_ACTION.test(action.id)) {
    if (issue.kind === 'cover_low_res' && p.covers.length) return pickCover(entry, (id) => send(id));
    const candidates = (p.match && p.match.candidates) || [];
    if (candidates.length) return pickCandidate(candidates, (ref) => send(ref));
  }
  return send(null).catch(() => {});
}

function pickCandidate(candidates, onPick) {
  const list = el('div', { class: 'cand-list' });
  const m = ui.modal({ title: tr('Wybierz wydanie'), content: list });
  for (const c of candidates) {
    list.append(el('button', {
      class: 'cand',
      attrs: { type: 'button' },
      on: { click: () => { m.close(); onPick(c.ref).catch(() => {}); } },
    }, el('strong', { text: `${c.album_artist} — ${c.album}` }),
    el('span', { class: 'muted small', text: [SOURCE_LABELS[c.source] || c.source, c.release_year,
      counted(c.total_tracks, 'utwór', 'utwory', 'utworów'), c.total_discs > 1 ? counted(c.total_discs, 'płyta', 'płyty', 'płyt') : null].filter(Boolean).join(' · ') }),
    c.differences && c.differences.length ? el('span', { class: 'faint small', text: c.differences.join(', ') }) : null));
  }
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
  return p.tracks.some((t) => p.paths && p.paths[t.key] && (p.paths[t.key].problems || []).includes(folderCharsProblem()));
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
  if (clash) main.append(el('span', { class: 'dl-warn small' }, icon('alert'), el('span', { text: clash })));
  const no = trackNo(t);
  return el('li', { class: `dl-track${t.selected ? '' : ' off'}` },
    el('label', { class: 'dl-track-pick', on: { click: (e) => { if (e.target !== box) shift = e.shiftKey; } } }, box,
      no && !entry.showFiles ? el('span', { class: 'dl-track-no small muted', text: no }) : null, main,
      entry.showFiles ? null : el('span', { class: 'dl-track-dur small muted', text: duration(t.duration_s) })),
    entry.showFiles ? renderVersion(entry, t) : null);
}

const VERSIONS = { official: ['music', 'Audio'], chapter: ['film', tr('Rozdział')], video: ['film', tr('Film')] };

function renderVersion(entry, t) {
  const [iconName, label] = VERSIONS[t.origin] || VERSIONS.video;
  if (!t.original_video_id) return el('span', { class: 'dl-version' }, icon(iconName), el('span', { text: label }));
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

// "Szczegóły": paths and names, source comparison, slots for covers and SponsorBlock.
function renderDetails(entry) {
  const p = entry.preview;
  const root = el('div', { class: 'details' });
  root.append(renderFolderEdit(entry), renderNamesEdit(entry));
  const sources = renderSources(p);
  if (sources) root.append(sources);
  const slot = el('div', { class: 'slot' });
  ui.renderSlots('download.details', slot, slotCtx(entry));
  if (slot.childElementCount) root.append(slot);
  return root;
}

function autoFolder(p) {
  const first = p.tracks.find((t) => p.paths && p.paths[t.key]);
  return first ? dirName(p.paths[first.key].rel_path) : '';
}

function renderFolderEdit(entry) {
  const p = entry.preview;
  const input = el('input', { class: 'input', attrs: { type: 'text', 'aria-label': tr('Folder albumu'), spellcheck: 'false' } });
  input.value = p.folder_override || autoFolder(p);
  const hints = el('div', { class: 'hints' });
  const save = () => {
    hints.replaceChildren();
    const v = input.value.trim();
    if (v === (p.folder_override || autoFolder(p))) return;
    patchPreview(entry, { folder: v || null }).catch(() => {});
  };
  let timer = null;
  input.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(() => loadHints(input, hints), 250);
  });
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); input.blur(); } });
  input.addEventListener('change', save);
  const restore = button('', () => patchPreview(entry, { folder: null }).catch(() => {}),
    { kind: 'ghost icon-only', iconName: 'rotate-ccw', title: tr('Przywróć automatyczny folder') });
  restore.disabled = !p.folder_override;
  return el('div', { class: 'field' },
    el('div', { class: 'field-head' }, el('h3', {}, icon('folder'), el('span', { text: tr('Folder albumu') })), restore),
    input,
    folderCharsChanged(p) ? el('div', { class: 'folder-note faint small', text: tr('Zamieniono znaki niedozwolone w nazwach folderów.') }) : null,
    hints);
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
  hints.replaceChildren(...items.map((h) => el('button', {
    class: 'hint', text: h, attrs: { type: 'button' },
    on: { mousedown: (e) => e.preventDefault(), click: () => { input.value = h; input.dispatchEvent(new Event('change')); } },
  })));
}

function renderNamesEdit(entry) {
  const p = entry.preview;
  const list = el('div', { class: 'names' });
  for (const t of p.tracks) {
    const path = p.paths && p.paths[t.key];
    const auto = path ? stripExt(baseName(path.rel_path)) : '';
    const input = el('input', { class: 'input', attrs: { type: 'text', 'aria-label': tr('Nazwa pliku: {title}', { title: t.title }), spellcheck: 'false' } });
    input.value = t.name_override || auto;
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); input.blur(); } });
    input.addEventListener('change', () => {
      const v = input.value.trim();
      if (v === (t.name_override || auto)) return;
      patchPreview(entry, { names: { [t.key]: v || null } }).catch(() => {});
    });
    const restore = button('', () => patchPreview(entry, { names: { [t.key]: null } }).catch(() => {}),
      { kind: 'ghost icon-only', iconName: 'rotate-ccw', title: tr('Przywróć automatyczną') });
    restore.disabled = !t.name_override;
    list.append(el('div', { class: 'name-row' }, el('span', { class: 'track-no faint', text: trackNo(t) }), input, restore));
  }
  return el('div', { class: 'field' }, el('h3', {}, icon('file-text'), el('span', { text: tr('Nazwy plików') })), list);
}

function renderSources(p) {
  const sources = Object.entries(p.sources || {}).filter(([, v]) => v && typeof v === 'object');
  if (!sources.length) return null;
  const head = el('tr', {}, el('th', {}), sources.map(([src]) => el('th', { text: SOURCE_LABELS[src] || src })));
  const rows = COMPARE_FIELDS.map(([key, label]) => {
    const values = sources.map(([, v]) => (v[key] === undefined || v[key] === null ? '' : String(v[key])));
    const differs = new Set(values.filter(Boolean)).size > 1;
    return el('tr', { class: differs ? 'differs' : '' }, el('th', { text: label }),
      values.map((v) => el('td', { text: v || '—' })));
  });
  return el('div', { class: 'field' }, el('h3', {}, icon('list-ordered'), el('span', { text: tr('Porównanie źródeł') })),
    el('div', { class: 'table-wrap' }, el('table', { class: 'compare' }, el('thead', {}, head), el('tbody', {}, rows))));
}

// ---------------------------------------------------------------- job
async function startJob(entry) {
  if (entry.job || entry.submitting) return;
  entry.submitting = true;
  askNotifications();
  renderCard(entry);
  try {
    const total = entry.preview.tracks.filter((t) => t.selected).length;
    const { format, target_root } = entry.opts;
    const res = await api.post('/jobs', { preview_id: entry.id, preset_id: BASE_PRESET, format, target_root, overrides: {} });
    watchJob(entry, { id: res.id, state: 'queued', format, target_root, progress: { done: 0, total, percent: 0 } });
    if (state.active === entry && onScreen()) window.scrollTo(0, 0);
  } catch (err) {
    ui.toast(api.errorMessage(err, tr('Nie udało się dodać do kolejki.')), { kind: 'error' });
  } finally {
    entry.submitting = false;
    renderCard(entry);
  }
}

async function cancelJob(entry) {
  const { job } = entry;
  try {
    await api.post(`/jobs/${encodeURIComponent(job.id)}/cancel`);
    if (entry.job && entry.job.id === job.id) dropJob(entry);
  } catch (err) {
    ui.toast(api.errorMessage(err, tr('Nie udało się cofnąć.')), { kind: 'error' });
  }
}

function dropJob(entry) {
  if (entry.stopJob) entry.stopJob();
  entry.stopJob = null;
  entry.job = null;
  entry.manual = true; // cancelled by hand: "Pobieraj bez klikania" must not queue it again
  renderCard(entry);
}

const FINAL = ['done', 'error', 'cancelled'];

function watchJob(entry, first) {
  entry.job = first;
  renderCard(entry);
  if (FINAL.includes(first.state)) return;
  entry.stopJob = api.subscribe(`job:${first.id}`, (type, job) => {
    if (type === 'job.state' && job) onJob(entry, job);
  });
  // The job may have moved on before the subscription was open.
  api.get(`/jobs/${encodeURIComponent(first.id)}`).then((job) => {
    if (entry.job && entry.job.id === job.id && !FINAL.includes(entry.job.state)) onJob(entry, job);
  }).catch((err) => console.warn('job', err));
}

function onJob(entry, job) {
  if (job.state === 'cancelled') { dropJob(entry); return; }
  entry.job = job;
  renderCard(entry);
  if (!FINAL.includes(job.state)) return;
  if (entry.stopJob) entry.stopJob();
  entry.stopJob = null;
  const title = [job.artist, job.title].filter(Boolean).join(' — ') || 'Album';
  if (job.state === 'done') {
    const count = job.progress ? job.progress.total : (job.tracks || []).length;
    notify(count === 1 ? tr('Pobrano utwór') : tr('Pobrano album'), title, job.album_id);
  } else {
    ui.toast(tr('Błąd pobierania: {title}. {reason}', { title, reason: (job.error && job.error.message_pl) || '' }).trim(), { kind: 'error', timeout: 0 });
  }
}

// ---------------------------------------------------------------- notifications
function askNotifications() {
  if (state.notifyAsked || !('Notification' in window)) return;
  state.notifyAsked = true;
  if (Notification.permission === 'default') Notification.requestPermission().catch(() => {});
}

function notify(title, body, albumId = null) {
  if ('Notification' in window && Notification.permission === 'granted' && document.hidden) {
    try { new Notification(title, { body, icon: '/static/icons.svg' }); return; } catch { /* fall back to toast */ }
  }
  if (albumId == null) {
    ui.toast(`${title}: ${body}`, { kind: 'ok' });
    return;
  }
  const actions = [
    { label: tr('Biblioteka'), iconName: 'library', onClick: () => showInLibrary(albumId) },
    { label: tr('Otwórz folder'), iconName: 'folder-open', onClick: () => openAlbumFolder(albumId) },
  ];
  ui.toast(`${title}: ${body}`, { kind: 'ok', timeout: 10000, actions });
}

// ---------------------------------------------------------------- screen
async function loadOptions() {
  const [settings, status] = await Promise.allSettled([api.get('/settings'), api.get('/system/status')]);
  if (settings.status === 'fulfilled' && settings.value) state.settings = settings.value;
  if (status.status === 'fulfilled' && status.value && Array.isArray(status.value.folders)) {
    state.roots = status.value.folders.filter((f) => f && f.path && f.exists !== false && f.writable !== false);
  }
  const stored = localStorage.getItem(AUTO_KEY);
  if (stored === null && state.settings) state.auto = !!state.settings.download_immediately;
  for (const entry of state.entries.values()) {
    if (entry.opts.provisional) {
      entry.opts = { ...defaultOptions(), ...(entry.opts.touched || entry.manual ? { format: entry.opts.format, touched: entry.opts.touched } : {}) };
    }
    renderCard(entry);
  }
  return stored === null;
}

function render(container) {
  ui.loadCss('download');
  state.auto = localStorage.getItem(AUTO_KEY) === '1';
  linksInput = el('textarea', {
    class: 'input links',
    attrs: { rows: 2, placeholder: tr('Wklej link z YouTube albo YouTube Music'), 'aria-label': tr('Linki'), spellcheck: 'false' },
  });
  linksInput.addEventListener('paste', () => setTimeout(() => submitLinks(linksInput), 0));
  linksInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); submitLinks(linksInput); }
  });
  const autoToggle = ui.toggle(tr('Pobieraj bez klikania'), state.auto, (v) => {
    state.auto = v;
    localStorage.setItem(AUTO_KEY, v ? '1' : '0');
    if (v) for (const entry of state.entries.values()) maybeAutoStart(entry);
  });
  linkArea = el('div', { class: 'link-slot' });
  pasteEl = el('div', { class: 'dl-paste' },
    el('div', { class: 'link-bar' }, linksInput),
    el('p', { class: 'muted small', text: tr('Album, playlista albo film. Kilka linków naraz: każdy w osobnej linii.') }),
    el('div', { class: 'auto-box' }, autoToggle.el,
      ui.info(tr('Album sam trafia do kolejki, chyba że coś czeka na Twoją decyzję.'),
        { label: tr('Co robi „Pobieraj bez klikania”') }).el),
    linkArea);
  stripEl = el('nav', { class: 'dl-strip', attrs: { 'aria-label': tr('Otwarte podglądy'), hidden: true } });
  stageEl = el('div', { class: 'dl-stage' });
  container.append(stripEl, pasteEl, stageEl);
  api.subscribe('preview:*', onPreviewEvent);
  loadOptions().then((useSettings) => { if (useSettings) autoToggle.set(state.auto); });
}

ui.registerScreen('download', { render, onShow: openFromHash });

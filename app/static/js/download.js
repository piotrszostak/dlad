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
const STATUS_LABELS = { pending: tr('trwa'), ok: tr('gotowe'), empty: tr('brak wyników'), error: tr('błąd') };
const KIND_LABELS = { ytm_album: 'Album', playlist: tr('Playlista'), video: tr('Film'), channel: tr('Kanał') };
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
let listEl;
let optionsEl;
let linkArea;
let autoBox; // "Pobieraj bez klikania" with its hint, shown next to the "Pobierz" button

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
  for (const url of links) {
    const existing = [...state.entries.values()].find((e) => e.url === url);
    if (existing) {
      setActive(existing);
      ui.toast(tr('Ten link jest już na liście.'));
      continue;
    }
    try {
      const res = await api.post('/preview', { url });
      addEntry(res.id, url);
    } catch (err) {
      if (api.errorCode(err) === 'is_channel') showChannel(url);
      else ui.toast(api.errorMessage(err, tr('Nie udało się otworzyć linku.')), { kind: 'error' });
    }
  }
}

function showChannel(url) {
  ui.clear(linkArea);
  if (ui.hasSlot('download.link')) {
    ui.renderSlots('download.link', linkArea, { url, api, ui });
    return;
  }
  linkArea.append(el('div', { class: 'notice' }, icon('alert'),
    el('span', { text: tr('To link do kanału. Pobieranie całych kanałów pojawi się w jednej z kolejnych wersji.') }),
    button('', () => ui.clear(linkArea), { kind: 'ghost icon-only', iconName: 'x', title: tr('Zamknij') })));
}

// ---------------------------------------------------------------- entries
// `manual`: a preview opened by id (Library "Dobierz brakujące") never starts by itself.
function addEntry(id, url, { manual = false } = {}) {
  const entry = {
    id, url, manual, preview: null, card: el('article', { class: 'pcard' }), opts: defaultOptions(),
    jobId: null, submitting: false, lastIndex: null, detailsOpen: false, pendingRender: false,
  };
  entry.card.addEventListener('focusout', () => setTimeout(() => {
    if (entry.pendingRender && !entry.card.contains(document.activeElement)) renderCard(entry);
  }, 0));
  entry.card.addEventListener('click', () => setActive(entry));
  state.entries.set(id, entry);
  listEl.prepend(entry.card);
  setActive(entry);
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
  updateEmpty();
}

// Opens an existing preview (created by the server) by id, e.g. #/download?preview=<id>.
function openPreview(id) {
  const existing = state.entries.get(id);
  if (existing) setActive(existing);
  else addEntry(id, '', { manual: true });
}

const PREVIEW_ROUTE = /^#\/?download\?(?:.*&)?preview=([^&]+)/;

function openFromHash() {
  const m = location.hash.match(PREVIEW_ROUTE);
  if (!m) return;
  // Drop the parameter (no hashchange event), so a reload does not reopen the preview.
  history.replaceState(null, '', '#/download');
  try {
    openPreview(decodeURIComponent(m[1]));
  } catch { /* malformed id in a hand-typed address: nothing to open */ }
}

function removeEntry(entry) {
  state.entries.delete(entry.id);
  entry.card.remove();
  if (state.active === entry) {
    // Clear first: setActive skips the panel when the entry is already active, which left
    // the removed entry's "W kolejce" button on screen for the next preview.
    state.active = null;
    const next = [...state.entries.values()].pop();
    if (next) setActive(next);
    else renderOptions();
  }
  updateEmpty();
}

function setActive(entry) {
  if (state.active === entry && optionsEl.childElementCount) return;
  state.active = entry;
  for (const e of state.entries.values()) e.card.classList.toggle('active', e === entry);
  renderOptions();
}

function setPreview(entry, p) {
  entry.preview = p;
  if (!entry.url && p.url) entry.url = p.url;
  renderCard(entry);
  if (state.active === entry) renderOptions();
  maybeAutoStart(entry);
}

function maybeAutoStart(entry) {
  const p = entry.preview;
  if (!state.auto || entry.manual || entry.jobId || entry.submitting || !p) return;
  if (p.auto_ready && unresolved(p).length === 0) startJob(entry);
}

function onPreviewEvent(type, data) {
  if (type !== 'preview.updated' || !data) return;
  const entry = state.entries.get(data.id);
  if (entry) setPreview(entry, data);
}

// ---------------------------------------------------------------- card
function renderCard(entry) {
  if (entry.card.contains(document.activeElement) && document.activeElement.matches('input:not([type=checkbox]), textarea')) {
    entry.pendingRender = true;
    return;
  }
  entry.pendingRender = false;
  const p = entry.preview;
  const card = ui.clear(entry.card);
  card.classList.toggle('sent', !!entry.jobId);
  const loading = !p || isLoading(p);
  card.classList.toggle('dl-skel', loading);
  if (loading) card.setAttribute('aria-busy', 'true');
  else card.removeAttribute('aria-busy');
  if (loading) {
    card.append(...renderSkeleton(), closeButton(entry));
    return;
  }
  if (isFailed(p)) {
    card.append(renderFailure(entry));
    return;
  }
  card.append(renderHeader(entry));
  const issues = unresolved(p);
  if (issues.length) card.append(renderIssues(entry, issues));
  card.append(renderTracks(entry));
  const slot = el('div', { class: 'slot' });
  ui.renderSlots('download.preview', slot, slotCtx(entry));
  if (slot.childElementCount) card.append(slot);
  card.append(ui.collapsible(tr('Szczegóły'), () => renderDetails(entry), {
    open: entry.detailsOpen,
    onToggle: (open) => { entry.detailsOpen = open; },
  }));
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

function renderFailure(entry) {
  const reasons = (entry.preview.match && entry.preview.match.reasons) || [];
  const info = el('div', { class: 'pcard-info' },
    el('h2', { text: tr('Nie udało się otworzyć linku') }),
    ...(reasons.length ? reasons : [tr('Sprawdź, czy link jest poprawny i czy film jest dostępny.')])
      .map((text) => el('p', { class: 'muted', text })),
    el('p', { class: 'faint small dl-fail-url', text: entry.url }));
  return el('header', { class: 'pcard-head' },
    el('div', { class: 'pcard-cover dl-fail-cover' }, icon('alert', 'icon big')), info, closeButton(entry));
}

// Grey placeholder in the shape of a finished card, so a loading link does not look empty.
function renderSkeleton() {
  const bar = (cls) => el('div', { class: `dl-skel-bar ${cls}` });
  const head = el('div', { class: 'pcard-head', attrs: { 'aria-hidden': 'true' } },
    el('div', { class: 'pcard-cover dl-skel-cover' }),
    el('div', { class: 'pcard-info' }, bar('dl-skel-title'), bar('dl-skel-artist'),
      el('div', { class: 'chips' }, bar('dl-skel-chip'), bar('dl-skel-chip'))));
  const rows = el('div', { class: 'dl-skel-rows', attrs: { 'aria-hidden': 'true' } },
    bar('dl-skel-row'), bar('dl-skel-row'), bar('dl-skel-row short'));
  return [el('span', { class: 'dl-skel-sr', text: tr('Wczytuję podgląd…') }), head, rows];
}

function slotCtx(entry) {
  return { preview: entry.preview, patch: (body) => patchPreview(entry, body), api, ui };
}

function closeButton(entry) {
  return button('', (e) => { e.stopPropagation(); removeEntry(entry); },
    { kind: 'ghost icon-only pcard-close', iconName: 'x', title: tr('Usuń z listy') });
}

function renderHeader(entry) {
  const p = entry.preview;
  const cover = coverOf(p);
  const coverBox = el('button', {
    class: 'pcard-cover',
    attrs: { type: 'button', title: cover ? tr('Okładka {width}×{height}', { width: cover.width, height: cover.height }) : tr('Brak okładki') },
    on: { click: () => cover && openCover(cover) },
  }, cover ? ui.img(cover.thumb_url, tr('Okładka')) : icon('music', 'icon big'));

  const info = el('div', { class: 'pcard-info' });
  const r = p.release;
  if (r && p.layout !== 'playlist') {
    const save = (field, conv = (v) => v) => (value) => patchPreview(entry, {
      release: { album: r.album, album_artist: r.album_artist, release_year: r.release_year, [field]: conv(value) },
    });
    info.append(
      el('h2', {}, ui.inlineEdit(r.album, save('album'), { label: 'album', placeholder: 'Album' })),
      el('div', { class: 'pcard-artist' },
        ui.inlineEdit(r.album_artist, save('album_artist'), { label: tr('wykonawca'), placeholder: tr('Wykonawca') })),
      el('div', { class: 'muted' }, ui.inlineEdit(r.release_year, save('release_year', (v) => {
        if (v === '') return null;
        const n = Number.parseInt(v, 10);
        if (!Number.isInteger(n) || n < 1000 || n > 9999) {
          ui.toast(tr('Rok musi być liczbą czterocyfrową.'), { kind: 'error' });
          throw new Error('bad year');
        }
        return n;
      }), { label: tr('rok'), placeholder: tr('Rok'), cls: 'year' })),
    );
  } else if (p.layout === 'single' && p.tracks.length) {
    // A single video without an album: its own title and artist (edited per track below).
    info.append(el('h2', { text: p.tracks[0].title }),
      el('div', { class: 'pcard-artist', text: p.tracks[0].artist }));
  } else {
    info.append(el('h2', { text: p.playlist_name || tr('Playlista') }));
  }
  const selected = p.tracks.filter((t) => t.selected).length;
  const meta = el('div', { class: 'chips' },
    el('span', { class: 'chip', text: KIND_LABELS[p.kind] || p.kind }),
    el('span', { class: 'chip', text: tr('{selected} z {n} utworów', { selected, n: p.tracks.length }) }));
  for (const [src, st] of Object.entries(p.source_status || {})) {
    const chip = el('span', { class: `chip src ${st}`, text: SOURCE_LABELS[src] || src,
      attrs: { title: `${SOURCE_LABELS[src] || src}: ${STATUS_LABELS[st] || st}` } });
    if (st === 'pending') chip.prepend(icon('loader', 'icon spin'));
    meta.append(chip);
  }
  info.append(meta);
  if (entry.jobId) {
    info.append(el('p', { class: 'sent-note' }, icon('check'), el('span', { text: tr('Dodano do kolejki.') }), ' ',
      el('a', { attrs: { href: '#/queue' }, text: tr('Pokaż kolejkę') })));
  }
  return el('header', { class: 'pcard-head' }, coverBox, info, closeButton(entry));
}

function openCover(cover) {
  ui.modal({
    title: tr('Okładka · {source} · {width}×{height}', { source: SOURCE_LABELS[cover.source] || cover.source, width: cover.width, height: cover.height }),
    content: ui.img(cover.full_url, tr('Okładka'), 'full'),
    wide: true,
  });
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

// Track list with selection (all, Shift range, single) and chosen audio version.
function renderTracks(entry) {
  const p = entry.preview;
  const tracks = p.tracks;
  const all = el('input', { attrs: { type: 'checkbox', 'aria-label': tr('Zaznacz wszystkie') } });
  const count = tracks.filter((t) => t.selected).length;
  all.checked = count === tracks.length && count > 0;
  all.indeterminate = count > 0 && count < tracks.length;
  all.addEventListener('change', () => setSelected(entry, tracks.map((t) => t.key), all.checked));
  const list = el('ol', { class: 'tracks' });
  tracks.forEach((t, index) => {
    const box = el('input', { attrs: { type: 'checkbox', 'aria-label': tr('Pobierz: {title}', { title: t.title }) } });
    box.checked = !!t.selected;
    box.addEventListener('click', (e) => {
      if (e.shiftKey && entry.lastIndex !== null && entry.lastIndex !== index) {
        const [a, b] = [Math.min(entry.lastIndex, index), Math.max(entry.lastIndex, index)];
        setSelected(entry, tracks.slice(a, b + 1).map((x) => x.key), box.checked);
      } else {
        setSelected(entry, [t.key], box.checked);
      }
      entry.lastIndex = index;
    });
    const path = p.paths && p.paths[t.key];
    const name = el('div', { class: 'track-path faint small' });
    if (path) {
      name.textContent = baseName(path.rel_path);
      name.setAttribute('title', path.rel_path);
      // One tag per problem from the server. naming.py appends the clash reason last ("plik już
      // istnieje", "ta sama nazwa co…"), so on a clash it goes first, in yellow, before truncation.
      const problems = [...(path.problems || [])];
      const clash = path.collision ? (problems.pop() || 'plik istnieje') : null;
      if (clash) name.append(el('span', { class: 'tag warn', text: clash }));
      for (const text of problems) {
        if (text !== folderCharsProblem()) name.append(el('span', { class: 'tag', text }));
      }
    }
    list.append(el('li', { class: `track${t.selected ? '' : ' off'}` },
      el('label', { class: 'track-check' }, box),
      el('span', { class: 'track-no faint', text: trackNo(t) }),
      el('div', { class: 'track-main' },
        el('div', { class: 'track-title' }, el('span', { text: t.title }),
          t.artist && p.release && t.artist !== p.release.album_artist
            ? el('span', { class: 'muted', text: ` · ${t.artist}` }) : null),
        name),
      renderVersion(entry, t),
      el('span', { class: 'track-dur faint small', text: duration(t.duration_s) })));
  });
  return el('section', { class: 'track-list' },
    el('div', { class: 'track-top' },
      el('label', { class: 'track-all muted small' }, all, el('span', { text: tr('Zaznacz wszystkie') })),
      versionLegend(tracks)),
    list);
}

// Per-track version is an icon only; the legend above the list names the icons that occur.
const VERSION_KINDS = [
  ['official', 'music', tr('Oficjalne audio')], ['video', 'film', tr('Film')], ['chapter', 'film', tr('Rozdział')],
];

function versionKind(t) {
  return t.origin === 'official' ? 'official' : t.origin === 'chapter' ? 'chapter' : 'video';
}

function versionLegend(tracks) {
  const used = new Set(tracks.map(versionKind));
  const items = VERSION_KINDS.filter(([kind]) => used.has(kind))
    .map(([, iconName, label]) => el('span', { class: 'legend-item' }, icon(iconName), el('span', { text: label })));
  return items.length ? el('div', { class: 'version-legend faint small' }, ...items) : null;
}

function renderVersion(entry, t) {
  const box = el('div', { class: 'track-version' });
  const [, iconName, label] = VERSION_KINDS.find(([kind]) => kind === versionKind(t));
  box.append(el('span', { class: 'version small', attrs: { role: 'img', 'aria-label': label, title: label } }, icon(iconName)));
  if (t.original_video_id) {
    const toOriginal = t.origin === 'official';
    box.append(button(toOriginal ? tr('Użyj filmu') : tr('Użyj oficjalnego'), (e) => {
      e.stopPropagation();
      patchPreview(entry, { track_version: { [t.key]: toOriginal ? 'original' : 'official' } }).catch(() => {});
    }, { kind: 'ghost small', title: toOriginal ? tr('Wróć do wklejonego filmu') : tr('Użyj oficjalnego audio') }));
  }
  return box;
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
  if (state.active === entry) renderOptions();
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

// ---------------------------------------------------------------- options panel
function renderOptions() {
  const entry = state.active;
  const opts = entry ? entry.opts : defaultOptions();
  const panel = ui.clear(optionsEl);
  const body = el('div', { class: 'options-body' });
  body.append(el('div', { class: 'opt-head' }, el('h3', {}, icon('volume-2'), el('span', { text: 'Format' })),
    ui.info(FORMAT_HINT, { label: tr('Jak wybrać format') }).el),
    ui.buttonRow(FORMATS, opts.format, (f) => setOption(entry, { format: f }, { format: f }), { label: 'Format' }).el);
  const roots = state.roots;
  if (roots.length > 1) {
    body.append(el('h3', {}, icon('folder-open'), el('span', { text: tr('Folder docelowy') })), ui.buttonRow(
      roots.map((r) => ({ value: r.path, label: r.role === 'library' ? tr('Biblioteka') : baseName(r.path) || r.path, hint: r.path })),
      opts.target_root, (root) => setOption(entry, { target_root: root }, { target_root: root }), { label: tr('Folder docelowy') }).el);
  }
  const p = entry && entry.preview;
  const selected = p ? p.tracks.filter((t) => t.selected).length : 0;
  const go = button(entry && entry.jobId ? tr('W kolejce') : tr('Pobierz'), () => entry && startJob(entry),
    { kind: 'primary wide', iconName: entry && entry.jobId ? 'check' : 'download' });
  go.disabled = !entry || !!entry.jobId || entry.submitting || (p && selected === 0);
  const summary = !entry ? tr('Wklej link, aby zobaczyć podgląd.')
    : !p ? tr('Możesz pobierać od razu; nazwy i tagi dojdą później.')
      : isLoading(p) ? tr('Wczytuję podgląd…')
      : isFailed(p) ? tr('Ten link nie działa.')
      : tr('{selected} z {n} utworów', { selected, n: p.tracks.length });
  panel.append(body, el('div', { class: 'options-foot' }, el('p', { class: 'muted small', text: summary }), autoBox, go));
}

function setOption(entry, change, body) {
  if (!entry) return;
  Object.assign(entry.opts, change);
  renderOptions();
  if (entry.preview && !entry.jobId) patchPreview(entry, body).catch(() => {});
}

async function startJob(entry) {
  if (entry.jobId || entry.submitting) return;
  entry.submitting = true;
  askNotifications();
  renderOptions();
  try {
    const res = await api.post('/jobs', {
      preview_id: entry.id, preset_id: BASE_PRESET, format: entry.opts.format,
      target_root: entry.opts.target_root, overrides: {},
    });
    entry.jobId = res.id;
    watchJob(entry, res.id);
    ui.toast(tr('Dodano do kolejki.'), { kind: 'ok', action: { label: tr('Kolejka'), onClick: () => { location.hash = '#/queue'; } } });
  } catch (err) {
    ui.toast(api.errorMessage(err, tr('Nie udało się dodać do kolejki.')), { kind: 'error' });
  } finally {
    entry.submitting = false;
    renderCard(entry);
    if (state.active === entry) renderOptions();
  }
}

// ---------------------------------------------------------------- notifications
function askNotifications() {
  if (state.notifyAsked || !('Notification' in window)) return;
  state.notifyAsked = true;
  if (Notification.permission === 'default') Notification.requestPermission().catch(() => {});
}

function watchJob(entry, jobId) {
  const stop = api.subscribe(`job:${jobId}`, (type, job) => {
    if (type !== 'job.state' || !job) return;
    const title = [job.artist, job.title].filter(Boolean).join(' — ') || 'Album';
    if (job.state === 'done') {
      stop();
      const count = job.progress ? job.progress.total : (job.tracks || []).length;
      notify(count === 1 ? tr('Pobrano utwór') : tr('Pobrano album'), title, job.album_id);
    } else if (job.state === 'error' || job.state === 'cancelled') {
      stop();
      if (job.state === 'error') {
        ui.toast(tr('Błąd pobierania: {title}. {reason}', { title, reason: (job.error && job.error.message_pl) || '' }).trim(), { kind: 'error', timeout: 0 });
      }
    }
  });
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
function updateEmpty() {
  listEl.classList.toggle('empty', state.entries.size === 0);
}

async function loadOptions() {
  const [settings, status] = await Promise.allSettled([api.get('/settings'), api.get('/system/status')]);
  if (settings.status === 'fulfilled' && settings.value) state.settings = settings.value;
  if (status.status === 'fulfilled' && status.value && Array.isArray(status.value.folders)) {
    state.roots = status.value.folders.filter((f) => f && f.path && f.exists !== false && f.writable !== false);
  }
  const stored = localStorage.getItem(AUTO_KEY);
  if (stored === null && state.settings) state.auto = !!state.settings.download_immediately;
  for (const entry of state.entries.values()) {
    if (entry.opts.provisional) entry.opts = defaultOptions();
  }
  return stored === null;
}

function render(container) {
  ui.loadCss('download');
  state.auto = localStorage.getItem(AUTO_KEY) === '1';
  const textarea = el('textarea', {
    class: 'input links',
    attrs: { rows: 2, placeholder: tr('Wklej link z YouTube albo YouTube Music'), 'aria-label': tr('Linki'), spellcheck: 'false' },
  });
  textarea.addEventListener('paste', () => setTimeout(() => submitLinks(textarea), 0));
  textarea.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); submitLinks(textarea); }
  });
  const autoToggle = ui.toggle(tr('Pobieraj bez klikania'), state.auto, (v) => {
    state.auto = v;
    localStorage.setItem(AUTO_KEY, v ? '1' : '0');
    if (v) for (const entry of state.entries.values()) maybeAutoStart(entry);
  });
  autoBox = el('div', { class: 'auto-box' }, autoToggle.el,
    ui.info(tr('Album sam trafia do kolejki, chyba że coś czeka na Twoją decyzję.'),
      { label: tr('Co robi „Pobieraj bez klikania”') }).el);
  linkArea = el('div', { class: 'link-slot' });
  listEl = el('div', { class: 'previews empty' },
    el('div', { class: 'empty-note faint' }, icon('download', 'icon big'),
      el('p', { text: tr('Wklej link, a podgląd pojawi się tutaj.') }),
      el('p', { class: 'small', text: tr('Album, playlista albo film. Kilka linków naraz: każdy w osobnej linii.') })));
  optionsEl = el('aside', { class: 'options', attrs: { 'aria-label': tr('Opcje pobierania') } });
  container.append(
    el('div', { class: 'dl-layout' },
      el('div', { class: 'dl-main' },
        el('div', { class: 'link-bar' }, textarea), linkArea, listEl),
      optionsEl));
  renderOptions();
  api.subscribe('preview:*', onPreviewEvent);
  loadOptions().then((useSettings) => {
    if (useSettings) autoToggle.set(state.auto);
    renderOptions();
  });
  textarea.focus();
}

ui.registerScreen('download', { render, onShow: openFromHash });

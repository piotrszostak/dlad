// One album of the Library as a page of its own (T21): cover, player, tracks and "Co zrobić z albumem",
// where every action unfolds below its own row. Shown by library.js at #/library/album/<id>.
// API shapes: app/api/library.py and app/library.py docstrings (T20).
import * as api from './api.js';
import * as ui from './ui.js';
import { coverPicker } from './covers.js';
import { tr, counted, locale } from './i18n.js';

const { el, icon, button } = ui;

const system = {
  mode: null, // 'native' | 'container' (GET /system/status)
  roots: [], // writable allowed folders [{path, role}]
};

async function act(promise, fallback) {
  try {
    return await promise;
  } catch (err) {
    ui.toast(api.errorMessage(err, fallback), { kind: 'error' });
    return null;
  }
}

function clock(seconds) {
  const s = Math.max(0, Math.round(seconds || 0));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

export const tracksText = (n) => counted(n, 'utwór', 'utwory', 'utworów');
const trackTitle = (t) => t.title || t.file;

function trackNo(t) {
  if (!t.track) return '';
  const no = String(t.track).padStart(2, '0');
  return t.disc > 1 ? `${t.disc}-${no}` : no;
}

function spinner(label) {
  return el('p', { class: 'muted lib-wait', attrs: { role: 'status' } }, icon('loader', 'icon spin'), label);
}

const errorLine = (text) => el('p', { class: 'warn-line' }, icon('alert'), el('span', { text }));

async function copyPath(path) {
  try {
    await navigator.clipboard.writeText(path);
    ui.toast(tr('Skopiowano ścieżkę folderu.'), { kind: 'ok', timeout: 2500 });
  } catch {
    ui.modal({ title: tr('Skopiuj ścieżkę'), content: el('code', { class: 'lib-path', text: path }) });
  }
}

// The download screen takes links only from its link box (channel.js does the same).
function openInDownload(url, message) {
  location.hash = '#/download';
  let tries = 40;
  const paste = () => {
    const box = document.querySelector('.screen-download .link-bar textarea');
    if (!box) {
      if (tries-- > 0) setTimeout(paste, 50);
      return;
    }
    box.value = url;
    box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    ui.toast(message, { timeout: 8000 });
  };
  setTimeout(paste, 0);
}

// ---------------------------------------------------------------- player
// Lives as long as the page, so changing the cover or the folder does not stop the music.
function createPlayer(onChange) {
  const audio = el('audio', { attrs: { preload: 'none' } });
  let tracks = [];
  let current = null;
  let dragging = false;
  const title = el('strong', { class: 'lib-now' });
  const sum = el('span', { class: 'small muted' });
  const position = el('span', { text: '0:00' });
  const length = el('span');
  const seek = el('input', { class: 'lib-seek', attrs: { type: 'range', min: 0, step: 'any', 'aria-label': tr('Miejsce w utworze') } });
  const toggle = button('', () => (current ? play(current) : null), { kind: 'primary lib-play', iconName: 'play', title: tr('Odtwórz') });
  const step = (by) => {
    const next = tracks[tracks.findIndex((t) => t.id === current.id) + by];
    if (next) play(next);
  };
  const prev = button('', () => step(-1), { kind: 'ghost icon-only lib-step', iconName: 'skip-back', title: tr('Poprzedni utwór') });
  const next = button('', () => step(1), { kind: 'ghost icon-only lib-step', iconName: 'skip-forward', title: tr('Następny utwór') });

  const time = () => {
    const now = dragging ? Number(seek.value) : audio.currentTime;
    if (!dragging) seek.value = String(now);
    position.textContent = clock(now);
    seek.setAttribute('aria-valuetext', clock(now));
    seek.style.setProperty('--done', `${(100 * now) / (Number(seek.max) || 1)}%`);
  };
  const setLength = (seconds) => {
    length.textContent = clock(seconds);
    seek.max = String(Math.max(1, seconds));
    time();
  };
  const draw = () => {
    const i = current ? tracks.findIndex((t) => t.id === current.id) : -1;
    const label = audio.paused ? tr('Odtwórz') : tr('Wstrzymaj');
    toggle.replaceChildren(icon(audio.paused ? 'play' : 'pause'));
    toggle.title = label;
    toggle.setAttribute('aria-label', label);
    toggle.disabled = seek.disabled = i < 0;
    prev.disabled = i < 1;
    next.disabled = i < 0 || i === tracks.length - 1;
    onChange(current && audio.src ? current.id : null, !audio.paused);
  };
  const choose = (t) => {
    current = t;
    audio.pause();
    audio.removeAttribute('src');
    audio.load();
    title.textContent = t ? trackTitle(t) : tr('Nie ma czego odtworzyć');
    setLength((t && t.duration_s) || 0);
  };
  const load = () => {
    const src = ui.safeUrl(current.audio_url);
    if (!audio.src && src) audio.src = src;
  };
  // The track being played pauses, any other one starts.
  function play(t) {
    if (current && t.id === current.id && !audio.paused) {
      audio.pause();
      return;
    }
    if (!current || t.id !== current.id) choose(t);
    load();
    audio.play().catch((err) => {
      if (err.name === 'AbortError') return; // another track was chosen meanwhile
      console.error(err);
      ui.toast(tr('Nie udało się odtworzyć utworu.'), { kind: 'error' });
    });
  }
  seek.addEventListener('input', () => { dragging = true; time(); });
  seek.addEventListener('change', () => {
    dragging = false;
    load();
    audio.currentTime = Number(seek.value);
    time();
  });
  audio.addEventListener('timeupdate', time);
  // The stored length comes from YouTube: it may be missing, or longer than a file with parts cut out.
  audio.addEventListener('durationchange', () => { if (Number.isFinite(audio.duration)) setLength(audio.duration); });
  for (const type of ['play', 'pause']) audio.addEventListener(type, draw);
  audio.addEventListener('ended', () => {
    const i = tracks.findIndex((t) => t.id === current.id);
    if (tracks[i + 1]) play(tracks[i + 1]);
    else { choose(tracks[0]); draw(); }
  });

  return {
    el: el('section', { class: 'lib-player', attrs: { 'aria-label': tr('Odtwarzacz') } },
      el('div', { class: 'lib-player-row' }, toggle, el('div', { class: 'lib-player-text' }, title, sum), prev, next),
      el('div', { class: 'lib-player-time small muted' }, position, seek, length), audio),
    play,
    stop: () => audio.pause(),
    // Tracks of the shown format; the current one stays when it is still among them.
    set(list) {
      tracks = list.filter((t) => t.exists);
      sum.textContent = [tracksText(list.length), clock(list.reduce((s, t) => s + (t.duration_s || 0), 0))].join(', ');
      const same = current && tracks.find((t) => t.id === current.id);
      if (same) {
        current = same;
        title.textContent = trackTitle(same);
      } else choose(tracks[0] || null);
      draw();
    },
  };
}

// ---------------------------------------------------------------- page
// onChange(album): the album changed on the server, so its tile has to follow.
export function albumPage(onChange) {
  const root = el('div', { class: 'lib-page' });
  let page = null; // context of the open album; a late answer for another one is dropped

  function close() {
    if (!page) return;
    clearTimeout(page.panelTimer);
    page.player.stop();
    page = null;
    root.replaceChildren();
  }

  async function open(id) {
    close();
    const ctx = { album: null, format: null, mbBusy: false, panelTimer: null, panelToken: null, cover: ui.risingCover() };
    ctx.player = createPlayer((trackId, playing) => markPlaying(ctx, trackId, playing));
    ctx.isOpen = () => page === ctx;
    ctx.changed = onChange;
    ctx.update = (album) => {
      onChange(album);
      if (ctx.isOpen()) render(ctx, album);
    };
    page = ctx;
    root.replaceChildren(spinner(el('span', { text: tr('Wczytywanie albumu…') })));
    try {
      const [album] = await Promise.all([api.get(`/library/${id}`), loadSystem()]);
      if (ctx.isOpen()) render(ctx, album);
    } catch (err) {
      if (!ctx.isOpen()) return;
      root.replaceChildren(el('div', { class: 'lib-page-error' }, errorLine(api.errorMessage(err, tr('Nie udało się wczytać albumu.'))),
        el('a', { class: 'btn outline lib-big', attrs: { href: '#/library' } }, el('span', { text: tr('Wróć do Biblioteki') }))));
    }
  }

  function render(ctx, album) {
    ctx.album = album;
    const formats = album.formats || [];
    if (!formats.includes(ctx.format)) ctx.format = formats[0] || null;
    const name = album.album || album.folder || tr('Bez tytułu');
    document.title = `${name} · dlad`;
    ctx.cover.show(album.cover_thumb_url, album.cover_full_url);
    ctx.tracks = el('ol', { class: 'lib-tracks' });
    const about = el('span', { class: 'muted lib-line' });
    const drawTracks = () => {
      const shown = (album.tracks || []).filter((t) => formats.length < 2 || t.format === ctx.format);
      about.textContent = [tracksText(shown.length), formats.join(' + ')].filter(Boolean).join(', ');
      ctx.tracks.replaceChildren(...shown.map((t) => trackRow(ctx, t)));
      ctx.player.set(shown);
    };
    const added = album.downloaded_at ? new Date(album.downloaded_at * 1000).toLocaleDateString(locale) : null;
    const fileCount = counted((album.tracks || []).length, 'plik', 'pliki', 'plików');
    root.replaceChildren(
      el('div', { class: 'lib-page-cover' }, ctx.cover.el),
      el('div', { class: 'lib-page-body' },
        el('div', {}, el('h1', { class: 'lib-page-title', text: name }),
          el('p', { class: 'lib-page-meta' },
            el('span', { class: 'lib-line', text: [album.album_artist || tr('Nieznany wykonawca'), album.release_year].filter(Boolean).join(', ') }), about)),
        review(ctx),
        ctx.player.el,
        el('section', { attrs: { 'aria-label': tr('Utwory') } },
          formats.length > 1 ? ui.buttonRow(formats.map((f) => ({ value: f, label: f })), ctx.format,
            (f) => { ctx.format = f; drawTracks(); }, { label: tr('Format') }).el : null,
          ctx.tracks),
        actions(ctx),
        el('p', { class: 'small muted lib-path' },
          el('span', { class: 'lib-line', text: added ? tr('{files}, dodano {date}', { files: fileCount, date: added }) : fileCount }),
          el('span', { class: 'lib-line', text: album.folder_path || album.folder }))));
    drawTracks();
  }

  return { el: root, open, close };
}

async function loadSystem() {
  if (system.mode) return;
  try {
    const st = await api.get('/system/status');
    system.mode = st.mode || null;
    system.roots = (st.folders || []).filter((f) => f && f.path && (f.role === 'library' || f.role === 'extra') && f.exists !== false && f.writable !== false);
  } catch { /* defaults: "Otwórz folder" falls back to copying on 409 */ }
}

function review(ctx) {
  const { album } = ctx;
  if (!album.needs_review) return null;
  const fetch = album.incomplete && album.source_url ? fetchButton(ctx) : null;
  return el('section', { class: 'lib-review', attrs: { 'aria-label': tr('Do sprawdzenia') } },
    el('div', { class: 'lib-review-reasons' }, (album.review_reasons || []).map(errorLine)), fetch);
}

// ---------------------------------------------------------------- tracks
function trackRow(ctx, t) {
  const other = t.artist && t.artist !== ctx.album.album_artist ? t.artist : null;
  const row = el('button', { class: 'lib-track', attrs: { type: 'button' }, on: { click: () => ctx.player.play(t) } },
    el('span', { class: 'lib-track-no small muted' }, el('span', { text: trackNo(t) })),
    el('span', { class: 'lib-track-main' },
      el('span', { class: 'lib-track-title', text: trackTitle(t) }),
      other ? el('span', { class: 'small muted', text: other }) : null,
      t.exists ? null : el('span', { class: 'warn-line small' }, icon('alert'), el('span', { text: tr('Pliku nie ma na dysku.') }))),
    el('span', { class: 'lib-track-time small muted', text: t.duration_s ? clock(t.duration_s) : '' }));
  row.dataset.id = String(t.id);
  row.disabled = !t.exists;
  return el('li', {}, row);
}

function markPlaying(ctx, trackId, playing) {
  for (const row of ctx.tracks ? ctx.tracks.querySelectorAll('.lib-track') : []) {
    const on = row.dataset.id === String(trackId);
    row.classList.toggle('playing', on);
    if (on) row.setAttribute('aria-current', 'true');
    else row.removeAttribute('aria-current');
    const no = row.querySelector('.lib-track-no');
    const mark = no.querySelector('.icon');
    if (mark) mark.remove();
    if (on) no.append(icon(playing ? 'pause' : 'play'));
  }
}

// ---------------------------------------------------------------- actions
function actions(ctx) {
  const { album } = ctx;
  const grid = el('div', { class: 'lib-actions' });
  const panel = el('section', { class: 'lib-panel' });
  let opener = null; // button whose panel is open

  const leavePanel = () => {
    clearTimeout(ctx.panelTimer);
    ctx.panelToken = {};
  };
  const closePanel = () => {
    leavePanel();
    panel.remove();
    if (!opener) return;
    opener.setAttribute('aria-expanded', 'false');
    opener.focus({ preventScroll: true });
    opener = null;
  };
  // Every new content gets a fresh token, so a late answer can tell whether its panel is still open.
  ctx.showPanel = (from, heading, ...content) => {
    leavePanel();
    if (opener && opener !== from) opener.setAttribute('aria-expanded', 'false');
    opener = from;
    from.setAttribute('aria-expanded', 'true');
    panel.setAttribute('aria-label', heading);
    panel.replaceChildren(el('div', { class: 'lib-panel-head' }, el('h2', { text: heading }),
      button('', closePanel, { kind: 'ghost icon-only lib-step', iconName: 'x', title: tr('Zamknij: {title}', { title: heading }) })),
    // Optional parts come as null; replaceChildren would print them as the text "null".
    ...content.filter(Boolean));
    if (from.parentNode.nextSibling !== panel) from.parentNode.after(panel);
    return ctx.panelToken;
  };
  ctx.closePanel = closePanel;

  const row = (iconName, label, onClick, { unfolds = false } = {}) => {
    const b = el('button', { class: 'lib-action', attrs: { type: 'button', 'aria-expanded': unfolds ? 'false' : null } }, icon(iconName), el('span', { text: label }));
    b.addEventListener('click', () => (unfolds && opener === b ? closePanel() : onClick(b)));
    grid.append(el('div', {}, b));
    return b;
  };
  const unfolds = { unfolds: true };
  if (system.mode === 'container') row('copy', tr('Kopiuj ścieżkę'), () => copyPath(album.folder_path));
  else row('folder-open', tr('Otwórz folder'), () => openFolder(album));
  row('image', tr('Zmień okładkę'), (b) => changeCover(ctx, b), unfolds);
  row('folder', tr('Zmień folder'), (b) => moveForm(ctx, b), unfolds);
  ctx.mbButtons = [
    row('rotate-ccw', tr('Odśwież metadane'), (b) => refreshDiff(ctx, b), unfolds),
    row('list-ordered', tr('Sprawdź kompletność'), (b) => completeness(ctx, b), unfolds),
    row('disc', tr('Zmień wydanie'), (b) => changeEdition(ctx, b), unfolds),
  ];
  setMbBusy(ctx, ctx.mbBusy);
  if (album.source_url) {
    row('download', tr('Pobierz ponownie'), () => openInDownload(album.source_url, tr('Oto podgląd albumu. Utwory zapisane w archiwum aplikacja pominie; żeby pobrać je od nowa, najpierw użyj „Usuń z archiwum”.')));
  }
  row('trash-2', tr('Usuń z archiwum'), (b) => removeFromArchive(ctx, b), unfolds);
  return el('section', { class: 'lib-todo' }, el('h2', { text: tr('Co zrobić z albumem') }), grid);
}

async function openFolder(album) {
  try {
    await api.post(`/library/${album.id}/open`);
  } catch (err) {
    if (api.errorCode(err) === 'container_mode') copyPath(album.folder_path);
    else ui.toast(api.errorMessage(err, tr('Nie udało się otworzyć folderu.')), { kind: 'error' });
  }
}

function changeCover(ctx, from) {
  const { album } = ctx;
  ctx.showPanel(from, tr('Zmień okładkę'), coverPicker({
    artist: album.album_artist || '',
    album: album.album || '',
    mbReleaseId: album.mb_release_id || null,
    onChoose: async (coverId) => {
      const next = await act(api.post(`/library/${album.id}/cover`, { cover_id: coverId }), tr('Nie udało się zmienić okładki.'));
      if (!next) return;
      ctx.update(next);
      if (next.errors && next.errors.length) ui.toast(tr('Okładka zmieniona, ale nie we wszystkich plikach ({n}).', { n: next.errors.length }), { kind: 'error' });
      else ui.toast(tr('Okładka zmieniona.'), { kind: 'ok', timeout: 3000 });
    },
  }));
}

function moveForm(ctx, from) {
  const { album } = ctx;
  const input = el('input', { class: 'lib-input', attrs: { type: 'text', spellcheck: 'false', autocomplete: 'off' } });
  input.value = album.folder || '';
  const hints = el('div', { class: 'lib-hints' });
  const hintsBox = el('div', {}, el('p', { class: 'small muted', text: tr('Istniejące foldery') }), hints);
  hintsBox.hidden = true;
  const rootLabel = el('span', { class: 'small muted lib-path' });
  let root = album.root;
  const showRoot = () => { rootLabel.textContent = tr('Folder w {root}', { root: root || '' }); };
  showRoot();
  const roots = system.roots.length > 1 ? ui.buttonRow(system.roots.map((r) => ({
    value: r.path, label: r.role === 'library' ? tr('Biblioteka') : r.path.split('/').filter(Boolean).pop() || r.path, hint: r.path,
  })), root, (v) => { root = v; showRoot(); }, { label: tr('Folder docelowy') }).el : null;
  let timer = null;
  let seq = 0;
  const loadHints = async () => {
    const q = input.value.trim();
    const mine = ++seq;
    let items = [];
    if (q.length > 1) {
      try {
        items = (await api.get(`/library/folders?q=${encodeURIComponent(q)}`)).items || [];
      } catch {
        return; // only hints: typing still works
      }
    }
    if (mine !== seq) return;
    hints.replaceChildren(...items.filter((h) => h.path !== q).slice(0, 8).map((h) => button(h.path,
      () => { input.value = h.path; input.focus(); loadHints(); },
      { kind: 'lib-hint', iconName: 'folder', title: h.kind === 'artist' ? tr('Pisownia wykonawcy z biblioteki') : tr('Istniejący folder') })));
    hintsBox.hidden = !hints.childElementCount;
  };
  input.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(loadHints, 250); });
  const go = button(tr('Przenieś pliki'), async () => {
    const folder = input.value.trim().replace(/^\/+|\/+$/g, '');
    if (!folder) return;
    go.disabled = true;
    const next = await act(api.post(`/library/${album.id}/move`, { folder, target_root: root || null }), tr('Nie udało się przenieść albumu.'));
    go.disabled = false;
    if (next) {
      ctx.update(next);
      ui.toast(tr('Album przeniesiony.'), { kind: 'ok', timeout: 3000 });
    }
  }, { kind: 'primary lib-big' });
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); go.click(); } });
  ctx.showPanel(from, tr('Zmień folder'), roots, el('label', { class: 'lib-field' }, rootLabel, input), hintsBox,
    el('p', { class: 'muted small', text: tr('Aplikacja przeniesie pliki we wszystkich formatach i cover.jpg.') }), go);
  input.focus({ preventScroll: true });
  loadHints();
}

function removeFromArchive(ctx, from) {
  const { album } = ctx;
  const remove = button(tr('Usuń z archiwum'), async () => {
    remove.disabled = true;
    const r = await act(api.del(`/library/${album.id}/archive`), tr('Nie udało się usunąć z archiwum.'));
    remove.disabled = false;
    if (!r) return;
    if (ctx.isOpen()) ctx.closePanel();
    ui.toast(r.removed ? tr('Usunięto z archiwum: {removed}.', { removed: r.removed }) : tr('Tego albumu nie było w archiwum.'), { kind: 'ok', timeout: 3000 });
  }, { kind: 'primary lib-big' });
  ctx.showPanel(from, tr('Usunąć z archiwum?'),
    el('p', { text: tr('Pliki zostają na dysku. Aplikacja zapomni tylko, że pobrała te utwory, więc przy następnym pobraniu tego albumu ściągnie je od nowa.') }),
    el('div', { class: 'lib-panel-foot' }, remove, button(tr('Zostaw'), ctx.closePanel, { kind: 'outline lib-big' })));
}

// ---------------------------------------------------------------- MusicBrainz requests
// "Odśwież metadane", "Sprawdź kompletność" and "Zmień wydanie" ask MusicBrainz, which can take
// 18 s and more when it is overloaded (503, the server retries). One such request per album page at
// a time: all three buttons stay disabled until it settles, also when the page is drawn again.
const SLOW_MB_MS = 5000;
const EDITION_ROW = 2; // "Zmień wydanie" in ctx.mbButtons

function setMbBusy(ctx, busy) {
  ctx.mbBusy = busy;
  for (const b of ctx.mbButtons) b.disabled = busy;
}

// Shows the spinner, sends the request and returns {data} or {error}, with stale: true when the user
// closed the panel, opened another one or left the page meanwhile, so a late answer never replaces it.
// releaseId: the edition the user has just picked, saved first.
async function mbRequest(ctx, from, heading, waitText, url, releaseId, send = api.post) {
  const label = el('span', { text: waitText });
  const token = ctx.showPanel(from, heading, spinner(label));
  ctx.panelTimer = setTimeout(() => { label.textContent = tr('MusicBrainz odpowiada wolno, czekam…'); }, SLOW_MB_MS);
  setMbBusy(ctx, true);
  let result;
  try {
    if (releaseId) await api.put(`/library/${ctx.album.id}/release`, { mb_release_id: releaseId });
    result = { data: await send(url) };
  } catch (err) {
    result = { error: err };
  }
  setMbBusy(ctx, false);
  return { ...result, stale: ctx.panelToken !== token || !ctx.isOpen() };
}

function releaseButtons(releases, pick) {
  return el('div', { class: 'lib-panel-foot' }, releases.map((r) => {
    const b = button(
      [tracksText(r.total_tracks), r.total_discs > 1 ? counted(r.total_discs, 'płyta', 'płyty', 'płyt') : null, r.release_year].filter(Boolean).join(' · '),
      () => pick(r.mb_release_id), { kind: 'outline lib-big', iconName: r.current ? 'check' : null });
    if (r.current) b.setAttribute('aria-current', 'true');
    return b;
  }));
}

// The files do not tell how many tracks the album has and editions of different sizes fit them.
// Returns false when the error is another one.
function releaseChoice(ctx, from, title, err, pick) {
  if (api.errorCode(err) !== 'choose_release') return false;
  ctx.showPanel(from, title, el('p', { text: tr('Które wydanie masz?') }), releaseButtons(api.errorReleases(err), pick));
  return true;
}

const shown = (value) => (value === null || value === undefined || value === '' ? '—' : String(value));

function change(before, after) {
  return [el('span', { class: 'lib-old', text: shown(before) }), el('span', { class: 'muted', text: ' → ' }), el('strong', { text: shown(after) })];
}

const heading = (text) => el('span', { class: 'muted lib-line', text });

// One track: its file name (without the folder, unless that changes too), then what changes in its tags.
function trackChanges(t) {
  const folder = (path) => path.slice(0, path.lastIndexOf('/') + 1);
  const same = folder(t.old_name) === folder(t.new_name);
  const name = (path) => (same ? path.slice(folder(path).length) : path);
  return el('li', {}, t.renamed ? el('div', {}, change(name(t.old_name), name(t.new_name))) : heading(name(t.new_name)),
    (t.changes || []).map((c) => el('div', { class: 'small' }, el('span', { class: 'muted', text: `${c.label}: ` }), change(c.old, c.new))));
}

async function refreshDiff(ctx, from, releaseId) {
  const { album } = ctx;
  const res = await mbRequest(ctx, from, tr('Odśwież metadane'), tr('Pobieram dane z MusicBrainz…'), `/library/${album.id}/refresh`, releaseId);
  if (res.stale) return;
  if (res.error && releaseChoice(ctx, from, tr('Odśwież metadane'), res.error, (id) => refreshDiff(ctx, from, id))) return;
  if (res.error) {
    ctx.showPanel(from, tr('Odśwież metadane'), errorLine(api.errorMessage(res.error, tr('Nie udało się pobrać danych z MusicBrainz.'))));
    return;
  }
  const diff = res.data;
  const rel = diff.release || {};
  const source = el('p', { class: 'muted small', text: tr('Wydanie w MusicBrainz: {release}', { release: [rel.album_artist, rel.album, rel.release_year].filter(Boolean).join(', ') }) });
  const left = (diff.unmatched || []).map((u) => u.title).join(', ');
  const unmatched = left ? el('p', { class: 'small muted', text: tr('Bez odpowiednika w wydaniu (bez zmian): {titles}', { titles: left }) }) : null;
  if (!diff.has_changes) {
    ctx.showPanel(from, tr('Odśwież metadane'), source, el('p', { text: tr('Tagi i nazwy plików zgadzają się z MusicBrainz.') }), unmatched);
    return;
  }
  const apply = button(tr('Zapisz zmiany'), async () => {
    apply.disabled = true;
    const next = await act(api.post(`/library/${album.id}/refresh/apply`), tr('Nie udało się zapisać zmian.'));
    apply.disabled = false;
    if (!next) return;
    ctx.update(next);
    const errors = next.errors || [];
    ui.toast(errors.length ? tr('Zapisano, ale z błędami: {n}.', { n: errors.length }) : tr('Tagi i nazwy plików poprawione.'), { kind: errors.length ? 'error' : 'ok' });
  }, { kind: 'primary lib-big' });
  const changes = [
    ...(diff.album || []).map((c) => el('li', {}, heading(c.label), change(c.old, c.new))),
    ...(diff.tracks || []).filter((t) => t.renamed || (t.changes || []).length).map(trackChanges),
  ];
  ctx.showPanel(from, tr('Było i będzie'), source, el('ul', { class: 'lib-diffs' }, changes), unmatched,
    el('p', { class: 'muted small', text: tr('Muzyka nie będzie pobierana ponownie; zmienią się tylko tagi i nazwy plików.') }), apply);
}

async function completeness(ctx, from, releaseId) {
  const { album } = ctx;
  const at = ctx.mbButtons.indexOf(from);
  const title = at === EDITION_ROW ? tr('Zmień wydanie') : tr('Sprawdź kompletność');
  const res = await mbRequest(ctx, from, title, tr('Porównuję z wydaniem w MusicBrainz…'), `/library/${album.id}/completeness`, releaseId);
  // The check may change the reasons to review: the tile follows even if the panel moved on, but then
  // the page is not drawn again, because that would close whatever the user has opened since.
  const next = res.data ? await act(api.get(`/library/${album.id}`)) : null;
  if (next && String(next.review_reasons) !== String(album.review_reasons)) {
    if (res.stale) ctx.changed(next);
    else ctx.update(next);
  }
  if (res.stale || !ctx.isOpen()) return;
  const row = ctx.mbButtons[at]; // drawing the page again has replaced `from`
  if (res.error && releaseChoice(ctx, row, title, res.error, (id) => completeness(ctx, row, id))) return;
  if (res.error) {
    ctx.showPanel(row, title, errorLine(api.errorMessage(res.error, tr('Nie udało się sprawdzić kompletności.'))));
    return;
  }
  const { present, total, missing = [], can_fetch_missing: canFetch } = res.data;
  if (!missing.length) {
    ctx.showPanel(row, tr('Album jest kompletny'), el('p', { text: tr('Masz {present} z {total} utworów.', { present, total }) }));
    return;
  }
  const multi = (album.formats || []).length > 1;
  const names = missing.map((t) => (multi ? `${t.title} (${t.formats.join(', ')})` : t.title)).join(', ');
  ctx.showPanel(row, tr('Masz {present} z {total} utworów', { present, total }),
    el('p', {}, el('strong', { text: `${tr('Brakuje')}: ` }), names),
    canFetch && album.source_url ? fetchButton(ctx)
      : el('p', { class: 'muted small', text: tr('Nie wiadomo, skąd pobrano ten album: dodaj go na ekranie „Pobieranie”.') }));
}

// Every edition that fits the files; picking one saves it and shows what is missing from it.
async function changeEdition(ctx, from) {
  const title = tr('Zmień wydanie');
  const res = await mbRequest(ctx, from, title, tr('Szukam wydań w MusicBrainz…'), `/library/${ctx.album.id}/releases`, null, api.get);
  if (res.stale) return;
  if (res.error) {
    ctx.showPanel(from, title, errorLine(api.errorMessage(res.error, tr('Nie udało się pobrać listy wydań.'))));
    return;
  }
  const { releases } = res.data;
  const only = releases.length === 1 && releases[0].current;
  ctx.showPanel(from, title, el('p', { text: only ? tr('MusicBrainz nie ma innego wydania, do którego pasują Twoje pliki.') : tr('Które wydanie masz?') }),
    releaseButtons(releases, (id) => completeness(ctx, from, id)));
}

// The server builds the preview with only the missing tracks selected; the download screen
// opens it by id (#/download?preview=<id>, download.js) and leaves the start to the user.
function fetchButton(ctx) {
  const btn = button(tr('Dobierz brakujące'), async () => {
    const label = btn.querySelector('span');
    btn.disabled = true;
    label.textContent = tr('Szukam brakujących…');
    const res = await act(api.post(`/library/${ctx.album.id}/completeness`, { fetch_missing: true }), tr('Nie udało się przygotować podglądu.'));
    btn.disabled = false;
    label.textContent = tr('Dobierz brakujące');
    if (!res || !ctx.isOpen()) return;
    location.hash = `#/download?preview=${encodeURIComponent(res.preview_id)}`;
    if (res.selected) {
      const what = counted(res.selected, 'brakujący utwór', 'brakujące utwory', 'brakujących utworów');
      ui.toast(tr('Zaznaczono {what}. Sprawdź i kliknij „Pobierz”.', { what }), { kind: 'ok', timeout: 8000 });
    } else {
      ui.toast(tr('Nie udało się dopasować brakujących utworów: zaznacz je ręcznie i kliknij „Pobierz”.'), { timeout: 10000 });
    }
  }, { kind: 'primary lib-big', iconName: 'download' });
  return btn;
}

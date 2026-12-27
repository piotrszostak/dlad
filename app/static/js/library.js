// Screen "Biblioteka" (owner: T21): cover grid with search and "Do sprawdzenia" filter, album card
// with actions and player, download history with retry. API shapes: app/api/library.py and
// app/library.py docstrings (T20), app/jobs.py docstring (GET /jobs, T13).
import * as api from './api.js';
import * as ui from './ui.js';
import { openCoverPicker } from './covers.js';
import { tr, counted, locale } from './i18n.js';

const { el, icon, button } = ui;

const JOB_STATES = {
  queued: tr('w kolejce'), downloading: tr('pobieranie'), processing: tr('przetwarzanie'),
  tagging: tr('tagowanie'), done: tr('gotowe'), error: tr('błąd'), cancelled: tr('anulowane'),
};
const PAGE = 40;
const SCAN_POLL_MS = 2000;

const state = {
  view: 'albums', // 'albums' | 'history'
  q: '',
  review: false,
  mode: null, // 'native' | 'container' (GET /system/status)
  roots: [], // writable allowed folders [{path, role}]
  tiles: new Map(), // album id -> tile node
};
let els = null;
let searchTimer = null;
let scanTimer = null;

// ---------------------------------------------------------------- helpers
async function act(promise, fallback) {
  try {
    return await promise;
  } catch (err) {
    ui.toast(api.errorMessage(err, fallback), { kind: 'error' });
    return null;
  }
}

function date(ts) {
  return ts ? new Date(ts * 1000).toLocaleDateString(locale) : '';
}

function clock(seconds) {
  if (!seconds && seconds !== 0) return '';
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

function formatsLabel(formats) {
  return (formats || []).map((f) => String(f).toUpperCase()).join(' · ');
}

function spinner(text) {
  return el('p', { class: 'muted lib-wait' }, icon('loader', 'icon spin'), el('span', { text }));
}

async function copyText(text, done) {
  try {
    await navigator.clipboard.writeText(text);
    ui.toast(done, { kind: 'ok', timeout: 2500 });
  } catch {
    ui.modal({ title: tr('Skopiuj ścieżkę'), content: el('code', { class: 'lib-path', text }) });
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
    if (message) ui.toast(message, { timeout: 8000 });
  };
  setTimeout(paste, 0);
}

// ---------------------------------------------------------------- album grid
function albumTile(a) {
  const node = el('button', {
    class: `lib-tile${a.needs_review ? ' review' : ''}`,
    attrs: { type: 'button', title: a.folder || null },
    on: { click: () => openAlbum(a.id) },
  },
  el('span', { class: 'lib-cover' },
    a.cover_thumb_url ? ui.img(a.cover_thumb_url, '', 'lib-img') : el('span', { class: 'lib-img placeholder' }, icon('music', 'icon big')),
    a.needs_review ? el('span', { class: 'lib-flag' }, icon('alert'), el('span', { text: tr('Do sprawdzenia') })) : null),
  el('span', { class: 'lib-album', text: a.album || a.folder || tr('Bez tytułu') }),
  el('span', { class: 'lib-artist', text: a.album_artist || tr('Nieznany wykonawca') }),
  el('span', { class: 'lib-meta' },
    el('span', { text: date(a.downloaded_at) }),
    el('span', { class: 'lib-formats', text: formatsLabel(a.formats) })));
  state.tiles.set(a.id, node);
  return node;
}

function updateTile(a) {
  const old = state.tiles.get(a.id);
  if (old && old.isConnected) old.replaceWith(albumTile(a));
}

function albumsList() {
  state.tiles.clear();
  const q = state.q;
  const review = state.review;
  return ui.lazyList({
    cls: 'lib-grid',
    empty: q ? tr('Nic nie pasuje do wyszukiwania.')
      : review ? tr('Nic nie czeka na sprawdzenie.') : tr('Biblioteka jest pusta. Zacznij od „Wklej link” na górze ekranu, a pobrane albumy pojawią się tutaj.'),
    fetchPage: async (cursor) => {
      const params = new URLSearchParams({ limit: String(PAGE) });
      if (q) params.set('q', q);
      if (review) params.set('filter', 'review');
      if (cursor) params.set('cursor', cursor);
      const page = await api.get(`/library?${params}`);
      setLibraryStatus(page);
      return page;
    },
    renderItem: albumTile,
  });
}

// ---------------------------------------------------------------- history
function retryable(job) {
  return job.state === 'error' || job.state === 'cancelled'
    || (job.state === 'done' && (job.tracks || []).some((t) => t.state === 'error'));
}

function historyRow(job) {
  const stateEl = el('span', { class: `lib-state st-${job.state}`, text: JOB_STATES[job.state] || job.state });
  const failed = (job.tracks || []).filter((t) => t.state === 'error').length;
  const retry = retryable(job) ? button(tr('Ponów'), async () => {
    retry.disabled = true;
    if (await act(api.post(`/jobs/${encodeURIComponent(job.id)}/retry`), tr('Nie udało się ponowić.')) !== null) {
      retry.remove();
      stateEl.className = 'lib-state st-queued';
      stateEl.textContent = JOB_STATES.queued;
      ui.toast(tr('Ponowiono pobieranie.'), { kind: 'ok', action: { label: tr('Kolejka'), onClick: () => { location.hash = '#/queue'; } } });
    } else retry.disabled = false;
  }, { kind: 'small', iconName: 'rotate-ccw', title: tr('Pobierz ponownie nieudane utwory') }) : null;
  return el('article', { class: 'lib-job' },
    job.cover_thumb ? ui.img(job.cover_thumb, '', 'lib-job-cover') : el('span', { class: 'lib-job-cover placeholder' }, icon('music')),
    el('div', { class: 'lib-job-body' },
      el('strong', { class: 'lib-job-title', text: job.title || tr('Bez tytułu') }),
      el('span', { class: 'muted small lib-job-sub', text: [job.artist, job.format && job.format.toUpperCase(), date(job.finished_at || job.created_at)].filter(Boolean).join(' · ') }),
      failed && job.state === 'done' ? el('span', { class: 'small lib-job-err', text: tr('Utwory z błędami: {failed}', { failed }) }) : null,
      job.state === 'error' && job.error ? el('span', { class: 'small lib-job-err', text: job.error.message_pl || job.error.code }) : null),
    stateEl, retry);
}

function historyList() {
  const q = state.q;
  return ui.lazyList({
    cls: 'lib-history',
    empty: q ? tr('Nic nie pasuje do wyszukiwania.') : tr('Historia pobrań jest pusta.'),
    fetchPage: (cursor) => {
      const params = new URLSearchParams();
      if (q) params.set('q', q);
      if (cursor) params.set('cursor', cursor);
      const qs = params.toString();
      return api.get(`/jobs${qs ? `?${qs}` : ''}`);
    },
    renderItem: historyRow,
  });
}

// ---------------------------------------------------------------- album card
async function openAlbum(id) {
  const body = el('div', { class: 'lib-card' }, spinner(tr('Wczytywanie albumu…')));
  const m = ui.modal({ title: 'Album', content: body, wide: true });
  try {
    renderCard(m, body, await api.get(`/library/${id}`));
  } catch (err) {
    body.replaceChildren(el('p', { class: 'lib-error', text: api.errorMessage(err, tr('Nie udało się wczytać albumu.')) }));
  }
}

function renderCard(m, body, album) {
  const title = m.el.querySelector('.modal-head h2');
  if (title) title.textContent = album.album || album.folder || 'Album';
  const panel = el('section', { class: 'lib-panel', attrs: { 'aria-live': 'polite' } });
  panel.hidden = true;
  const player = el('audio', { class: 'lib-audio', attrs: { controls: true, preload: 'none' } });
  const nowPlaying = el('span', { class: 'small muted lib-now' });
  const playerBox = el('div', { class: 'lib-player' }, nowPlaying, player);
  playerBox.hidden = true;

  const ctx = { m, body, album, panel, player, nowPlaying, playerBox, format: (album.formats || [])[0] || null };
  const update = (next) => {
    updateTile(next);
    renderCard(m, body, next);
    refreshStatus();
  };
  ctx.update = update;

  // Every new panel content gets a fresh token, so a late answer can tell whether its panel
  // is still the one on screen (see mbRequest).
  const leavePanel = () => {
    clearTimeout(ctx.panelTimer);
    ctx.panelToken = {};
  };
  const showPanel = (heading, ...content) => {
    leavePanel();
    panel.hidden = false;
    panel.replaceChildren(el('div', { class: 'lib-panel-head' }, el('h3', { text: heading }),
      button('', () => { leavePanel(); panel.hidden = true; panel.replaceChildren(); }, { kind: 'ghost icon-only', iconName: 'x', title: tr('Zamknij') })),
    // Optional parts come as null; replaceChildren would print them as the text "null".
    ...content.filter((c) => c !== null && c !== undefined && c !== false));
    return ctx.panelToken;
  };
  ctx.showPanel = showPanel;

  const facts = [
    album.release_year ? String(album.release_year) : null,
    album.track_count ? counted(album.track_count, 'plik', 'pliki', 'plików') : null,
    formatsLabel(album.formats),
    album.downloaded_at ? (album.origin === 'scan' ? tr('w bibliotece od {date}', { date: date(album.downloaded_at) }) : tr('pobrano {date}', { date: date(album.downloaded_at) })) : null,
  ].filter(Boolean);
  const reasons = album.needs_review ? el('div', { class: 'lib-review' }, icon('alert'),
    el('div', {}, el('strong', { text: tr('Do sprawdzenia') }),
      el('ul', {}, (album.review_reasons || []).map((r) => el('li', { text: r }))))) : null;

  const head = el('div', { class: 'lib-card-head' },
    album.cover_thumb_url ? ui.img(album.cover_thumb_url, tr('Okładka'), 'lib-card-cover') : el('span', { class: 'lib-card-cover placeholder' }, icon('music', 'icon big')),
    el('div', { class: 'lib-card-info' },
      el('p', { class: 'lib-card-artist', text: album.album_artist || tr('Nieznany wykonawca') }),
      el('p', { class: 'lib-card-album', text: album.album || tr('Bez tytułu') }),
      el('p', { class: 'muted small', text: facts.join(' · ') }),
      el('p', { class: 'faint small lib-path', text: album.folder_path || album.folder }),
      reasons));

  body.replaceChildren(head, actions(ctx), panel, playerBox, trackList(ctx));
}

function actions(ctx) {
  const { album } = ctx;
  const id = album.id;
  const firstPlayable = () => (album.tracks || []).find((t) => t.exists && (!ctx.format || t.format === ctx.format));
  const listen = button(tr('Odsłuchaj'), () => {
    const t = firstPlayable();
    if (t) play(ctx, t);
  }, { kind: 'small primary', iconName: 'volume-2' });
  listen.disabled = !firstPlayable();
  const folderBtn = state.mode === 'container'
    ? button(tr('Kopiuj ścieżkę'), () => copyText(album.folder_path, tr('Skopiowano ścieżkę folderu.')), { kind: 'small', iconName: 'copy' })
    : button(tr('Otwórz folder'), async () => {
      try {
        await api.post(`/library/${id}/open`);
      } catch (err) {
        if (api.errorCode(err) === 'container_mode') copyText(album.folder_path, tr('Skopiowano ścieżkę folderu.'));
        else ui.toast(api.errorMessage(err, tr('Nie udało się otworzyć folderu.')), { kind: 'error' });
      }
    }, { kind: 'small', iconName: 'folder-open' });
  const again = album.source_url ? button(tr('Pobierz ponownie'), () => {
    ctx.m.close();
    openInDownload(album.source_url, tr('Oto podgląd albumu. Utwory zapisane w archiwum aplikacja pominie; żeby pobrać je od nowa, najpierw użyj „Usuń z archiwum”.'));
  }, { kind: 'small', iconName: 'download' }) : null;
  return el('div', { class: 'lib-actions' },
    listen,
    folderBtn,
    button(tr('Zmień okładkę'), () => changeCover(ctx), { kind: 'small', iconName: 'image' }),
    button(tr('Zmień folder'), () => moveForm(ctx), { kind: 'small', iconName: 'folder' }),
    mbButton(ctx, button(tr('Odśwież metadane'), () => refreshDiff(ctx), { kind: 'small', iconName: 'rotate-ccw' })),
    mbButton(ctx, button(tr('Sprawdź kompletność'), () => completeness(ctx), { kind: 'small', iconName: 'list-ordered' })),
    again,
    button(tr('Usuń z archiwum'), () => removeFromArchive(ctx), { kind: 'small ghost', iconName: 'trash-2' }));
}

// ---------------------------------------------------------------- tracks and player
function trackLabel(t) {
  const num = t.track ? `${t.disc && t.disc > 1 ? `${t.disc}-` : ''}${t.track}. ` : '';
  return `${num}${t.title || t.file}`;
}

function play(ctx, t) {
  const src = ui.safeUrl(t.audio_url);
  if (!src) return;
  ctx.playerBox.hidden = false;
  ctx.playing = t.id;
  ctx.player.src = src;
  ctx.nowPlaying.textContent = trackLabel(t);
  for (const row of ctx.body.querySelectorAll('.lib-track')) row.classList.toggle('playing', row.dataset.id === String(t.id));
  ctx.player.play().catch(() => { /* autoplay blocked: the controls stay */ });
}

function trackList(ctx) {
  const { album } = ctx;
  const formats = album.formats || [];
  const list = el('ol', { class: 'lib-tracks' });
  const draw = () => {
    const tracks = (album.tracks || []).filter((t) => !ctx.format || formats.length < 2 || t.format === ctx.format);
    list.replaceChildren(...tracks.map((t) => {
      const row = el('li', { class: `lib-track${t.exists ? '' : ' missing'}${ctx.playing === t.id ? ' playing' : ''}` },
        button('', () => play(ctx, t), { kind: 'ghost icon-only', iconName: 'volume-2', title: tr('Odsłuchaj: {file}', { file: t.title || t.file }) }),
        el('span', { class: 'lib-track-main' },
          el('span', { class: 'lib-track-title', text: trackLabel(t) }),
          t.artist && t.artist !== album.album_artist ? el('span', { class: 'small muted', text: t.artist }) : null,
          t.exists ? null : el('span', { class: 'small lib-job-err', text: tr('Pliku nie ma na dysku.') })),
        el('span', { class: 'small faint lib-track-time', text: clock(t.duration_s) }));
      row.dataset.id = String(t.id);
      row.querySelector('button').disabled = !t.exists;
      return row;
    }));
  };
  ctx.player.addEventListener('ended', () => {
    const tracks = (album.tracks || []).filter((t) => t.exists && t.format === (ctx.format || t.format));
    const i = tracks.findIndex((t) => t.id === ctx.playing);
    if (i >= 0 && tracks[i + 1]) play(ctx, tracks[i + 1]);
  });
  draw();
  const head = el('div', { class: 'lib-tracks-head' }, el('h3', { text: tr('Utwory') }),
    formats.length > 1 ? ui.buttonRow(formats.map((f) => ({ value: f, label: f.toUpperCase() })), ctx.format,
      (f) => { ctx.format = f; draw(); }, { label: 'Format' }).el : null);
  return el('section', { class: 'lib-tracks-box' }, head, list);
}

// ---------------------------------------------------------------- actions
function changeCover(ctx) {
  const { album } = ctx;
  openCoverPicker({
    artist: album.album_artist || '',
    album: album.album || '',
    mbReleaseId: album.mb_release_id || null,
    onChoose: async (coverId) => {
      try {
        const next = await api.post(`/library/${album.id}/cover`, { cover_id: coverId });
        ctx.update(next);
        if (next.errors && next.errors.length) ui.toast(tr('Okładka zmieniona, ale nie we wszystkich plikach ({n}).', { n: next.errors.length }), { kind: 'error' });
        else ui.toast(tr('Okładka zmieniona.'), { kind: 'ok', timeout: 3000 });
      } catch (err) {
        ui.toast(api.errorMessage(err, tr('Nie udało się zmienić okładki.')), { kind: 'error' });
        throw err;
      }
    },
  });
}

function moveForm(ctx) {
  const { album } = ctx;
  const input = el('input', { class: 'input', attrs: { type: 'text', 'aria-label': tr('Nowy folder albumu'), spellcheck: 'false' } });
  input.value = album.folder || '';
  const hints = el('div', { class: 'lib-hints' });
  let root = album.root;
  const roots = state.roots.length > 1 ? ui.buttonRow(state.roots.map((r) => ({
    value: r.path, label: r.role === 'library' ? tr('Biblioteka') : r.path.split('/').filter(Boolean).pop() || r.path, hint: r.path,
  })), root, (v) => { root = v; }, { label: tr('Folder docelowy') }).el : null;
  let timer = null;
  let seq = 0;
  const loadHints = async () => {
    const q = input.value.trim();
    const mine = ++seq;
    if (q.length < 2) { hints.replaceChildren(); return; }
    let data;
    try {
      data = await api.get(`/library/folders?q=${encodeURIComponent(q)}`);
    } catch {
      return;
    }
    if (mine !== seq) return;
    hints.replaceChildren(...(data.items || []).slice(0, 8).map((h) => el('button', {
      class: `lib-hint${h.kind === 'artist' ? ' artist' : ''}`,
      text: h.path,
      attrs: { type: 'button', title: h.kind === 'artist' ? tr('Pisownia wykonawcy z biblioteki') : tr('Istniejący folder') },
      on: { click: () => { input.value = h.path; input.focus(); loadHints(); } },
    })));
  };
  input.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(loadHints, 250); });
  const go = button(tr('Przenieś'), async () => {
    const folder = input.value.trim().replace(/^\/+|\/+$/g, '');
    if (!folder) return;
    go.disabled = true;
    const next = await act(api.post(`/library/${album.id}/move`, { folder, target_root: root || null }), tr('Nie udało się przenieść albumu.'));
    go.disabled = false;
    if (next) {
      ctx.update(next);
      ui.toast(tr('Album przeniesiony.'), { kind: 'ok', timeout: 3000 });
    }
  }, { kind: 'primary small', iconName: 'folder' });
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); go.click(); } });
  ctx.showPanel(tr('Zmień folder'),
    el('p', { class: 'muted small', text: tr('Ścieżka względem folderu biblioteki, np. Wykonawca/Album. Aplikacja przeniesie pliki we wszystkich formatach i cover.jpg.') }),
    roots, input, hints, el('div', { class: 'lib-panel-foot' }, go));
  input.focus();
  loadHints();
}

function change(c) {
  return el('li', { class: 'lib-diff' },
    el('span', { class: 'muted', text: `${c.label}: ` }),
    el('span', { class: 'lib-old', text: c.old === null || c.old === undefined || c.old === '' ? '—' : String(c.old) }),
    el('span', { class: 'faint', text: ' → ' }),
    el('span', { class: 'lib-new', text: c.new === null || c.new === undefined || c.new === '' ? '—' : String(c.new) }));
}

// ---------------------------------------------------------------- MusicBrainz requests
// "Odśwież metadane" and "Sprawdź kompletność" ask MusicBrainz, which can take 18 s and more
// when it is overloaded (503, the server retries). One such request per album card at a time:
// both buttons stay disabled until it settles, also across card re-renders (state on the modal).
const SLOW_MB_MS = 5000;
const SLOW_MB_TEXT = tr('MusicBrainz odpowiada wolno, czekam…');

function mbButton(ctx, btn) {
  btn.classList.add('lib-mb-action');
  btn.disabled = Boolean(ctx.m.mbBusy);
  return btn;
}

function setMbBusy(ctx, busy) {
  ctx.m.mbBusy = busy;
  for (const b of ctx.m.el.querySelectorAll('.lib-mb-action')) b.disabled = busy;
}

// Shows the spinner, posts and returns {data} or {error}; null when the user closed the panel,
// opened another one or closed the card meanwhile, so a late answer never replaces it.
async function mbRequest(ctx, heading, waitText, url) {
  if (ctx.m.mbBusy) return null;
  const label = el('span', { text: waitText });
  const token = ctx.showPanel(heading, el('p', { class: 'muted lib-wait' }, icon('loader', 'icon spin'), label));
  ctx.panelTimer = setTimeout(() => { label.textContent = SLOW_MB_TEXT; }, SLOW_MB_MS);
  const timer = ctx.panelTimer;
  const stopTimer = () => clearTimeout(timer);
  ctx.m.el.addEventListener('close', stopTimer, { once: true });
  setMbBusy(ctx, true);
  let result;
  try {
    result = { data: await api.post(url) };
  } catch (err) {
    result = { error: err };
  } finally {
    stopTimer();
    ctx.m.el.removeEventListener('close', stopTimer);
    setMbBusy(ctx, false);
  }
  const current = ctx.panelToken === token && ctx.panel.isConnected && ctx.m.el.isConnected;
  return current ? result : { ...result, stale: true };
}

async function refreshDiff(ctx) {
  const { album } = ctx;
  const res = await mbRequest(ctx, tr('Odśwież metadane'), tr('Pobieram dane z MusicBrainz…'), `/library/${album.id}/refresh`);
  if (!res || res.stale) return;
  if (res.error) {
    ctx.showPanel(tr('Odśwież metadane'), el('p', { class: 'lib-error', text: api.errorMessage(res.error, tr('Nie udało się pobrać danych z MusicBrainz.')) }));
    return;
  }
  const diff = res.data;
  const rel = diff.release || {};
  const source = el('p', { class: 'muted small', text: tr('Wydanie w MusicBrainz: {release}', { release: [rel.album_artist, rel.album, rel.release_year].filter(Boolean).join(' · ') }) });
  const changed = (diff.tracks || []).filter((t) => (t.changes || []).length || t.renamed);
  const unmatched = diff.unmatched || [];
  if (!diff.has_changes) {
    ctx.showPanel(tr('Odśwież metadane'), source, el('p', { text: tr('Tagi i nazwy plików zgadzają się z MusicBrainz.') }),
      unmatched.length ? el('p', { class: 'small muted', text: tr('Bez odpowiednika w wydaniu: {titles}', { titles: unmatched.map((u) => u.title).join(', ') }) }) : null);
    return;
  }
  const apply = button(tr('Zastosuj zmiany'), async () => {
    apply.disabled = true;
    const next = await act(api.post(`/library/${album.id}/refresh/apply`), tr('Nie udało się zapisać zmian.'));
    apply.disabled = false;
    if (!next) return;
    ctx.update(next);
    const errors = next.errors || [];
    ui.toast(errors.length ? tr('Zapisano, ale z błędami: {n}.', { n: errors.length }) : tr('Tagi i nazwy plików poprawione.'), { kind: errors.length ? 'error' : 'ok' });
  }, { kind: 'primary small', iconName: 'check' });
  ctx.showPanel(tr('Odśwież metadane'), source,
    (diff.album || []).length ? el('ul', { class: 'lib-diffs' }, diff.album.map(change)) : null,
    changed.length ? el('ul', { class: 'lib-diffs' }, changed.map((t) => el('li', { class: 'lib-diff-track' },
      el('span', { class: 'small', text: t.renamed ? t.old_name : t.new_name }),
      t.renamed ? el('span', { class: 'small lib-new', text: `→ ${t.new_name}` }) : null,
      (t.changes || []).length ? el('ul', { class: 'lib-diffs' }, t.changes.map(change)) : null))) : null,
    unmatched.length ? el('p', { class: 'small muted', text: tr('Bez odpowiednika w wydaniu (bez zmian): {titles}', { titles: unmatched.map((u) => u.title).join(', ') }) }) : null,
    el('p', { class: 'faint small', text: tr('Muzyka nie będzie pobierana ponownie; zmienią się tylko tagi i nazwy plików.') }),
    el('div', { class: 'lib-panel-foot' }, apply));
}

async function completeness(ctx) {
  const { album } = ctx;
  const res = await mbRequest(ctx, tr('Sprawdź kompletność'), tr('Porównuję z wydaniem w MusicBrainz…'), `/library/${album.id}/completeness`);
  if (!res) return;
  // The check may change the album's review flags, so the tile follows even if the panel moved on.
  if (res.data) refreshAlbum(ctx);
  if (res.stale) return;
  if (res.error) {
    ctx.showPanel(tr('Sprawdź kompletność'), el('p', { class: 'lib-error', text: api.errorMessage(res.error, tr('Nie udało się sprawdzić kompletności.')) }));
    return;
  }
  const info = res.data;
  const missing = info.missing || [];
  if (!missing.length) {
    ctx.showPanel(tr('Sprawdź kompletność'), el('p', { text: tr('Album jest kompletny: {present} z {total} utworów.', { present: info.present, total: info.total }) }));
    return;
  }
  const multi = (album.formats || []).length > 1;
  const fetch = info.can_fetch_missing && album.source_url
    ? button(tr('Dobierz brakujące'), () => fetchMissing(ctx, fetch), { kind: 'primary small', iconName: 'download' }) : null;
  ctx.showPanel(tr('Sprawdź kompletność'),
    el('p', { text: tr('Masz {present} z {total} utworów. Brakuje:', { present: info.present, total: info.total }) }),
    el('ul', { class: 'lib-missing' }, missing.map((t) => el('li', {},
      el('span', { text: trackLabel({ disc: t.disc, track: t.track, title: t.title }) }),
      multi ? el('span', { class: 'small faint', text: ` (${formatsLabel(t.formats)})` }) : null,
      el('span', { class: 'small faint lib-track-time', text: clock(t.duration_s) })))),
    fetch ? el('div', { class: 'lib-panel-foot' }, fetch)
      : el('p', { class: 'faint small', text: tr('Nie wiadomo, skąd pobrano ten album: dodaj go przez „Wklej link” na górze ekranu.') }));
}

// The server builds the preview with only the missing tracks selected; the download screen
// opens it by id (#/download?preview=<id>, download.js) and leaves the start to the user.
async function fetchMissing(ctx, btn) {
  btn.disabled = true;
  const label = btn.querySelector('span');
  if (label) label.textContent = tr('Szukam brakujących…');
  let res;
  try {
    res = await api.post(`/library/${ctx.album.id}/completeness`, { fetch_missing: true });
  } catch (err) {
    ui.toast(api.errorMessage(err, tr('Nie udało się przygotować podglądu.')), { kind: 'error' });
    btn.disabled = false;
    if (label) label.textContent = tr('Dobierz brakujące');
    return;
  }
  ctx.m.close();
  location.hash = `#/download?preview=${encodeURIComponent(res.preview_id)}`;
  if (res.selected) {
    const n = res.selected;
    const what = counted(n, 'brakujący utwór', 'brakujące utwory', 'brakujących utworów');
    ui.toast(tr('Zaznaczono {what}. Sprawdź i kliknij „Pobierz”.', { what }), { kind: 'ok', timeout: 8000 });
  } else {
    ui.toast(tr('Nie udało się dopasować brakujących utworów: zaznacz je ręcznie i kliknij „Pobierz”.'), { timeout: 10000 });
  }
}

async function refreshAlbum(ctx) {
  try {
    const next = await api.get(`/library/${ctx.album.id}`);
    updateTile(next);
    ctx.album.needs_review = next.needs_review;
    ctx.album.review_reasons = next.review_reasons;
    refreshStatus();
  } catch { /* the tile stays as it was */ }
}

function removeFromArchive(ctx) {
  const { album } = ctx;
  ui.modal({
    title: tr('Usunąć z archiwum?'),
    content: el('p', { text: tr('Pliki zostają na dysku. Aplikacja zapomni tylko, że pobrała te utwory, więc przy następnym pobraniu tego albumu ściągnie je od nowa.') }),
    actions: [
      {
        label: tr('Usuń z archiwum'),
        kind: 'primary',
        onClick: () => {
          act(api.del(`/library/${album.id}/archive`), tr('Nie udało się usunąć z archiwum.')).then((r) => {
            if (r) ui.toast(r.removed ? tr('Usunięto z archiwum: {removed}.', { removed: r.removed }) : tr('Tego albumu nie było w archiwum.'), { kind: 'ok', timeout: 3000 });
          });
        },
      },
      { label: tr('Anuluj'), onClick: () => {} },
    ],
  });
}

// ---------------------------------------------------------------- status, scan
function setLibraryStatus(page) {
  if (!els || !page) return;
  if (page.review_count !== undefined) {
    const n = Number(page.review_count) || 0;
    els.reviewBtn.textContent = n ? tr('Do sprawdzenia ({n})', { n }) : tr('Do sprawdzenia');
  }
  const scan = page.scan;
  const running = scan && scan.state === 'running';
  els.scanBtn.disabled = !!running;
  els.scan.hidden = !running;
  if (running) els.scanText.textContent = tr('Czytam pliki w bibliotece… ({n})', { n: scan.files || 0 });
  if (running && !scanTimer) scanTimer = setTimeout(pollScan, SCAN_POLL_MS);
}

async function refreshStatus() {
  try {
    setLibraryStatus(await api.get('/library?limit=1'));
  } catch { /* status line stays */ }
}

async function pollScan() {
  scanTimer = null;
  let page;
  try {
    page = await api.get('/library?limit=1');
  } catch {
    scanTimer = setTimeout(pollScan, SCAN_POLL_MS * 2);
    return;
  }
  setLibraryStatus(page);
  const scan = page.scan;
  if (scan && scan.state !== 'running') {
    if (scan.state === 'done') {
      ui.toast([tr('Skan zakończony: nowe lub zmienione pliki {added}, usunięte {removed}.', { added: scan.added || 0, removed: scan.removed || 0 }),
        scan.unreadable ? tr('Nieczytelne: {unreadable}.', { unreadable: scan.unreadable }) : null].filter(Boolean).join(' '), { kind: 'ok' });
    } else if (scan.state === 'error') ui.toast(tr('Skan przerwany: {error}.', { error: scan.error || tr('błąd') }), { kind: 'error' });
    if (state.view === 'albums') showList();
  }
}

async function startScan() {
  const s = await act(api.post('/library/scan', {}), tr('Nie udało się uruchomić skanu.'));
  if (s) setLibraryStatus({ scan: s });
  refreshStatus();
}

// ---------------------------------------------------------------- screen
function showList() {
  els.listBox.replaceChildren((state.view === 'albums' ? albumsList() : historyList()).el);
  els.search.placeholder = state.view === 'albums' ? tr('Szukaj wykonawcy, albumu lub folderu') : tr('Szukaj w historii pobrań');
  els.filters.hidden = state.view !== 'albums';
}

async function loadSystem() {
  try {
    const st = await api.get('/system/status');
    state.mode = st.mode || null;
    state.roots = (st.folders || []).filter((f) => f && f.path && (f.role === 'library' || f.role === 'extra') && f.exists !== false && f.writable !== false);
  } catch { /* defaults: "Otwórz folder" falls back to copying on 409 */ }
}

function render(root) {
  ui.loadCss('library');
  const search = el('input', { class: 'input lib-search', attrs: { type: 'search', 'aria-label': tr('Szukaj'), spellcheck: 'false' } });
  search.addEventListener('input', () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      const q = search.value.trim();
      if (q === state.q) return;
      state.q = q;
      showList();
    }, 300);
  });
  const viewRow = ui.buttonRow([
    { value: 'albums', label: tr('Albumy') },
    { value: 'history', label: tr('Historia pobrań') },
  ], state.view, (v) => { state.view = v; showList(); }, { label: tr('Widok') });
  const filterRow = ui.buttonRow([
    { value: 'all', label: tr('Wszystkie') },
    { value: 'review', label: tr('Do sprawdzenia') },
  ], 'all', (v) => { state.review = v === 'review'; showList(); }, { label: tr('Filtr') });
  const scanBtn = button(tr('Skanuj'), startScan, { kind: 'small ghost', iconName: 'rotate-ccw', title: tr('Wczytaj nowe i usunięte pliki z folderów biblioteki') });
  els = {
    search,
    scanBtn,
    filters: el('div', { class: 'lib-filters' }, filterRow.el, scanBtn),
    reviewBtn: filterRow.el.querySelector('[data-value="review"]'),
    scanText: el('span', {}),
    listBox: el('div', { class: 'lib-list' }),
  };
  els.scan = el('p', { class: 'muted small lib-scan' }, icon('loader', 'icon spin'), els.scanText);
  els.scan.hidden = true;
  root.append(
    el('header', { class: 'lib-top' }, el('h1', { text: tr('Biblioteka') }), viewRow.el),
    el('div', { class: 'lib-bar' }, search, els.filters),
    els.scan,
    els.listBox);
  showList();
  loadSystem();
}

// Windows opened here (album card, cover picker, confirmations) are modal, so any open dialog
// belongs to the Library; a hash change (link, "Back") must not leave them over another screen.
let shown = false;
window.addEventListener('hashchange', () => {
  if (!shown || location.hash.replace(/^#\/?/, '').split(/[/?]/)[0] === 'library') return;
  shown = false;
  for (const dialog of document.querySelectorAll('dialog[open]')) {
    for (const audio of dialog.querySelectorAll('audio')) audio.pause();
    dialog.close();
    dialog.remove();
  }
});

// == fix/queue: album link ==
// #/library/album/<id> (from the queue and the "Pobrano album" toast) opens that album's card.
// app.js routes by the part before the first '/', so "#/library?album=<id>" would not reach here.
const ALBUM_ROUTE = /^#\/?library\/album\/(\d+)$/;

function openFromHash() {
  const m = location.hash.match(ALBUM_ROUTE);
  if (!m) return;
  // Drop the id (no hashchange event), so a reload does not reopen the card.
  history.replaceState(null, '', '#/library');
  openAlbum(Number(m[1]));
}

// The screen is rendered once and kept, so the grid (and history) would keep the albums from the
// first visit: rebuild it on every later visit, and while it is shown, whenever a job ends
// (fewer running jobs on the "queue" topic) and the list is scrolled near the top, because a finished job adds or
// extends an album.
let justRendered = false;
let lastActive = null;
let reloadTimer = null;

api.subscribe('queue', (type, data) => {
  if (type !== 'queue.changed' || !data) return;
  const active = Number(data.active) || 0;
  const ended = lastActive !== null && active < lastActive;
  lastActive = active;
  if (!ended || !shown || !els) return;
  clearTimeout(reloadTimer);
  // Only near the top, where new albums appear: a rebuild resets the list, so it must not yank a user scrolled down.
  reloadTimer = setTimeout(() => { if (shown && window.scrollY < 200) showList(); }, 300);
});

ui.registerScreen('library', {
  render: (root) => { justRendered = true; render(root); },
  onShow: () => {
    shown = true;
    if (els) {
      refreshStatus();
      if (!justRendered) showList();
    }
    justRendered = false;
    openFromHash();
  },
});

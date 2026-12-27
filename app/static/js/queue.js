// Screen "Kolejka" (owner: T16): job cards with live progress (SSE), bulk actions, brake bar.
// Job dict, GET /queue and events: app/jobs.py docstring; SSE envelope: api.js.
import * as api from './api.js';
import * as ui from './ui.js';
import { libraryAlbumHash, openAlbumFolder } from './albumlinks.js';
import { tr } from './i18n.js';

const { el, icon, button } = ui;

const ACTIVE = new Set(['queued', 'downloading', 'processing', 'tagging']);
const STATE_LABELS = {
  queued: tr('w kolejce'), downloading: tr('pobieranie'), processing: tr('przetwarzanie'),
  tagging: tr('tagowanie'), done: tr('gotowe'), error: tr('błąd'), cancelled: tr('anulowane'),
};
const STAGE_LABELS = {
  download: tr('pobieranie'), postprocess: tr('przetwarzanie'), tag: tr('tagowanie'),
  replaygain: 'ReplayGain', move: tr('przenoszenie'),
};
const MAX_PAGES = 10;

const jobs = new Map(); // id -> job dict
const cards = new Map(); // id -> {root, bar, cur, curBar, curLabel}
const progress = new Map(); // id -> last ProgressEvent
const openErrors = new Set(); // ids with the error list expanded
let status = { autostart: true, brake: null };
let els = null;
let brakeTimer = null;
let reloadTimer = null;

// ---------------------------------------------------------------- helpers
async function act(promise, okMessage = null) {
  try {
    const res = await promise;
    if (okMessage) ui.toast(okMessage, { kind: 'ok', timeout: 3000 });
    return res;
  } catch (err) {
    ui.toast(api.errorMessage(err), { kind: 'error' });
    return null;
  }
}

function pct(v) {
  const n = Number(v);
  return Number.isFinite(n) ? Math.max(0, Math.min(100, n)) : 0;
}

function bar(cls = '') {
  const fill = el('span', { class: 'q-fill' });
  return { el: el('span', { class: `q-bar ${cls}`.trim() }, fill), set: (v) => { fill.style.width = `${pct(v)}%`; } };
}

function speed(bps) {
  if (!bps) return '';
  return bps >= 1048576 ? `${(bps / 1048576).toFixed(1)} MB/s` : `${Math.round(bps / 1024)} kB/s`;
}

function clock(seconds) {
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

// ---------------------------------------------------------------- data
async function loadJobs() {
  const items = [];
  let cursor = null;
  for (let page = 0; page < MAX_PAGES; page += 1) {
    const res = await api.get(`/jobs${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ''}`);
    items.push(...(res.items || []));
    cursor = res.next_cursor;
    if (!cursor) break;
  }
  jobs.clear();
  for (const j of items) jobs.set(j.id, j);
  for (const id of [...progress.keys()]) if (!jobs.has(id)) progress.delete(id);
  renderAll();
}

async function load() {
  try {
    const [queue] = await Promise.all([api.get('/queue'), loadJobs()]);
    setStatus(queue);
  } catch (err) {
    els.active.replaceChildren(el('p', { class: 'muted', text: api.errorMessage(err, tr('Nie udało się wczytać kolejki.')) }));
  }
}

function scheduleReload() {
  clearTimeout(reloadTimer);
  reloadTimer = setTimeout(() => loadJobs().catch((err) => console.error(err)), 400);
}

// ---------------------------------------------------------------- status and brake
function setStatus(s) {
  if (!s) return;
  status = { ...status, ...s };
  // No autostart switch in the UI (docs/decyzje.md); "Start" stays for a queue_autostart saved as off.
  els.start.hidden = !!status.autostart;
  setBrake(status.brake);
}

function setBrake(brake) {
  const until = brake && brake.until ? Number(brake.until) : 0;
  clearInterval(brakeTimer);
  if (!until || until * 1000 <= Date.now()) {
    els.brake.classList.add('hidden');
    return;
  }
  const time = el('strong', { class: 'q-brake-time' });
  const tick = () => {
    const left = until - Date.now() / 1000;
    if (left <= 0) {
      clearInterval(brakeTimer);
      els.brake.classList.add('hidden');
      return;
    }
    time.textContent = clock(left);
  };
  els.brake.replaceChildren(
    icon('alert'),
    el('div', { class: 'q-brake-text' },
      el('strong', { text: tr('Kolejka wstrzymana') }),
      el('span', { class: 'muted', text: brake.reason || tr('YouTube ogranicza zapytania.') })),
    el('span', { class: 'muted', text: tr('wznowienie za') }), time,
    button(tr('Wznów teraz'), async () => {
      if (await act(api.post('/queue/resume'))) setBrake(null);
    }, { kind: 'primary' }));
  els.brake.classList.remove('hidden');
  tick();
  brakeTimer = setInterval(tick, 1000);
}

// ---------------------------------------------------------------- cards
function currentTrack(job) {
  const ev = progress.get(job.id);
  const tracks = job.tracks || [];
  if (ev && ev.track_key) {
    const t = tracks.find((x) => x.key === ev.track_key);
    return { title: t ? t.title : '', percent: ev.percent, stage: ev.stage, speed: ev.speed_bps };
  }
  const t = tracks.find((x) => x.state === 'downloading') || null;
  return t ? { title: t.title, percent: t.percent, stage: 'download', speed: null } : null;
}

function updateCurrent(card, job) {
  const cur = ACTIVE.has(job.state) ? currentTrack(job) : null;
  card.cur.hidden = !cur;
  if (!cur) return;
  const stage = STAGE_LABELS[cur.stage] || '';
  card.curLabel.textContent = [cur.title, stage, speed(cur.speed)].filter(Boolean).join(' · ');
  card.curBar.set(cur.percent);
}

function errorList(job) {
  const failed = (job.tracks || []).filter((t) => t.state === 'error');
  if (!failed.length) return null;
  const list = el('ul', { class: 'q-errors' }, failed.map((t) => el('li', {},
    el('span', { text: t.title || t.key }),
    el('span', { class: 'muted small', text: t.error_message || t.error_code || tr('Nieznany błąd.') }))));
  return ui.collapsible(tr('Utwory z błędami: {n}', { n: failed.length }), list, {
    open: openErrors.has(job.id),
    onToggle: (open) => { if (open) openErrors.add(job.id); else openErrors.delete(job.id); },
  });
}

async function showLog(job) {
  const pre = el('pre', { class: 'q-log', text: tr('Wczytywanie…') });
  ui.modal({ title: `Log: ${job.title || job.id}`, content: pre, wide: true });
  try {
    const text = await api.get(`/jobs/${encodeURIComponent(job.id)}/log`);
    pre.textContent = typeof text === 'string' && text ? text : tr('Log jest pusty.');
  } catch (err) {
    pre.textContent = api.errorMessage(err, tr('Nie udało się wczytać logu.'));
  }
}

// A track counts as fetched once its audio is on disk; album-wide tagging and ReplayGain come later.
const FETCHED = new Set(['downloaded', 'tagged', 'done', 'skipped']);

function fetchedCount(job) {
  const tracks = job.tracks || [];
  return tracks.length ? tracks.filter((t) => FETCHED.has(t.state)).length : (job.progress || {}).done || 0;
}

function buildCard(job) {
  const p = job.progress || {};
  const albumBar = bar();
  albumBar.set(p.percent);
  const curBar = bar('thin');
  const curLabel = el('span', { class: 'q-cur-label muted small' });
  const cur = el('div', { class: 'q-cur' }, curLabel, curBar.el);
  const id = encodeURIComponent(job.id);
  const inLibrary = job.state === 'done' && job.album_id != null;
  const actions = el('div', { class: 'q-actions' },
    inLibrary ? el('a', { class: 'btn ghost small q-library', attrs: { href: libraryAlbumHash(job.album_id), title: tr('Pokaż album w Bibliotece') } },
      icon('library'), el('span', { text: tr('W bibliotece') })) : null,
    inLibrary ? button('', () => openAlbumFolder(job.album_id),
      { kind: 'ghost icon-only', iconName: 'folder-open', title: tr('Otwórz folder') }) : null,
    ACTIVE.has(job.state)
      ? button('', () => act(api.post(`/jobs/${id}/cancel`)), { kind: 'icon-only', iconName: 'x', title: tr('Anuluj') }) : null,
    job.state === 'error' || job.state === 'cancelled'
      ? button('', () => act(api.post(`/jobs/${id}/retry`)), { kind: 'icon-only', iconName: 'rotate-ccw', title: tr('Ponów') }) : null,
    button('', () => showLog(job), { kind: 'ghost icon-only', iconName: 'file-text', title: 'Log' }));
  const err = job.error && job.state === 'error'
    ? el('p', { class: 'q-err' }, icon('alert'), el('span', { text: job.error.message_pl || job.error.code })) : null;
  const review = job.needs_review
    ? el('p', { class: 'q-review small', text: tr('Do sprawdzenia: {reasons}', { reasons: (job.review_reasons || []).join(', ') || tr('tak') }) }) : null;
  const root = el('article', { class: `q-card st-${job.state}` },
    job.cover_thumb ? ui.img(job.cover_thumb, '', 'q-cover') : el('div', { class: 'q-cover placeholder' }, icon('music')),
    el('div', { class: 'q-body' },
      el('div', { class: 'q-head' },
        el('div', { class: 'q-title' },
          el('h3', { text: job.title || tr('Bez tytułu') }),
          el('span', { class: 'muted', text: [job.artist, job.format].filter(Boolean).join(' · ') })),
        el('span', { class: `q-state st-${job.state}`, text: STATE_LABELS[job.state] || job.state })),
      el('div', { class: 'q-prog' }, albumBar.el,
        el('span', { class: 'small muted q-count', text: `${fetchedCount(job)} / ${p.total || 0}` })),
      cur, err, review, errorList(job), actions));
  const card = { root, cur, curBar, curLabel };
  updateCurrent(card, job);
  return card;
}

function placeCard(job) {
  const old = cards.get(job.id);
  const card = buildCard(job);
  cards.set(job.id, card);
  const list = ACTIVE.has(job.state) ? els.active : els.finished;
  if (old && old.root.parentNode === list) old.root.replaceWith(card.root);
  else {
    if (old) old.root.remove();
    if (ACTIVE.has(job.state)) list.append(card.root);
    else list.prepend(card.root);
  }
  updateEmpty();
}

function renderAll() {
  for (const card of cards.values()) card.root.remove();
  cards.clear();
  const all = [...jobs.values()].sort((a, b) => (a.created_at || 0) - (b.created_at || 0));
  for (const job of all) placeCard(job);
  updateEmpty();
}

function updateEmpty() {
  const nActive = els.active.childElementCount;
  const nDone = els.finished.childElementCount;
  els.activeEmpty.hidden = nActive > 0;
  els.finishedEmpty.hidden = nDone > 0;
  els.activeCount.textContent = nActive ? String(nActive) : '';
  els.finishedCount.textContent = nDone ? String(nDone) : '';
  const finished = [...jobs.values()];
  els.retryAll.disabled = !finished.some((j) => j.state === 'error');
  els.clearDone.disabled = !finished.some((j) => j.state === 'done');
  els.clearErr.disabled = !finished.some((j) => j.state === 'error');
}

// ---------------------------------------------------------------- events
function onJob(type, data, topic) {
  if (!data) return;
  if (type === 'job.state' && data.id) {
    jobs.set(data.id, data);
    if (!ACTIVE.has(data.state)) progress.delete(data.id);
    placeCard(data);
  } else if (type === 'job.progress') {
    const id = data.job_id || topic.slice(4);
    progress.set(id, data);
    const job = jobs.get(id);
    const card = cards.get(id);
    if (job && card) updateCurrent(card, job);
    else scheduleReload();
  }
}

function onQueue(type, data) {
  if (type === 'queue.changed') {
    setStatus(data);
    scheduleReload(); // a job may have been added or removed elsewhere
  } else if (type === 'system.brake') setBrake(data);
}

async function bulk(promise, message) {
  if ((await act(promise, message)) !== null) scheduleReload();
}

// ---------------------------------------------------------------- screen
function section(title, count, list, empty, tools = null) {
  return el('section', { class: 'q-section' },
    el('div', { class: 'q-section-head' }, el('h2', {}, el('span', { text: title }), count), tools),
    empty, list);
}

function render(root) {
  ui.loadCss('queue');
  els = {
    brake: el('div', { class: 'q-brake hidden', attrs: { role: 'status' } }),
    start: button('Start', () => act(api.post('/queue/start')), { kind: 'primary' }),
    active: el('div', { class: 'q-list' }),
    finished: el('div', { class: 'q-list' }),
    activeCount: el('span', { class: 'q-n' }),
    finishedCount: el('span', { class: 'q-n' }),
    activeEmpty: el('div', { class: 'q-empty faint' }, el('span', { text: tr('Nic się nie pobiera.') }),
      ui.info(tr('Albumy dodasz przez „Wklej link” na górze ekranu.')).el),
    finishedEmpty: el('p', { class: 'faint', text: tr('Brak zakończonych zadań.') }),
    retryAll: button(tr('Ponów'), () => bulk(api.post('/jobs/retry-failed'), tr('Ponowiono nieudane.')),
      { kind: 'small', iconName: 'rotate-ccw', title: tr('Ponów wszystkie nieudane') }),
    clearDone: button(tr('Gotowe'), () => bulk(api.del('/jobs?state=done')),
      { kind: 'small ghost', iconName: 'trash-2', title: tr('Wyczyść gotowe') }),
    clearErr: button(tr('Błędy'), () => bulk(api.del('/jobs?state=error')),
      { kind: 'small ghost', iconName: 'trash-2', title: tr('Wyczyść błędy') }),
  };
  els.start.hidden = true;
  root.append(
    el('header', { class: 'q-top' }, el('h1', { text: tr('Kolejka') }),
      el('div', { class: 'q-controls' }, els.start)),
    els.brake,
    section(tr('W toku'), els.activeCount, els.active, els.activeEmpty),
    section(tr('Gotowe i błędy'), els.finishedCount, els.finished, els.finishedEmpty,
      el('div', { class: 'q-tools' }, els.retryAll, els.clearDone, els.clearErr)));
  api.subscribe('job:*', onJob);
  api.subscribe('queue', onQueue);
  api.subscribe('system', onQueue);
  load();
}

ui.registerScreen('queue', { render, onShow: () => { if (els) scheduleReload(); } });

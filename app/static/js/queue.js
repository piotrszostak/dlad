// Screen "Kolejka" (owner: T16): the album being fetched as a cover that regains its colour (SSE),
// waiting jobs, the brake, finished jobs and the download history.
// Job dict, GET /queue, the "recent" and "history" lists and events: app/jobs.py docstring; SSE envelope: api.js.
import * as api from './api.js';
import * as ui from './ui.js';
import { libraryAlbumHash, openAlbumFolder } from './albumlinks.js';
import { tr, counted, locale } from './i18n.js';

const { el, icon, button } = ui;

const ACTIVE = new Set(['queued', 'downloading', 'processing', 'tagging']);
const STATE_LABELS = {
  queued: tr('w kolejce'), downloading: tr('pobieranie'), processing: tr('przetwarzanie'),
  tagging: tr('tagowanie'), done: tr('gotowe'), error: tr('błąd'), cancelled: tr('anulowane'),
};
const MAX_PAGES = 10;

const jobs = new Map(); // id -> job dict: active and recent ones, the older are only in the history
const cards = new Map(); // active id -> {root, big, update}
const live = new Map(); // id -> {event: last ProgressEvent, percents: Map(track key -> download percent)}
const openDetails = new Set(); // ids with "Szczegóły techniczne" expanded
let els = null;
let brakeTimer = null;
let reloadTimer = null;
let searchTimer = null;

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

function speed(bps) {
  if (!bps) return '';
  const mb = bps >= 1048576;
  const n = mb ? bps / 1048576 : bps / 1024;
  return `${n.toLocaleString(locale, { maximumFractionDigits: mb ? 1 : 0 })} ${mb ? 'MB/s' : 'kB/s'}`;
}

function clock(seconds) {
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

const jobUrl = (job, action) => `/jobs/${encodeURIComponent(job.id)}/${action}`;
const titleOf = (job) => job.title || tr('Bez tytułu');
const failedTracks = (job) => (job.tracks || []).filter((t) => t.state === 'error');
const retryable = (job) => job.state === 'error' || job.state === 'cancelled' || (job.state === 'done' && failedTracks(job).length > 0);

// A track counts as fetched once its audio is on disk; album-wide tagging and ReplayGain come later.
const FETCHED = new Set(['downloaded', 'tagged', 'done', 'skipped']);

function counts(job) {
  const tracks = job.tracks || [];
  const p = job.progress || {};
  const done = tracks.length ? tracks.filter((t) => FETCHED.has(t.state)).length : p.done || 0;
  return { done, total: p.total || tracks.length };
}

export function countText(job) {
  const { done, total } = counts(job);
  return tr('{done} z {total}', { done, total });
}

// How much of a finished job's cover has its colour (progress.percent counts failed tracks as done).
function fetchedPercent(job) {
  const { done, total } = counts(job);
  return job.state === 'done' ? 100 : total ? (100 * done) / total : 0;
}

// The server sends the album's percent only when a track changes state; between that, "job.progress"
// moves the tracks being downloaded (0.9 = weight of a downloaded track, _TRACK_WEIGHT in app/jobs.py).
function activePercent(job) {
  const now = live.get(job.id);
  let percent = (job.progress || {}).percent || 0;
  const tracks = job.tracks || [];
  for (const t of now ? tracks : []) {
    if (!now.percents.has(t.key) || (t.state !== 'queued' && t.state !== 'downloading')) continue;
    percent += (0.9 * Math.max(0, now.percents.get(t.key) - (t.percent || 0))) / tracks.length;
  }
  return Math.min(100, percent);
}

// ---------------------------------------------------------------- data
async function fetchAll(state) {
  const items = [];
  let cursor = null;
  for (let page = 0; page < MAX_PAGES; page += 1) {
    const res = await api.get(`/jobs?state=${state}${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`);
    items.push(...(res.items || []));
    cursor = res.next_cursor;
    if (!cursor) break;
  }
  return items;
}

let loadedOnce = false;

async function loadJobs() {
  const [active, recent] = await Promise.all([fetchAll('active'), fetchAll('recent')]);
  const before = [...jobs.values()].filter((j) => !ACTIVE.has(j.state)).map((j) => j.id);
  jobs.clear();
  for (const job of [...active, ...recent]) jobs.set(job.id, job);
  for (const id of [...live.keys()]) if (!jobs.has(id)) live.delete(id);
  // The first visit builds the history anyway; later only when a finished job left the list above.
  if (!loadedOnce || before.some((id) => !jobs.has(id))) showHistory();
  loadedOnce = true;
  renderActive();
  renderFinished();
}

async function load() {
  try {
    const [queue] = await Promise.all([api.get('/queue'), loadJobs()]);
    setBrake(queue.brake);
  } catch (err) {
    els.idle.replaceChildren(el('p', { class: 'warn-line' }, icon('alert'), el('span', { text: api.errorMessage(err, tr('Nie udało się wczytać kolejki.')) })));
    els.idle.hidden = false;
  }
}

function scheduleReload() {
  clearTimeout(reloadTimer);
  reloadTimer = setTimeout(() => loadJobs().catch((err) => console.error(err)), 400);
}

// ---------------------------------------------------------------- brake
let brakeKey = null;

function setBrake(brake) {
  const until = brake && brake.until ? Number(brake.until) : 0;
  const key = `${until} ${brake && brake.reason}`;
  if (key === brakeKey) return; // the same pause: keep the focus and do not announce it again
  brakeKey = key;
  clearInterval(brakeTimer);
  els.brake.hidden = !until || until * 1000 <= Date.now();
  if (els.brake.hidden) {
    els.brake.replaceChildren();
    return;
  }
  const time = el('span', { class: 'q-clock', attrs: { role: 'timer' } });
  const tick = () => {
    const left = until - Date.now() / 1000;
    if (left <= 0) setBrake(null);
    else time.textContent = clock(left);
  };
  els.brake.replaceChildren(
    el('div', { attrs: { role: 'status' } },
      el('h2', { class: 'warn-line q-brake-title' }, icon('alert'), el('span', { text: tr('Kolejka wstrzymana') })),
      el('p', { text: `${brake.reason || tr('YouTube ogranicza zapytania.')} ${tr('Wznowię sam, nic nie przepadnie.')}` })),
    el('div', { class: 'q-brake-foot' },
      el('div', {}, el('span', { class: 'small muted', text: tr('Wznowienie za') }), time),
      button(tr('Wznów teraz'), async () => {
        if (await act(api.post('/queue/resume'))) setBrake(null);
      }, { kind: 'primary q-big' })));
  tick();
  brakeTimer = setInterval(tick, 1000);
}

// ---------------------------------------------------------------- active jobs
function doingText(job) {
  if (job.state === 'queued') return tr('czeka w kolejce');
  const event = (live.get(job.id) || {}).event;
  const track = (job.tracks || []).find((t) => (event && event.track_key ? t.key === event.track_key : t.state === 'downloading'));
  const title = track ? track.title : '';
  switch (event ? event.stage : 'download') {
    case 'replaygain': return tr('wyrównuję głośność');
    case 'move': return tr('przenoszę do biblioteki');
    case 'tag': return title ? tr('zapisuję tagi: {title}', { title }) : tr('zapisuję tagi');
    case 'postprocess': return title ? tr('kończę {title}', { title }) : STATE_LABELS[job.state];
    default: return title && job.state === 'downloading' ? tr('pobieram {title}', { title }) : STATE_LABELS[job.state];
  }
}

// One element for the whole wait, so the colour can rise and the focus stays on "Anuluj".
function activeCard(first, big) {
  const cover = ui.risingCover();
  const title = el('h2', { class: 'q-name' });
  const sub = el('p', { class: 'muted q-sub' });
  const count = el('strong', { class: 'q-count' });
  const doing = el('span');
  const rate = el('p', { class: 'muted q-rate' });
  const cancel = button(tr('Anuluj'), () => act(api.post(jobUrl(first, 'cancel'))), { kind: big ? 'outline q-big' : 'link' });
  const root = el('article', { class: big ? 'q-now' : 'q-row' }, cover.el,
    el('div', { class: 'q-body' }, title,
      el('div', { class: 'q-now-foot' }, el('div', { class: 'q-now-text' }, sub, el('p', {}, count, ', ', doing), rate), cancel)));
  function update(job) {
    cover.show(job.cover_thumb, big);
    cover.progress(activePercent(job));
    title.textContent = titleOf(job);
    cancel.setAttribute('aria-label', tr('Anuluj: {title}', { title: titleOf(job) }));
    sub.textContent = [job.artist, job.format].filter(Boolean).join(', ');
    count.textContent = countText(job);
    doing.textContent = doingText(job);
    const event = (live.get(job.id) || {}).event;
    rate.textContent = (job.state !== 'queued' && event && speed(event.speed_bps)) || '\u00a0'; // keeps its line, so nothing jumps
    rate.hidden = !big && job.state === 'queued';
  }
  return { root, big, update };
}

function renderActive() {
  const active = [...jobs.values()].filter((j) => ACTIVE.has(j.state)).sort((a, b) => (a.created_at || 0) - (b.created_at || 0));
  const now = active.find((j) => j.state !== 'queued') || active[0] || null;
  for (const [id, card] of cards) {
    if (active.some((j) => j.id === id) && card.big === (id === now.id)) continue;
    card.root.remove();
    cards.delete(id);
  }
  for (const job of active) {
    if (!cards.has(job.id)) cards.set(job.id, activeCard(job, job === now));
    cards.get(job.id).update(job);
  }
  if (now && !cards.get(now.id).root.isConnected) els.now.replaceChildren(cards.get(now.id).root);
  // Only nodes out of place move: moving an element drops the focus inside it.
  active.filter((j) => j !== now).forEach((job, i) => {
    const node = cards.get(job.id).root;
    if (els.waiting.children[i] !== node) els.waiting.insertBefore(node, els.waiting.children[i] || null);
  });
  els.now.hidden = !now;
  els.waitingBox.hidden = active.length < 2;
  els.idle.hidden = !!now;
  if (!now) {
    els.idle.replaceChildren(el('p', { class: 'muted', text: tr('Nic się nie pobiera.') }),
      el('a', { class: 'btn outline q-big', attrs: { href: '#/download' } }, icon('plus'), el('span', { text: tr('Wklej link') })));
  }
}

// ---------------------------------------------------------------- finished jobs
function retryButton(job, kind, after = null) {
  const retry = button(tr('Ponów'), async () => {
    retry.disabled = true;
    if (await act(api.post(jobUrl(job, 'retry')), tr('Ponowiono pobieranie.')) === null) retry.disabled = false;
    else if (after) after();
  }, { kind, iconName: 'rotate-ccw', title: tr('Pobierz ponownie nieudane utwory') });
  retry.setAttribute('aria-label', tr('Ponów: {title}', { title: titleOf(job) }));
  return retry;
}

// Failed tracks under their reason (often one for all), then the log.
function technical(job) {
  const reasons = new Map();
  for (const t of failedTracks(job)) {
    const reason = t.error_message || t.error_code || tr('Nieznany błąd.');
    reasons.set(reason, [...(reasons.get(reason) || []), t.title || t.key]);
  }
  const log = el('pre', { class: 'q-log', text: tr('Wczytywanie…'), attrs: { tabindex: '0', 'aria-label': tr('Log zadania') } });
  api.get(jobUrl(job, 'log'))
    .then((text) => { log.textContent = typeof text === 'string' && text ? text : tr('Log jest pusty.'); })
    .catch((err) => { log.textContent = api.errorMessage(err, tr('Nie udało się wczytać logu.')); });
  return el('div', { class: 'q-tech' },
    [...reasons].map(([reason, titles]) => el('div', {}, el('p', { class: 'muted', text: reason }),
      el('ul', { class: 'q-failed' }, titles.map((title) => el('li', { text: title }))))),
    log);
}

function stateLine(job) {
  if (job.state === 'error') {
    return el('p', { class: 'warn-line' }, icon('alert'), el('span', { text: (job.error && (job.error.message_pl || job.error.code)) || tr('Nieznany błąd.') }));
  }
  if (job.state === 'cancelled') return el('p', { class: 'q-done muted', text: tr('Anulowane') });
  return el('p', { class: 'q-done' }, icon('check'), el('span', { text: `${tr('Gotowe')}, ${countText(job)}` }));
}

function finishedCard(job) {
  const cover = ui.risingCover();
  cover.show(job.cover_thumb);
  cover.progress(fetchedPercent(job));
  const failed = failedTracks(job).length;
  const inLibrary = job.state === 'done' && job.album_id != null;
  const details = job.state === 'error' || failed ? ui.collapsible(tr('Szczegóły techniczne'), () => technical(job), {
    open: openDetails.has(job.id),
    onToggle: (open) => { if (open) openDetails.add(job.id); else openDetails.delete(job.id); },
  }) : null;
  return el('article', { class: 'q-item' },
    el('div', { class: 'q-row' }, cover.el, el('div', { class: 'q-body' },
      el('h3', { class: 'q-name', text: titleOf(job) }),
      el('p', { class: 'muted q-sub', text: [job.artist, job.format, job.state === 'done' ? null : countText(job)].filter(Boolean).join(', ') }),
      stateLine(job),
      failed && job.state === 'done' ? el('p', { class: 'warn-line' }, icon('alert'),
        el('span', { text: tr('Nie pobrano: {what}', { what: counted(failed, 'utwór', 'utwory', 'utworów') }) })) : null,
      job.needs_review ? el('p', { class: 'warn-line small' }, icon('alert'),
        el('span', { text: tr('Do sprawdzenia: {reasons}', { reasons: (job.review_reasons || []).join(', ') || tr('tak') }) })) : null,
      el('div', { class: 'q-actions' },
        retryable(job) ? retryButton(job, 'outline q-big') : null,
        inLibrary ? el('a', { class: 'btn link', attrs: { href: libraryAlbumHash(job.album_id) } }, el('span', { text: tr('W bibliotece') })) : null,
        inLibrary ? button(tr('Otwórz folder'), () => openAlbumFolder(job.album_id), { kind: 'link' }) : null))),
    details);
}

let finishedKey = null;

function renderFinished() {
  const finished = [...jobs.values()].filter((j) => !ACTIVE.has(j.state))
    .sort((a, b) => (b.finished_at || b.created_at || 0) - (a.finished_at || a.created_at || 0));
  const key = JSON.stringify(finished);
  if (key === finishedKey) return; // a rebuild would lose the focus and the place in an open log
  finishedKey = key;
  els.finished.replaceChildren(...finished.map(finishedCard));
  els.finishedBox.hidden = !finished.length;
  els.retryAll.hidden = !finished.some((j) => j.state === 'error' || (j.state === 'done' && failedTracks(j).length));
  els.clearDone.hidden = !finished.some((j) => j.state === 'done' || j.state === 'cancelled');
  els.clearErrors.hidden = !finished.some((j) => j.state === 'error');
}

async function bulk(promise, message) {
  if ((await act(promise, message)) !== null) scheduleReload();
}

// ---------------------------------------------------------------- history
function historyRow(job) {
  const cover = ui.risingCover();
  cover.show(job.cover_thumb);
  cover.progress(fetchedPercent(job));
  const date = new Date((job.finished_at || job.created_at) * 1000).toLocaleDateString(locale);
  const row = el('article', { class: 'q-old' }, cover.el,
    el('div', { class: 'q-old-text' },
      el('strong', { text: titleOf(job) }),
      el('span', { class: 'small muted', text: [job.artist, job.format, date, STATE_LABELS[job.state], countText(job)].filter(Boolean).join(', ') }),
      job.state === 'error' && job.error ? el('span', { class: 'small q-old-error', text: job.error.message_pl || job.error.code }) : null),
    retryable(job) ? retryButton(job, 'link', () => row.remove()) : null);
  return row;
}

function showHistory() {
  const q = els.search.value.trim();
  els.clearHistory.hidden = true;
  els.history.replaceChildren(ui.lazyList({
    empty: q ? tr('Nic nie pasuje do wyszukiwania.') : tr('Historia pobrań jest pusta.'),
    fetchPage: async (cursor) => {
      const params = new URLSearchParams({ state: 'history' });
      if (q) params.set('q', q);
      if (cursor) params.set('cursor', cursor);
      const page = await api.get(`/jobs?${params}`);
      // Only with the whole history in view: next to search results it would delete more than they show.
      if (!els.search.value.trim() && !q && page.items.length) els.clearHistory.hidden = false;
      return page;
    },
    renderItem: historyRow,
  }).el);
}

function confirmClearHistory() {
  ui.modal({
    title: tr('Wyczyścić historię?'),
    content: el('p', { text: tr('Znikną wszystkie pobrania z historii razem z ich logami. Muzyka i Biblioteka zostają bez zmian. Tego nie da się cofnąć.') }),
    actions: [
      { label: tr('Anuluj'), onClick: () => {} },
      { label: tr('Wyczyść historię'), kind: 'primary', onClick: () => { act(api.del('/jobs?state=history')).then((res) => { if (res) showHistory(); }); } },
    ],
  });
}

// ---------------------------------------------------------------- events
function onJob(type, data, topic) {
  if (!data) return;
  if (type === 'job.state' && data.id) {
    const old = jobs.get(data.id);
    jobs.set(data.id, data);
    if (!ACTIVE.has(data.state) || data.state === 'queued') live.delete(data.id);
    renderActive();
    if (!ACTIVE.has(data.state) || (old && !ACTIVE.has(old.state))) renderFinished();
  } else if (type === 'job.progress') {
    const id = data.job_id || topic.slice(4);
    const job = jobs.get(id);
    if (!job) { scheduleReload(); return; }
    if (!live.has(id)) live.set(id, { event: null, percents: new Map() });
    const now = live.get(id);
    now.event = data;
    if (data.stage === 'download' && data.track_key && data.percent != null) now.percents.set(data.track_key, data.percent);
    if (cards.has(id)) cards.get(id).update(job);
  }
}

function onQueue(type, data) {
  if (type === 'queue.changed') {
    if (data) setBrake(data.brake);
    scheduleReload(); // a job may have been added or removed elsewhere
  } else if (type === 'system.brake') setBrake(data);
}

// ---------------------------------------------------------------- screen
// "#/queue?history" (link in the Library): the lists above load first, or they would push it away.
async function openHistory() {
  history.replaceState(null, '', '#/queue');
  await loadJobs().catch((err) => console.error(err));
  els.historyBox.scrollIntoView();
}

function render(root) {
  ui.loadCss('queue');
  const linkButton = (label, onClick) => button(label, onClick, { kind: 'link' });
  els = {
    screen: root,
    brake: el('section', { class: 'q-brake', attrs: { 'aria-label': tr('Kolejka wstrzymana') } }),
    idle: el('div', { class: 'q-idle' }),
    now: el('div', { class: 'q-now-box' }),
    waiting: el('div', { class: 'q-list' }),
    finished: el('div', { class: 'q-list' }),
    retryAll: linkButton(tr('Ponów nieudane'), () => bulk(api.post('/jobs/retry-failed'), tr('Ponowiono nieudane.'))),
    clearDone: linkButton(tr('Wyczyść gotowe'), () => bulk(api.del('/jobs?state=done'), tr('Przeniesiono do historii pobrań.'))),
    clearErrors: linkButton(tr('Wyczyść błędy'), () => bulk(api.del('/jobs?state=error'), tr('Przeniesiono do historii pobrań.'))),
    search: el('input', { class: 'q-search', attrs: { type: 'search', placeholder: tr('Szukaj w historii'), 'aria-label': tr('Szukaj w historii'), spellcheck: 'false' } }),
    history: el('div'),
    clearHistory: linkButton(tr('Wyczyść historię'), confirmClearHistory),
  };
  els.search.addEventListener('input', () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(showHistory, 300);
  });
  els.waitingBox = el('section', { class: 'q-section q-waiting' }, el('h2', { text: tr('Następne w kolejce') }), els.waiting);
  els.finishedBox = el('section', { class: 'q-section q-finished' }, el('h2', { text: tr('Gotowe i błędy') }), els.finished,
    el('div', { class: 'q-tools' }, els.retryAll, els.clearDone, els.clearErrors));
  els.historyBox = el('section', { class: 'q-section q-history' },
    el('div', { class: 'q-history-head' }, el('h2', { text: tr('Historia pobrań') }), els.clearHistory),
    el('label', { class: 'q-search-box' }, ui.icon('search'), els.search), els.history);
  for (const node of [els.brake, els.idle, els.now, els.waitingBox, els.finishedBox, els.clearHistory]) node.hidden = true;
  // On phones both columns dissolve and queue.css sets the order.
  root.append(
    el('div', { class: 'q-col q-main' }, el('header', { class: 'q-head' }, el('h1', { text: tr('W drodze do biblioteki') })),
      els.brake, els.idle, els.waitingBox, els.finishedBox),
    el('div', { class: 'q-col q-side' }, els.now, els.historyBox));
  api.subscribe('job:*', onJob);
  api.subscribe('queue', onQueue);
  api.subscribe('system', onQueue);
  load();
}

ui.registerScreen('queue', {
  render,
  onShow: () => {
    if (/\?history$/.test(location.hash)) openHistory();
    else scheduleReload();
  },
});

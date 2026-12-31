// Screen "Biblioteka" (owner: T21), the start screen: a wall of covers with one big in front, search,
// the "Do sprawdzenia" filter and the folder scan. An album opens as a page of its own (album.js).
// API shapes: app/api/library.py and app/library.py docstrings (T20).
import * as api from './api.js';
import * as ui from './ui.js';
import { albumPage, tracksText } from './album.js';
import { onChange as onFolderChange } from './musicfolder.js';
import { libraryAlbumHash } from './albumlinks.js';
import { countText } from './queue.js';
import { tr, counted } from './i18n.js';

const { el, icon, button } = ui;

const PAGE = 40;
const TOP = 8; // newest albums checked when a job ends
const SCAN_POLL_MS = 1000;

const state = {
  q: '',
  review: false,
  scanning: false,
  total: null, // albums matching the search and the filter
  tiles: new Map(), // album id -> tile node
  job: null, // job shown as the big cover
};
let els = null;
let page = null; // albumPage()
let searchTimer = null;
let scanTimer = null;

// The big cover is for looking around; search results and the review list are all the same size.
const calm = () => !state.q && !state.review;

// ---------------------------------------------------------------- wall
function caption(a) {
  return [
    el('span', { class: 'lib-name', text: a.album || a.folder || tr('Bez tytułu') }),
    el('span', { class: 'lib-sub muted', text: [a.album_artist || tr('Nieznany wykonawca'), a.release_year, (a.formats || []).join(' + '), tracksText(a.track_count)].filter(Boolean).join(', ') }),
    ...(a.needs_review ? a.review_reasons : []).map((r) => el('span', { class: 'warn-line lib-reason' }, icon('alert'), el('span', { text: r }))),
  ];
}

function albumLink(a, cls, cover) {
  const node = el('a', { class: cls, attrs: { href: libraryAlbumHash(a.id), title: a.folder || null } }, cover, el('span', { class: 'lib-caption' }, caption(a)));
  state.tiles.set(a.id, node);
  return node;
}

function albumTile(a) {
  if (!a.cover_thumb_url) return albumLink(a, 'lib-tile', el('span', { class: 'lib-img' }, icon('music', 'icon big')));
  const cover = ui.img(a.cover_thumb_url, '', 'lib-img');
  // Phones show every seventh cover at full width (library.css), too big for a thumbnail.
  if (ui.safeUrl(a.cover_full_url)) {
    cover.sizes = '(max-width: 640px) 50vw, 220px';
    cover.srcset = `${a.cover_thumb_url} 300w, ${a.cover_full_url} 1200w`;
  }
  return albumLink(a, 'lib-tile', cover);
}

function leadAlbum(a) {
  const cover = ui.risingCover();
  cover.show(a.cover_thumb_url, a.cover_full_url);
  return albumLink(a, 'lib-lead', cover.el);
}

// The album on its way: the same cover as in the queue, regaining its colour.
let leadJob = null; // {el, update(job)}

function jobLead() {
  const cover = ui.risingCover();
  const name = el('span', { class: 'lib-name' });
  const artist = el('span', { class: 'lib-line' });
  const count = el('strong');
  const now = el('span');
  const line = el('span', { class: 'lib-line muted' });
  const node = el('a', { class: 'lib-lead', attrs: { href: '#/download' } }, cover.el, el('span', { class: 'lib-caption' }, name, artist, line));
  return {
    el: node,
    update(job) {
      cover.show(job.cover_thumb, true);
      cover.progress((job.progress && job.progress.percent) || 0);
      name.textContent = job.title || tr('Bez tytułu');
      artist.textContent = [job.artist, job.format].filter(Boolean).join(', ');
      if (job.state === 'queued') {
        line.textContent = tr('Czeka w kolejce');
        return;
      }
      const track = (job.tracks || []).find((t) => t.state === 'downloading');
      count.textContent = countText(job);
      now.textContent = track ? `, ${tr('teraz {title}', { title: track.title })}` : '';
      line.replaceChildren(`${tr('W drodze')}, `, count, now);
    },
  };
}

function showLead(job, album) {
  state.job = job;
  leadJob = job ? jobLead() : null;
  if (job) leadJob.update(job);
  els.lead.replaceChildren(...[job ? leadJob.el : album ? leadAlbum(album) : null].filter(Boolean));
  els.lead.hidden = !els.lead.childElementCount;
}

async function activeJob() {
  try {
    const { items } = await api.get('/jobs?state=active');
    return items.find((j) => j.state !== 'queued') || items[0] || null;
  } catch (err) {
    console.warn('library cover', err); // the newest album takes the place
    return null;
  }
}

function emptyText() {
  if (els.lead.childElementCount) return '';
  if (state.q) return tr('Nic nie pasuje do wyszukiwania.');
  if (state.review) return tr('Nic nie czeka na sprawdzenie.');
  if (state.scanning) return tr('Czytam foldery, albumy zaraz się pojawią.');
  return tr('Biblioteka jest pusta. Wklej link na ekranie „Pobieranie”, a pobrane albumy pojawią się tutaj.');
}

let list = null; // the shown lazyList; {ready} once its first page is in

function showList() {
  state.tiles.clear();
  const { q, review } = state;
  const mine = { ready: false };
  list = mine;
  els.wall.classList.toggle('calm', calm());
  if (!calm()) showLead(null, null);
  mine.el = ui.lazyList({
    cls: 'lib-grid',
    empty: emptyText,
    fetchPage: async (cursor) => {
      const params = new URLSearchParams({ limit: String(PAGE) });
      if (q) params.set('q', q);
      if (review) params.set('filter', 'review');
      if (cursor) params.set('cursor', cursor);
      const [data, job] = await Promise.all([api.get(`/library?${params}`), !cursor && !q && !review ? activeJob() : null]);
      if (list !== mine) return { items: [] }; // a newer list took over
      state.total = data.total;
      setLibraryStatus(data);
      if (cursor || q || review) return data;
      const [newest, ...rest] = data.items;
      showLead(job, newest);
      mine.ready = true;
      return job ? data : { ...data, items: rest };
    },
    renderItem: albumTile,
  }).el;
  els.listBox.replaceChildren(mine.el);
}

// The newest albums move to the front; the rest of the wall stays, so nobody loses their place.
async function refreshTop() {
  const mine = list;
  if (!calm() || !mine.ready) return;
  try {
    const [data, job] = await Promise.all([api.get(`/library?limit=${TOP}`), activeJob()]);
    if (list !== mine) return;
    if (!state.tiles.size) {
      showList(); // the first album replaces the "empty" text too
      return;
    }
    state.total = data.total;
    setLibraryStatus(data);
    for (const a of data.items) {
      if (state.tiles.has(a.id)) state.tiles.get(a.id).remove();
    }
    showLead(job, data.items[0]);
    mine.el.querySelector('.lib-grid').prepend(...(job ? data.items : data.items.slice(1)).map(albumTile));
  } catch (err) {
    console.warn('library refresh', err); // the next visit reads it all again
  }
}

function updateTile(a) {
  const old = state.tiles.get(a.id);
  if (old && old.isConnected) old.replaceWith(old.classList.contains('lib-lead') ? leadAlbum(a) : albumTile(a));
  refreshStatus();
}

// ---------------------------------------------------------------- status, scan
function setLibraryStatus(data) {
  const n = Number(data.review_count) || 0;
  els.review.hidden = !n && !state.review;
  els.review.setAttribute('aria-pressed', String(state.review));
  els.review.replaceChildren(icon(state.review ? 'x' : 'alert'), el('span', { text: tr('Do sprawdzenia: {n}', { n }) }));
  // An empty library has nothing to count.
  els.title.textContent = state.total || !calm() ? counted(state.total || 0, 'album', 'albumy', 'albumów') : tr('Biblioteka');
  setScan(data.scan);
}

function setScan(scan) {
  state.scanning = Boolean(scan && scan.state === 'running');
  els.scan.hidden = !state.scanning;
  els.scanBtn.replaceChildren(icon(state.scanning ? 'x' : 'scan-line'), el('span', { text: state.scanning ? tr('Zatrzymaj skanowanie') : tr('Skanuj foldery') }));
  if (!state.scanning) return;
  const { done, total } = scan.progress || { done: 0, total: 0 };
  els.scanText.textContent = total ? tr('Czytam foldery: {done} z {total} plików', { done, total }) : tr('Szukam plików w folderach…');
  els.scanBar.style.width = `${total ? (100 * done) / total : 0}%`;
  if (!scanTimer) scanTimer = setTimeout(pollScan, SCAN_POLL_MS);
}

async function refreshStatus() {
  try {
    setLibraryStatus(await api.get('/library?limit=1'));
  } catch { /* the numbers stay as they were */ }
}

async function pollScan() {
  let data;
  try {
    data = await api.get('/library?limit=1');
  } catch {
    scanTimer = setTimeout(pollScan, SCAN_POLL_MS * 3);
    return;
  }
  scanTimer = null;
  setLibraryStatus(data);
  const { scan } = data;
  if (!scan || scan.state === 'running') return;
  if (scan.state === 'error') ui.toast(tr('Skan przerwany: {error}.', { error: scan.error || tr('błąd') }), { kind: 'error' });
  else {
    const counts = { added: scan.added || 0, removed: scan.removed || 0 };
    ui.toast([scan.state === 'cancelled' ? tr('Skan zatrzymany: nowe lub zmienione pliki {added}, usunięte {removed}.', counts)
      : tr('Skan zakończony: nowe lub zmienione pliki {added}, usunięte {removed}.', counts),
    scan.unreadable ? tr('Nieczytelne: {unreadable}.', { unreadable: scan.unreadable }) : null].filter(Boolean).join(' '), { kind: 'ok' });
  }
  showList();
}

async function toggleScan() {
  els.scanBtn.disabled = true;
  try {
    if (state.scanning) await api.del('/library/scan');
    else {
      await api.post('/library/scan', {});
      await pollScan(); // a small scan may be over already, and its result still has to show
    }
  } catch (err) {
    ui.toast(api.errorMessage(err, tr('Nie udało się uruchomić skanu.')), { kind: 'error' });
  } finally {
    els.scanBtn.disabled = false;
  }
}

// ---------------------------------------------------------------- screen
function render(root) {
  ui.loadCss('library');
  const search = el('input', { class: 'lib-search', attrs: { type: 'search', placeholder: tr('Wykonawca, album, folder'), 'aria-label': tr('Szukaj wykonawcy, albumu lub folderu'), spellcheck: 'false' } });
  search.addEventListener('input', () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      const q = search.value.trim();
      if (q === state.q) return;
      state.q = q;
      showList();
    }, 300);
  });
  els = {
    title: el('h1', { text: tr('Biblioteka') }),
    review: button('', () => { state.review = !state.review; showList(); }, { kind: 'lib-filter' }),
    scanBtn: button('', toggleScan, { kind: 'link', title: tr('Wczytaj nowe i usunięte pliki z folderów biblioteki') }),
    scanText: el('span'),
    scanBar: el('span', { class: 'lib-scan-bar' }),
    lead: el('div', { class: 'lib-lead-box' }),
    listBox: el('div', { class: 'lib-list' }),
  };
  els.scanBtn.removeAttribute('aria-label'); // it has words, set in setScan()
  els.review.hidden = true;
  els.scan = el('div', { class: 'lib-scan' }, els.scanText, el('span', { class: 'lib-scan-track', attrs: { 'aria-hidden': 'true' } }, els.scanBar));
  els.wall = el('div', { class: 'lib-wall' },
    el('div', { class: 'lib-bar' }, els.title, el('label', { class: 'lib-search-box' }, icon('search'), search), els.review,
      el('div', { class: 'lib-tools' },
        el('a', { class: 'btn link', attrs: { href: '#/download?history' } }, icon('clock'), el('span', { text: tr('Historia pobrań') })), els.scanBtn)),
    els.scan, els.lead, els.listBox);
  setScan(null);
  page = albumPage(updateTile);
  root.append(els.wall, page.el);
}

// #/library/album/<id> is the page of an album, anything else the wall. The wall stays as it was
// below an open album, so "Back" returns to the same place; every other visit reads it again.
const ALBUM_ROUTE = /^#\/?library\/album\/(\d+)$/;
let shown = false; // the Library is on screen
let wallKept = false; // the wall below the album page is still good to return to
let wallScroll = 0;

function onShow() {
  const m = location.hash.match(ALBUM_ROUTE);
  if (m) {
    wallKept = wallKept || (shown && !els.wall.hidden && list !== null);
    els.wall.hidden = true;
    page.el.hidden = false;
    page.open(Number(m[1]));
    window.scrollTo(0, 0);
  } else {
    page.close();
    page.el.hidden = true;
    els.wall.hidden = false;
    if (wallKept) window.scrollTo(0, wallScroll);
    else showList();
    wallKept = false;
  }
  shown = true;
}

window.addEventListener('scroll', () => { if (shown && !els.wall.hidden && els.wall.offsetParent) wallScroll = window.scrollY; }, { passive: true });

// Dialogs opened here (full-size cover, address of a picture) are modal, so any open one belongs to
// the Library; a hash change (link, "Back") must not leave them, or the music, over another place.
window.addEventListener('hashchange', () => {
  if (!shown) return;
  for (const dialog of document.querySelectorAll('dialog[open]')) {
    dialog.close();
    dialog.remove();
  }
  if (location.hash.replace(/^#\/?/, '').split(/[/?]/)[0] === 'library' || !location.hash) return;
  shown = false;
  wallKept = false;
  page.close();
});

// A finished job adds or extends an album, a new one takes the big place.
let lastActive = null;
let reloadTimer = null;

api.subscribe('queue', async (type, data) => {
  if (type !== 'queue.changed' || !data || !els) return;
  const active = Number(data.active) || 0;
  const ended = lastActive !== null && active < lastActive;
  lastActive = active;
  if (!shown || !calm()) return;
  const job = await activeJob();
  if (!ended && (job && job.id) === (state.job && state.job.id)) return;
  clearTimeout(reloadTimer);
  reloadTimer = setTimeout(refreshTop, 300);
});
api.subscribe('job:*', (type, job) => {
  if (type === 'job.state' && job && leadJob && state.job && job.id === state.job.id) leadJob.update(job);
});

// Another music folder: the wall shows its albums, and an open album may not be among them.
onFolderChange(() => {
  wallKept = false;
  if (!shown) return; // the next visit reads the wall again
  if (els.wall.hidden) location.hash = '#/library';
  else showList();
});

ui.registerScreen('library', { render, onShow });

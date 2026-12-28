// Entry point (owner: T15): header, hash router, queue counter, module loading (ZADANIA.md 4.8).
// Modules from MODULES are imported at start; a missing file (404) is silent. A screen module
// registers itself with ui.registerScreen(id, {render, onShow?}).
import * as api from './api.js';
import * as ui from './ui.js';
import { tr } from './i18n.js';

export const MODULES = ['download', 'queue', 'settings', 'library', 'covers', 'channel', 'update', 'musicfolder'];

// The three places in the header (docs/decyzje.md 2026-12-28). On phones the brand stands for the library.
const HOME = 'library';
const NAV = [
  { id: 'library', label: tr('Biblioteka'), icon: 'library' },
  { id: 'download', label: tr('Pobieranie'), icon: 'download' },
  { id: 'settings', label: tr('Ustawienia'), icon: 'settings' },
];
const ALIASES = { queue: 'download' }; // addresses from before the two screens became one

export const loaded = {};

const header = document.getElementById('header');
const screenRoot = document.getElementById('screen');
const banner = document.getElementById('banner');
const navLinks = new Map();
const screenEls = new Map();
let brand = null;
let queueCount = null;
let queueTile = null; // icon, or the cover of the album being fetched
const queueCover = ui.risingCover();
let queueJob = null; // its job dict

function navLink(item) {
  const link = ui.el('a', { class: `nav-link ${item.id}`, attrs: { href: `#/${item.id}` } });
  const label = ui.el('span', { class: 'nav-label', text: item.label });
  if (item.id === 'download') {
    queueCount = ui.el('span', { class: 'nav-count' });
    queueTile = ui.el('span', { class: 'nav-tile' }, ui.icon('download'));
    link.append(label, queueTile, queueCount);
  } else if (item.id === 'library') {
    link.append(label);
  } else {
    link.append(ui.icon(item.icon), label);
  }
  if (item.id === 'settings') link.setAttribute('aria-label', item.label);
  return link;
}

function buildHeader() {
  brand = ui.el('a', { class: 'brand', text: 'dlad', attrs: { href: `#/${HOME}`, 'aria-label': `dlad, ${tr('Biblioteka')}` } });
  const list = ui.el('ul', { class: 'nav' });
  for (const item of NAV) {
    const link = navLink(item);
    navLinks.set(item.id, link);
    list.append(ui.el('li', { class: `nav-item ${item.id}` }, link));
  }
  header.append(brand, ui.el('nav', { attrs: { 'aria-label': tr('Miejsca w aplikacji') } }, list));
  setQueueCount({});
}

function currentId() {
  const name = location.hash.replace(/^#\/?/, '').split(/[/?]/)[0]; // "?" too: #/download?preview=<id>
  const id = ALIASES[name] || name;
  return NAV.some((n) => n.id === id) ? id : HOME;
}

function soonScreen(item) {
  return ui.el('div', { class: 'soon' },
    ui.icon(item.icon, 'icon big'),
    ui.el('h1', { text: item.label }),
    ui.el('p', { class: 'muted', text: tr('Wkrótce.') }));
}

function markCurrent(link, current) {
  link.classList.toggle('active', current);
  if (current) link.setAttribute('aria-current', 'page');
  else link.removeAttribute('aria-current');
}

function route() {
  const id = currentId();
  const item = NAV.find((n) => n.id === id);
  for (const [nid, link] of navLinks) markCurrent(link, nid === id);
  markCurrent(brand, id === HOME);
  for (const node of screenEls.values()) node.hidden = true;
  let node = screenEls.get(id);
  const def = ui.screens.get(id);
  if (!node || (def && node.dataset.soon)) {
    if (node) node.remove();
    node = ui.el('section', { class: `screen screen-${id}` });
    screenEls.set(id, node);
    screenRoot.append(node);
    if (def) {
      try { def.render(node, { api, ui }); } catch (err) { console.error(`screen ${id}`, err); }
    } else {
      node.dataset.soon = '1';
      node.append(soonScreen(item));
    }
  }
  node.hidden = false;
  document.title = `${item.label} · dlad`;
  if (def && def.onShow) def.onShow(node);
}

// The cover and the number are there only while something is downloaded or waits.
function setQueueCount(status) {
  if (!status) return;
  const n = (Number(status.active) || 0) + (Number(status.queued) || 0);
  queueCount.textContent = n > 99 ? '99+' : String(n);
  queueCount.hidden = !n;
  queueTile.hidden = !n;
  const link = navLinks.get('download');
  if (n) link.setAttribute('aria-label', tr('Pobieranie, w toku: {n}', { n }));
  else link.removeAttribute('aria-label');
}

function showQueueJob(job) {
  queueJob = job;
  if (job) {
    queueCover.show(job.cover_thumb);
    queueCover.progress((job.progress && job.progress.percent) || 0);
  }
  const node = job && job.cover_thumb ? queueCover.el : null;
  if (node ? node.parentNode === queueTile : queueTile.querySelector('.icon') && !queueTile.contains(queueCover.el)) return;
  queueTile.replaceChildren(node || ui.icon('download'));
}

async function loadQueueJob() {
  try {
    const { items } = await api.get('/jobs?state=active');
    showQueueJob(items.find((j) => j.state !== 'queued') || items[0] || null);
  } catch (err) {
    console.warn('queue cover', err); // the count alone is enough
  }
}

async function startQueueCounter() {
  api.subscribe('queue', (type, data) => {
    if (type !== 'queue.changed') return;
    setQueueCount(data);
    loadQueueJob();
  });
  api.subscribe('job:*', (type, job) => {
    if (type === 'job.state' && job && queueJob && job.id === queueJob.id) showQueueJob(job);
  });
  loadQueueJob();
  try {
    setQueueCount(await api.get('/queue'));
  } catch {
    /* queue not available yet (501): counter stays at 0 */
  }
}

function isMissingModule(err) {
  return /dynamically imported module|Failed to fetch|Importing a module script failed/i.test(String(err));
}

buildHeader();
await Promise.all(MODULES.map(async (name) => {
  try {
    loaded[name] = await import(`./${name}.js`);
  } catch (err) {
    if (!isMissingModule(err)) console.warn(`module ${name}`, err);
  }
}));
if (banner) ui.renderSlots('app.banner', banner, { api, ui });
ui.onScreenRegistered((id) => { if (id === currentId()) route(); });
window.addEventListener('hashchange', route);
route();
startQueueCounter();

// Entry point (owner: T15): sidebar, hash router, queue counter, module loading (ZADANIA.md 4.8).
// Modules from MODULES are imported at start; a missing file (404) is silent. A screen module
// registers itself with ui.registerScreen(id, {render, onShow?}).
import * as api from './api.js';
import * as ui from './ui.js';

export const MODULES = ['download', 'queue', 'settings', 'library', 'covers', 'channel', 'update'];

const NAV = [
  { id: 'download', label: 'Pobierz', icon: 'download' },
  { id: 'queue', label: 'Kolejka', icon: 'queue' },
  { id: 'library', label: 'Biblioteka', icon: 'library' },
  { id: 'settings', label: 'Ustawienia', icon: 'settings' },
];

export const loaded = {};

const sidebar = document.getElementById('sidebar');
const screenRoot = document.getElementById('screen');
const banner = document.getElementById('banner');
const navLinks = new Map();
const screenEls = new Map();
let queueBadge = null;

function buildSidebar() {
  const list = ui.el('ul', { class: 'nav' });
  for (const item of NAV) {
    const badge = item.id === 'queue' ? ui.el('span', { class: 'badge hidden' }) : null;
    if (badge) queueBadge = badge;
    const link = ui.el('a', { class: 'nav-link', attrs: { href: `#/${item.id}` } },
      ui.el('span', { class: 'nav-icon' }, ui.icon(item.icon), badge),
      ui.el('span', { class: 'nav-label', text: item.label }));
    navLinks.set(item.id, link);
    list.append(ui.el('li', {}, link));
  }
  sidebar.append(ui.el('div', { class: 'brand', text: 'dlad' }), list);
}

function currentId() {
  const id = location.hash.replace(/^#\/?/, '').split('/')[0];
  return NAV.some((n) => n.id === id) ? id : 'download';
}

function soonScreen(item) {
  return ui.el('div', { class: 'soon' },
    ui.icon(item.icon, 'icon big'),
    ui.el('h1', { text: item.label }),
    ui.el('p', { class: 'muted', text: 'Wkrótce.' }));
}

function route() {
  const id = currentId();
  const item = NAV.find((n) => n.id === id);
  for (const [nid, link] of navLinks) {
    link.classList.toggle('active', nid === id);
    if (nid === id) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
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

function setQueueCount(status) {
  if (!queueBadge || !status) return;
  const n = (Number(status.active) || 0) + (Number(status.queued) || 0);
  queueBadge.textContent = n > 99 ? '99+' : String(n);
  queueBadge.classList.toggle('hidden', n === 0);
  navLinks.get('queue').setAttribute('title', n ? `Zadania w toku: ${n}` : 'Kolejka');
}

async function startQueueCounter() {
  api.subscribe('queue', (type, data) => {
    if (type === 'queue.changed') setQueueCount(data);
  });
  try {
    setQueueCount(await api.get('/queue'));
  } catch {
    /* queue not available yet (501): counter stays hidden */
  }
}

function isMissingModule(err) {
  return /dynamically imported module|Failed to fetch|Importing a module script failed/i.test(String(err));
}

buildSidebar();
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

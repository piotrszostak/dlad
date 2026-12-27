// Entry point (owner: T15): sidebar, hash router, queue counter, module loading (ZADANIA.md 4.8).
// Modules from MODULES are imported at start; a missing file (404) is silent. A screen module
// registers itself with ui.registerScreen(id, {render, onShow?}).
import * as api from './api.js';
import * as ui from './ui.js';
import { tr } from './i18n.js';

export const MODULES = ['download', 'queue', 'settings', 'library', 'covers', 'channel', 'update'];

const NAV = [
  { id: 'download', label: tr('Pobierz'), icon: 'download' },
  { id: 'queue', label: tr('Kolejka'), icon: 'queue' },
  { id: 'library', label: tr('Biblioteka'), icon: 'library' },
  { id: 'settings', label: tr('Ustawienia'), icon: 'settings' },
];

export const loaded = {};

const sidebar = document.getElementById('sidebar');
const screenRoot = document.getElementById('screen');
const banner = document.getElementById('banner');
const navLinks = new Map();
const screenEls = new Map();
let queueBadge = null;
let menuBadge = null;
let menuBtn = null;

// == Phone: the sidebar becomes a drawer opened from the top bar (docs/decyzje.md 2026-12-10) ==
const phone = window.matchMedia('(max-width: 640px)');

function setDrawer(open, { focus = false } = {}) {
  const isOpen = open && phone.matches;
  document.body.classList.toggle('nav-open', isOpen);
  menuBtn.setAttribute('aria-expanded', String(isOpen));
  sidebar.inert = phone.matches && !isOpen;
  if (isOpen && focus) (sidebar.querySelector('.nav-link.active') || sidebar.querySelector('.nav-link'))?.focus();
  if (!isOpen && focus) menuBtn.focus();
}

const drawerOpen = () => document.body.classList.contains('nav-open');

// The open drawer has its own history entry, so the phone's Back button closes it instead of leaving the screen
// (user decision 2026-12-27). Not CloseWatcher: Firefox for Android has to work too.
function openDrawer() {
  if (!phone.matches) return;
  history.pushState({ drawer: true }, '');
  setDrawer(true, { focus: true });
}

function closeDrawer({ focus = false } = {}) {
  if (!drawerOpen()) return;
  setDrawer(false, { focus });
  if (history.state?.drawer) history.back();
}

// Replaces the drawer's entry with the chosen screen, so Back from it returns to the previous one in one step.
function followFromDrawer(e, link) {
  if (!drawerOpen() || e.ctrlKey || e.metaKey || e.shiftKey) return;
  e.preventDefault();
  if (link.hash === location.hash) { closeDrawer(); return; }
  setDrawer(false);
  location.replace(link.hash);
}

function buildTopbar() {
  menuBadge = ui.el('span', { class: 'badge hidden' });
  menuBtn = ui.el('button', {
    class: 'btn ghost icon-only menu-btn',
    attrs: { type: 'button', 'aria-label': 'Menu', title: 'Menu', 'aria-controls': 'sidebar', 'aria-expanded': 'false' },
  }, ui.el('span', { class: 'nav-icon' }, ui.icon('menu'), menuBadge));
  menuBtn.addEventListener('click', () => (drawerOpen() ? closeDrawer({ focus: true }) : openDrawer()));
  document.getElementById('main').prepend(ui.el('header', { class: 'topbar' }, menuBtn, ui.el('span', { class: 'topbar-title', text: 'dlad' })));
  const backdrop = ui.el('div', { class: 'nav-backdrop' });
  backdrop.addEventListener('click', () => closeDrawer());
  document.body.append(backdrop);
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeDrawer({ focus: true });
  });
  sidebar.addEventListener('click', (e) => {
    const link = e.target.closest('.nav-link');
    if (link) followFromDrawer(e, link);
  });
  window.addEventListener('popstate', () => { if (drawerOpen()) setDrawer(false, { focus: true }); });
  phone.addEventListener('change', () => closeDrawer());
  setDrawer(false);
}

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
    ui.el('p', { class: 'muted', text: tr('Wkrótce.') }));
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
  menuBadge.textContent = queueBadge.textContent;
  menuBadge.classList.toggle('hidden', n === 0);
  navLinks.get('queue').setAttribute('title', n ? tr('Zadania w toku: {n}', { n }) : tr('Kolejka'));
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
buildTopbar();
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

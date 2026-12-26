// yt-dlp updates (owner: T22): banner in slot "app.banner", card in slot "settings.sections".
// State: GET /api/system/update; changes arrive as SSE "system.update_available" (full state).
import * as api from './api.js';
import * as ui from './ui.js';
import { tr, locale } from './i18n.js';

const { el, icon, button } = ui;
const DISMISS_KEY = 'dlad.update.dismissed'; // version whose banner was closed
const POLL_MS = 3000;

let state = null;
const listeners = new Set();
let pollTimer = null;

function setState(next) {
  if (!next || typeof next !== 'object') return;
  const prev = state;
  state = next;
  if (prev && prev.status === 'installing' && next.status === 'done') {
    const v = next.current && next.current.yt_dlp;
    ui.toast(v ? tr('Zaktualizowano yt-dlp do wersji {version}.', { version: ui.formatDateVersion(v) }) : tr('Zaktualizowano yt-dlp.'), { kind: 'ok' });
  }
  if (prev && prev.status === 'installing' && next.status === 'error') {
    ui.toast(next.error || tr('Aktualizacja nie powiodła się.'), { kind: 'error' });
  }
  clearTimeout(pollTimer);
  // Backup for a dropped SSE connection while pip runs.
  if (next.status === 'installing') pollTimer = setTimeout(refresh, POLL_MS);
  for (const fn of listeners) fn();
}

async function refresh() {
  try {
    setState(await api.get('/system/update'));
  } catch (err) {
    console.warn('update state', err);
  }
}

async function act(action, fallback) {
  try {
    setState(await api.post('/system/update', { action }));
    if (action === 'check' && state && !state.update_available && !state.check_error) {
      ui.toast(tr('Masz najnowszą wersję yt-dlp.'), { kind: 'ok', timeout: 3000 });
    }
  } catch (err) {
    ui.toast(api.errorMessage(err, fallback), { kind: 'error' });
    refresh();
  }
}

const install = () => act('install', tr('Nie udało się uruchomić aktualizacji.'));
const check = () => act('check', tr('Nie udało się sprawdzić wersji.'));

function watch(fn) {
  listeners.add(fn);
  if (state) fn();
}

function versionText(v) {
  return v && v.yt_dlp ? ui.formatDateVersion(v.yt_dlp) : '?';
}

// Keeps "2026-12-06" on one line: browsers may break after a hyphen.
function nowrap(text) {
  return el('span', { class: 'upd-nowrap', text });
}

function when(ts) {
  return ts ? new Date(ts * 1000).toLocaleString(locale, { dateStyle: 'short', timeStyle: 'short' }) : null;
}

function installing() {
  return el('span', { class: 'upd-busy' }, icon('loader', 'icon spin'), el('span', { text: tr('Aktualizuję yt-dlp…') }));
}

// ---------------------------------------------------------------- banner
function renderBanner(container) {
  ui.loadCss('update');
  const box = el('div', { class: 'upd-banner', attrs: { role: 'status' } });
  box.hidden = true;
  container.append(box);
  watch(() => {
    const s = state;
    const latest = s.latest && s.latest.yt_dlp;
    const show = s.status === 'installing' || (s.update_available && localStorage.getItem(DISMISS_KEY) !== latest);
    box.hidden = !show;
    if (!show) { box.replaceChildren(); return; }
    if (s.status === 'installing') { box.replaceChildren(installing()); return; }
    const failed = s.status === 'error' && s.error;
    box.replaceChildren(
      icon(failed ? 'alert' : 'download', 'icon upd-icon'),
      el('span', { class: 'upd-text' },
        el('span', {}, tr('Jest nowa wersja yt-dlp:'), ' ', nowrap(ui.formatDateVersion(latest))),
        failed ? el('span', { class: 'muted', text: s.error })
          : el('span', { class: 'muted' }, tr('Masz'), ' ', nowrap(versionText(s.current)), tr('. Aktualizacja często naprawia błędy pobierania.'))),
      el('span', { class: 'upd-actions' },
        button(failed ? tr('Spróbuj ponownie') : tr('Aktualizuj'), install, { kind: 'primary small', iconName: 'download' }),
        button('', () => { localStorage.setItem(DISMISS_KEY, latest); box.hidden = true; },
          { kind: 'ghost icon-only', iconName: 'x', title: tr('Ukryj do następnej wersji') })));
  });
}

// ---------------------------------------------------------------- settings card
function renderCard(container) {
  ui.loadCss('update');
  const body = el('div', { class: 'upd-body' });
  const card = el('section', { class: 's-card upd-card' },
    el('div', { class: 's-head' },
      el('h2', {}, icon('rotate-ccw'), el('span', { text: tr('Aktualizacje yt-dlp') })),
      ui.info(tr('YouTube często coś zmienia, a nieaktualny yt-dlp to najczęstsza przyczyna błędów. Aplikacja sprawdza nową wersję przy starcie i raz na dobę, ale niczego nie instaluje sama. Trwające pobierania kończą się na starej wersji.'), { label: tr('Wyjaśnienie: Aktualizacje yt-dlp') }).el),
    body);
  container.append(card);
  watch(() => {
    const s = state;
    const source = s.mode === 'container' && s.current
      ? (s.current.source === 'pylib' ? ` (${tr('zaktualizowany w aplikacji')})` : ` (${tr('z obrazu')})`) : '';
    const latest = s.latest ? s.latest.yt_dlp : null;
    const checked = when(s.checked_at);
    const rows = [
      [tr('Zainstalowana'), s.current ? `${versionText(s.current)}${source}` : tr('nie udało się sprawdzić')],
      [tr('Najnowsza w PyPI'), ui.formatDateVersion(latest) || (s.check_error ? tr('nie udało się sprawdzić') : tr('jeszcze nie sprawdzono'))],
    ];
    const notes = [];
    if (checked) notes.push(el('p', { class: 'faint small', text: tr('Sprawdzono: {checked}', { checked }) }));
    if (s.check_error) notes.push(el('p', { class: 's-warn' }, icon('alert'), el('span', { text: s.check_error })));
    if (s.status === 'error' && s.error) notes.push(el('p', { class: 's-error', text: s.error }));
    if (s.latest && !s.update_available && s.status !== 'installing' && s.current) {
      notes.push(el('p', { class: 'upd-ok small' }, icon('check'), el('span', { text: tr('Masz najnowszą wersję.') })));
    }
    const upd = button(tr('Aktualizuj yt-dlp'), install, { kind: 'primary', iconName: 'download' });
    upd.disabled = !s.update_available;
    const actions = s.status === 'installing' ? installing()
      : el('div', { class: 'upd-actions' }, upd, button(tr('Sprawdź teraz'), check, { kind: 'ghost', iconName: 'rotate-ccw' }));
    body.replaceChildren(
      el('ul', { class: 's-list' }, rows.map(([k, v]) => el('li', {},
        el('span', { class: 's-grow', text: k }), el('span', { class: 'muted small upd-ver', text: v })))),
      ...notes,
      actions,
      el('p', { class: 'faint small', text: tr('ytmusicapi i resztę aplikacji aktualizuje polecenie dlad update.') }));
  });
}

// ---------------------------------------------------------------- start
api.subscribe('system', (type, data) => {
  if (type === 'system.update_available') setState(data);
});
ui.registerSlot('app.banner', renderBanner);
ui.registerSlot('settings.sections', renderCard);
refresh();

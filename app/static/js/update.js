// yt-dlp updates (owner: T22): banner in slot "app.banner", folded row in slot "settings.sections".
// State: GET /api/system/update; changes arrive as SSE "system.update_available" (full state).
import * as api from './api.js';
import * as ui from './ui.js';
import { tr, locale } from './i18n.js';

const { el, icon, button } = ui;
const DISMISS_KEY = 'dlad.update.dismissed'; // version whose banner was closed
const POLL_MS = 3000;

let state = null;
const listeners = new Set();
let unwatchRow = () => {}; // the settings screen may be drawn again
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
  return () => listeners.delete(fn);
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

// ---------------------------------------------------------------- settings row
function renderRow(container) {
  ui.loadCss('update');
  const body = el('div', { class: 's-fold' });
  const note = el('span', { class: 'collapsible-note' });
  const row = ui.collapsible(tr('Aktualizacja yt-dlp'), body, { note });
  container.append(row);
  // Until the first state arrives (or when it cannot be read).
  note.textContent = tr('jeszcze nie sprawdzono');
  body.append(button(tr('Sprawdź teraz'), check, { kind: 'outline s-big' }));
  let offered = null; // version the row has opened itself for; closing it then stays closed
  unwatchRow();
  unwatchRow = watch(() => {
    const s = state;
    const latest = s.latest ? s.latest.yt_dlp : null;
    const failed = s.status === 'error' && s.error;
    const busy = s.status === 'installing';
    note.textContent = busy ? tr('aktualizuję…') : failed ? tr('aktualizacja nie powiodła się')
      : s.update_available ? tr('jest nowsza wersja') : s.check_error || !s.current ? tr('nie udało się sprawdzić')
        : s.latest ? tr('najnowsza wersja') : tr('jeszcze nie sprawdzono');
    note.classList.toggle('bad', !!failed && !busy);
    if (s.update_available && offered !== latest) { offered = latest; row.open = true; }
    const source = s.mode === 'container' && s.current
      ? (s.current.source === 'pylib' ? ` (${tr('zaktualizowany w aplikacji')})` : ` (${tr('z obrazu')})`) : '';
    const checked = when(s.checked_at);
    const warn = (text) => el('p', { class: 'warn-line' }, icon('alert'), el('span', { text }));
    const parts = [busy ? installing() : el('div', { class: 's-actions' },
      s.update_available ? button(failed ? tr('Spróbuj ponownie') : tr('Aktualizuj'), install, { kind: 'primary s-big' }) : null,
      button(tr('Sprawdź teraz'), check, { kind: s.update_available ? 'link' : 'outline s-big' }))];
    if (s.check_error) parts.push(warn(s.check_error));
    if (failed) parts.push(warn(s.error));
    const about = [checked ? tr('Sprawdzono: {checked}', { checked }) : null,
      tr('YouTube często coś zmienia, a nieaktualny yt-dlp to najczęstsza przyczyna błędów. Aplikacja sprawdza nową wersję przy starcie i raz na dobę, ale niczego nie instaluje sama. Trwające pobierania kończą się na starej wersji.'),
      tr('ytmusicapi i resztę aplikacji aktualizuje polecenie dlad update.')];
    parts.push(el('div', { class: 's-head s-say' },
      el('p', { class: 'muted small' }, tr('Masz'), ' ', nowrap(versionText(s.current)), source,
        ...(latest ? [', ', tr('najnowsza'), ' ', nowrap(ui.formatDateVersion(latest))] : [])),
      ui.info(null, { label: tr('Jak działa aktualizacja yt-dlp'), more: about.map((text) => text && el('p', { text })) }).el));
    body.replaceChildren(...parts);
  });
}

// ---------------------------------------------------------------- start
api.subscribe('system', (type, data) => {
  if (type === 'system.update_available') setState(data);
});
ui.registerSlot('app.banner', renderBanner);
ui.registerSlot('settings.sections', renderRow);
refresh();

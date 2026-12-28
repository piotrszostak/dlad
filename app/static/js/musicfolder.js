// Window "Gdzie zapisywać muzykę?": the music folder chosen in the browser (app/music_folder.py, docs/decyzje.md 2026-12-28).
// It opens by itself when no folder is chosen yet.
import * as api from './api.js';
import * as ui from './ui.js';
import { tr } from './i18n.js';

const { el, icon, button } = ui;
const listeners = new Set();
let opened = null; // the promise of the open window

// fn() runs after every change of the folder.
export function onChange(fn) {
  listeners.add(fn);
}

// Resolves to true once a folder is saved, false when the window was closed without it.
export function askFolder(state) {
  opened ||= openWindow(state).finally(() => { opened = null; });
  return opened;
}

function openWindow(state) {
  ui.loadCss('musicfolder');
  let saved = false;
  const input = el('input', { class: 'mf-input', attrs: { type: 'text', spellcheck: 'false', autocomplete: 'off', autocapitalize: 'off', 'aria-describedby': 'mf-error' } });
  input.value = state.path;
  const error = el('p', { class: 'warn-line', attrs: { id: 'mf-error', role: 'alert', hidden: true } });
  const fail = (text) => {
    error.hidden = !text;
    error.replaceChildren(...(text ? [icon('alert'), el('span', { text })] : []));
    input.setAttribute('aria-invalid', String(!!text));
  };
  const save = async () => {
    if (go.disabled) return;
    go.disabled = true;
    fail('');
    try {
      await api.put('/music-folder', { path: input.value });
      saved = true;
    } catch (err) {
      fail(api.errorMessage(err, tr('Nie udało się zapisać folderu.')));
      input.focus();
      return;
    } finally {
      go.disabled = false;
    }
    m.close();
    ui.toast(tr('Muzyka będzie zapisywana w wybranym folderze.'), { kind: 'ok' });
    for (const fn of listeners) fn();
  };
  input.addEventListener('input', () => fail(''));
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); save(); } });
  const go = button(tr('Zapisuj tutaj'), save, { kind: 'primary mf-big' });
  const m = ui.modal({
    title: tr('Gdzie zapisywać muzykę?'),
    content: el('div', { class: 'mf-body' },
      el('p', { text: tr('Tu trafią pobrane albumy. Muzyka, która już jest w tym folderze, pokaże się w Bibliotece.') }),
      el('label', { class: 'mf-field' }, el('span', { class: 'small muted', text: tr('Folder na muzykę') }), input),
      error,
      el('p', { class: 'small muted', text: tr('Jeśli folderu nie ma, aplikacja go utworzy.') }),
      el('div', { class: 'mf-actions' }, go)),
  });
  return new Promise((resolve) => { m.el.addEventListener('close', () => resolve(saved)); });
}

api.get('/music-folder').then((state) => { if (!state.chosen) askFolder(state); },
  (err) => console.warn('music folder', err)); // the server refuses downloads without a folder anyway

// Window "Gdzie zapisywać muzykę?": the music folder chosen in the browser (app/music_folder.py, docs/decyzje.md 2026-12-28).
// It opens by itself when no folder is chosen yet.
import * as api from './api.js';
import * as ui from './ui.js';
import { folderBrowser } from './folderbrowser.js';
import { tr } from './i18n.js';

const { el, icon, button } = ui;
const listeners = new Set();
let opened = null; // the promise of the open window

// fn(path) runs after every change of the folder.
export function onChange(fn) {
  listeners.add(fn);
}

// Resolves to the saved folder, or null after "Później" / "Anuluj" (or closing the window).
export async function askFolder(state = null) {
  opened ||= (state ? Promise.resolve(state) : api.get('/music-folder')).then(openWindow).finally(() => { opened = null; });
  return opened;
}

function openWindow(state) {
  ui.loadCss('musicfolder');
  let saved = null;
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
      saved = (await api.put('/music-folder', { path: input.value })).path;
    } catch (err) {
      fail(api.errorMessage(err, tr('Nie udało się zapisać folderu.')));
      input.focus();
      return;
    } finally {
      go.disabled = false;
    }
    m.close();
    ui.toast(tr('Muzyka będzie zapisywana w folderze {folder}', { folder: saved }), { kind: 'ok' });
    for (const fn of listeners) fn(saved);
  };
  const folders = el('div', { attrs: { id: 'mf-folders', hidden: true } });
  const browse = button(tr('Przeglądaj'), () => {
    folders.hidden = !folders.hidden;
    browse.setAttribute('aria-expanded', String(!folders.hidden));
    // Opened again, the list starts from what stands in the field now.
    folders.replaceChildren(...(folders.hidden ? [] : [folderBrowser({
      path: input.value,
      onPick: (path) => { input.value = path; fail(''); },
      onLoading: (on) => { go.disabled = on; },
    })]));
  }, { kind: 'outline mf-big mf-browse', iconName: 'folder' });
  browse.setAttribute('aria-expanded', 'false');
  browse.setAttribute('aria-controls', folders.id);
  input.addEventListener('input', () => fail(''));
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); save(); } });
  const go = button(tr('Zapisuj tutaj'), save, { kind: 'primary mf-big' });
  const m = ui.modal({
    title: tr('Gdzie zapisywać muzykę?'),
    content: el('div', { class: 'mf-body' },
      el('p', { text: tr('Tu trafią pobrane albumy. Muzyka, która już jest w tym folderze, pokaże się w Bibliotece.') }),
      state.chosen ? el('p', { text: tr('Pliki z obecnego folderu zostaną na dysku, a jego albumy wrócą do Biblioteki, gdy znów go wybierzesz.') }) : null,
      el('label', { class: 'mf-field' }, el('span', { class: 'small muted', text: tr('Folder na muzykę') }), input),
      error, browse, folders,
      el('p', { class: 'small muted', text: tr('Jeśli folderu nie ma, aplikacja go utworzy.') }),
      el('div', { class: 'mf-actions' }, button(state.chosen ? tr('Anuluj') : tr('Później'), () => m.close(), { kind: 'ghost mf-big' }), go)),
  });
  return new Promise((resolve) => { m.el.addEventListener('close', () => resolve(saved)); });
}

api.get('/music-folder').then((state) => { if (!state.chosen) askFolder(state); },
  (err) => console.warn('music folder', err)); // the server refuses downloads without a folder, and that asks again

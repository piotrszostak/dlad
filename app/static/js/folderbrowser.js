// "Przeglądaj": folders of the home folder and of mounted disks (app/folder_browser.py).
// folderBrowser({ path, onPick, onLoading }) -> element; onPick(fullPath) runs when the user goes into a folder,
// onLoading(true|false) around the wait for it, when the path in use is not yet the clicked one.
import * as api from './api.js';
import * as ui from './ui.js';
import { tr } from './i18n.js';

const { el, icon, button } = ui;

export function folderBrowser({ path = '', onPick, onLoading = () => {} }) {
  ui.loadCss('folderbrowser');
  const places = el('div', { class: 'fb-places', attrs: { role: 'group', 'aria-label': tr('Miejsca'), hidden: true } });
  const up = button(tr('Folder wyżej'), () => go(data.parent, data.path), { kind: 'link fb-up', iconName: 'arrow-up' });
  up.hidden = true;
  const name = el('strong');
  const full = el('span', { class: 'small muted' });
  const current = el('p', { class: 'fb-current', attrs: { 'aria-live': 'polite', tabindex: '-1' } }, name, full);
  const error = el('p', { class: 'warn-line', attrs: { role: 'alert', hidden: true } });
  const note = el('p', { class: 'small muted', attrs: { role: 'status', hidden: true } });
  const list = el('ul', { class: 'fb-list', attrs: { 'aria-label': tr('Foldery'), hidden: true } });
  const loading = el('p', { class: 'small muted', attrs: { role: 'status', hidden: true }, text: tr('Wczytywanie…') });
  const node = el('div', { class: 'fb' }, places, up, current, error, note, list, loading);
  let data = null; // the listing on screen
  let asked = 0; // only the newest answer counts

  const say = (line, text) => {
    line.hidden = !text;
    line.replaceChildren(...(text ? [icon('alert'), el('span', { text })] : []));
  };

  async function load(target) {
    const mine = ++asked;
    loading.hidden = false;
    node.setAttribute('aria-busy', 'true');
    try {
      const answer = await api.get(`/music-folder/browse?path=${encodeURIComponent(target)}`);
      return mine === asked ? { answer } : null;
    } catch (err) {
      return mine === asked ? { err } : null;
    } finally {
      if (mine === asked) {
        loading.hidden = true;
        node.removeAttribute('aria-busy');
      }
    }
  }

  function show(answer) {
    data = answer;
    places.hidden = data.places.length < 2;
    // The deepest place holding the folder, so a disk inside another one wins.
    const here = data.places.filter((p) => data.path === p.path || data.path.startsWith(`${p.path}/`))
      .sort((a, b) => b.path.length - a.path.length)[0];
    places.replaceChildren(...data.places.map((p) => el('button', {
      class: `btn-seg fb-place${p === here ? ' active' : ''}`,
      text: p.name,
      attrs: { type: 'button', 'aria-current': p === here ? 'true' : null },
      on: { click: () => go(p.path) },
    })));
    up.hidden = !data.parent;
    name.textContent = data.name;
    full.textContent = data.path;
    note.textContent = [
      data.missing ? tr('Takiego folderu jeszcze nie ma. To najbliższy, który jest.') : '',
      data.truncated ? tr('Widać tylko pierwsze {n} folderów. Inny wpisz ręcznie.', { n: data.folders.length }) : '',
    ].filter(Boolean).join(' ');
    note.hidden = !note.textContent;
    list.hidden = false;
    list.replaceChildren(...(data.folders.length ? data.folders.map((folder) => {
      const row = button(folder.name, () => go(folder.path), { kind: 'ghost fb-row', iconName: 'folder' });
      row.dataset.path = folder.path;
      return el('li', {}, row);
    }) : [el('li', { class: 'muted fb-empty', text: tr('Nie ma tu folderów.') })]));
    list.scrollTop = 0;
  }

  // came: the folder just left upwards, which gets the focus again.
  async function go(target, came = null) {
    say(error, '');
    onLoading(true);
    const result = await load(target);
    if (!result) return; // a newer click took over and ends the wait
    onLoading(false);
    if (result.err) {
      say(error, api.errorMessage(result.err, tr('Nie udało się wczytać folderów.')));
      return;
    }
    // Do not pull the focus back when the user has moved elsewhere in the meantime.
    const focus = node.contains(document.activeElement) || document.activeElement === document.body
      || document.activeElement?.tagName === 'DIALOG';
    show(result.answer);
    if (focus) {
      const rows = [...list.querySelectorAll('.fb-row')];
      (rows.find((row) => row.dataset.path === came) || rows[0] || current).focus();
    }
    if (!result.answer.missing) onPick(result.answer.path);
  }

  async function start() {
    let result = await load(path);
    if (!result) return;
    if (result.err) {
      say(error, api.errorMessage(result.err, tr('Nie udało się wczytać folderów.')));
      result = await load(''); // the home folder, with the reason still on screen
      if (!result || result.err) return;
    }
    show(result.answer);
  }

  start();
  return node;
}

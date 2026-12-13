// Filename template built from tiles (user decision 2026-12-13, docs/decyzje.md): click a tile to add it,
// reorder by dragging or by selecting a tile and using ←/→. Used by the "Szablon nazwy" picker in settings.js.
import * as ui from './ui.js';

const { el } = ui;

// Field tiles use the same fragments as TEMPLATE_* in app/models.py.
export const TILES = [
  { key: 'artist', label: 'Wykonawca', tpl: '%(album_artist)s', field: true },
  { key: 'album', label: 'Album', tpl: '%(album)s', field: true },
  { key: 'year', label: 'Rok', tpl: '%(release_year)s', field: true },
  { key: 'year_par', label: '(Rok)', tpl: '%(release_year& ({})|)s', field: true, hint: 'Spacja i rok w nawiasie; pomijane, gdy rok nieznany' },
  { key: 'disc', label: 'Płyta', tpl: '%(disc_number&{}-|)s', field: true, hint: 'Numer płyty z myślnikiem, tylko przy albumach wielopłytowych' },
  { key: 'nr', label: 'Nr', tpl: '%(track_number)02d', field: true, hint: 'Numer utworu, dwie cyfry' },
  { key: 'title', label: 'Tytuł', tpl: '%(title)s', field: true },
  { key: 'slash', label: '/', tpl: '/', hint: 'Nowy folder' },
  { key: 'dash', label: ' - ', tpl: ' - ', hint: 'Myślnik ze spacjami' },
  { key: 'space', label: '␣', tpl: ' ', hint: 'Spacja' },
  { key: 'lpar', label: '(', tpl: '(' },
  { key: 'rpar', label: ')', tpl: ')' },
];
const BY_KEY = new Map(TILES.map((t) => [t.key, t]));
// Longest fragment first, so " - " wins over " ".
const BY_LENGTH = [...TILES].sort((a, b) => b.tpl.length - a.tpl.length);
export const DEFAULT_TILES = ['artist', 'slash', 'album', 'slash', 'disc', 'nr', 'dash', 'title'];

// Tile keys for a template, or null when it uses anything a tile can't express.
export function parseTiles(template) {
  if (typeof template !== 'string' || !template) return null;
  const keys = [];
  let rest = template;
  while (rest) {
    const tile = BY_LENGTH.find((t) => rest.startsWith(t.tpl));
    if (!tile) return null;
    keys.push(tile.key);
    rest = rest.slice(tile.tpl.length);
  }
  return keys;
}

export function joinTiles(keys) {
  return keys.map((k) => BY_KEY.get(k).tpl).join('');
}

const DRAG_START_PX = 6;

export function tileEditor(initialKeys, onChange) {
  ui.loadCss('template-tiles');
  let uid = 0;
  let items = initialKeys.map((key) => ({ id: ++uid, key }));
  let selected = null;

  const line = el('div', { class: 'tt-line', attrs: { role: 'list', 'aria-label': 'Ułożony szablon' } });
  const moveLeft = ui.button('', () => shift(-1), { kind: 'ghost', title: 'Przesuń w lewo' });
  const moveRight = ui.button('', () => shift(1), { kind: 'ghost', title: 'Przesuń w prawo' });
  moveLeft.append(el('span', { text: '←' }));
  moveRight.append(el('span', { text: '→' }));
  const tools = el('div', { class: 'tt-tools' }, moveLeft, moveRight,
    ui.button('Usuń', () => remove(selected), { kind: 'ghost', iconName: 'trash-2' }));
  const addHint = el('span', { class: 'faint small' });
  const palette = el('div', { class: 'tt-palette' }, TILES.map((t) => {
    const b = chip(t);
    b.addEventListener('click', () => insert(t.key));
    return b;
  }));
  const root = el('div', { class: 'tt' },
    line, tools,
    el('div', { class: 'tt-add' }, el('span', { class: 'tt-label', text: 'Dodaj' }), addHint),
    palette,
    el('p', { class: 'faint small', text: 'Kafelek przeciągniesz myszą albo palcem. Kliknięty kafelek zaznaczysz i przesuniesz strzałkami.' }));

  function chip(tile) {
    const b = el('button', {
      class: `tt-chip ${tile.field ? 'tt-field' : 'tt-sep'}`,
      attrs: { type: 'button', title: tile.hint || null },
    }, el('span', { text: tile.label }));
    if (tile.hint && !tile.field) b.setAttribute('aria-label', tile.hint);
    return b;
  }

  function emit() { onChange(joinTiles(items.map((i) => i.key))); }

  function draw() {
    line.replaceChildren(...items.map((it) => {
      const b = chip(BY_KEY.get(it.key));
      b.dataset.id = String(it.id);
      b.setAttribute('role', 'listitem');
      b.setAttribute('aria-pressed', it.id === selected ? 'true' : 'false');
      b.classList.toggle('tt-sel', it.id === selected);
      const x = el('span', { class: 'tt-x', text: '✕', attrs: { title: 'Usuń', 'aria-hidden': 'true' } });
      x.addEventListener('pointerdown', (e) => e.stopPropagation());
      x.addEventListener('click', (e) => { e.stopPropagation(); remove(it.id); });
      b.append(x);
      b.addEventListener('pointerdown', (e) => startDrag(e, it, b));
      b.addEventListener('keydown', (e) => onKey(e, it));
      return b;
    }));
    tools.hidden = selected === null;
    addHint.textContent = selected === null ? '(na końcu)' : '(za zaznaczonym)';
  }

  function focusItem(id) {
    const node = line.querySelector(`[data-id="${id}"]`);
    if (node) node.focus();
  }

  function insert(key) {
    const it = { id: ++uid, key };
    const at = selected === null ? items.length : items.findIndex((i) => i.id === selected) + 1;
    items.splice(at, 0, it);
    if (selected !== null) selected = it.id;
    draw();
    emit();
  }

  function remove(id) {
    const i = items.findIndex((x) => x.id === id);
    if (i < 0) return;
    items.splice(i, 1);
    if (selected === id) selected = null;
    draw();
    emit();
  }

  function shift(delta) {
    const i = items.findIndex((x) => x.id === selected);
    const j = i + delta;
    if (i < 0 || j < 0 || j >= items.length) return;
    [items[i], items[j]] = [items[j], items[i]];
    draw();
    focusItem(selected);
    emit();
  }

  function onKey(e, it) {
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.preventDefault();
      selected = it.id;
      shift(e.key === 'ArrowLeft' ? -1 : 1);
    } else if (e.key === 'Delete' || e.key === 'Backspace') {
      e.preventDefault();
      remove(it.id);
    }
  }

  // Pointer drag (mouse and touch); a press without movement is a click that toggles the selection.
  function startDrag(e, it, node) {
    if (e.button !== 0) return;
    const sx = e.clientX;
    const sy = e.clientY;
    let ghost = null;
    const move = (ev) => {
      if (!ghost && Math.hypot(ev.clientX - sx, ev.clientY - sy) < DRAG_START_PX) return;
      if (!ghost) {
        ghost = node.cloneNode(true);
        ghost.classList.add('tt-ghost');
        document.body.append(ghost);
      }
      ghost.style.left = `${ev.clientX - 20}px`;
      ghost.style.top = `${ev.clientY - 16}px`;
      const others = [...line.children].filter((c) => c.dataset.id !== String(it.id));
      let target = others.length;
      for (let i = 0; i < others.length; i++) {
        const r = others[i].getBoundingClientRect();
        if (ev.clientY < r.bottom && (ev.clientY < r.top || ev.clientX < r.left + r.width / 2)) { target = i; break; }
      }
      const rest = items.filter((x) => x.id !== it.id);
      rest.splice(target, 0, it);
      if (rest.some((x, i) => x !== items[i])) {
        items = rest;
        draw();
      }
      const current = line.querySelector(`[data-id="${it.id}"]`);
      if (current) current.classList.add('tt-dragging');
    };
    const up = () => {
      removeEventListener('pointermove', move);
      removeEventListener('pointerup', up);
      removeEventListener('pointercancel', up);
      if (ghost) {
        ghost.remove();
        draw();
        emit();
      } else {
        selected = selected === it.id ? null : it.id;
        draw();
        focusItem(it.id);
      }
    };
    addEventListener('pointermove', move);
    addEventListener('pointerup', up);
    addEventListener('pointercancel', up);
  }

  draw();
  return {
    el: root,
    set(keys) {
      items = keys.map((key) => ({ id: ++uid, key }));
      selected = null;
      draw();
    },
  };
}

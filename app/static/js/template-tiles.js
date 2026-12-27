// Filename template built from tiles (user decisions 2026-12-13, docs/decyzje.md): click a palette tile to add it
// or drag it to a place in the template; reorder by dragging or by selecting a tile and using ←/→.
// Used by the "Nazwa pliku" picker in settings.js.
import * as ui from './ui.js';
import { tr } from './i18n.js';

const { el } = ui;

// Field tiles use the same fragments as TEMPLATE_* in app/models.py. padBefore/padAfter: the fragment brings its own
// separator on that side (" (2020)", "1-"), so a neighbouring field does not glue to it.
// A saved template with other fragments (e.g. a bare year or brackets) opens as "Własny" text (parseTiles → null).
export const TILES = [
  { key: 'artist', label: tr('Wykonawca'), tpl: '%(album_artist)s', field: true },
  { key: 'album', label: 'Album', tpl: '%(album)s', field: true },
  { key: 'year_par', label: tr('(Rok)'), tpl: '%(release_year& ({})|)s', field: true, padBefore: true, hint: tr('Spacja i rok w nawiasie; pomijane, gdy rok nieznany') },
  { key: 'disc', label: tr('Płyta'), tpl: '%(disc_number&{}-|)s', field: true, padAfter: true, hint: tr('Numer płyty z myślnikiem, tylko przy albumach wielopłytowych') },
  { key: 'nr', label: tr('Nr'), tpl: '%(track_number)02d', field: true, hint: tr('Numer utworu, dwie cyfry') },
  { key: 'title', label: tr('Tytuł'), tpl: '%(title)s', field: true },
  { key: 'slash', label: '/', tpl: '/', hint: tr('Nowy folder') },
  { key: 'dash', label: ' - ', tpl: ' - ', hint: tr('Myślnik ze spacjami') },
  { key: 'space', label: '␣', tpl: ' ', hint: tr('Spacja') },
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

// Plain-language warnings for a tile template (they never block saving). (assumption) Texts: docs/decyzje.md.
export function templateWarnings(keys) {
  const out = [];
  const has = (k) => keys.includes(k);
  if (!has('title')) {
    out.push(has('nr')
      ? tr('Bez tytułu pliki dostaną same numery zamiast nazw utworów.')
      : tr('Bez tytułu i numeru pliki albumu dostaną te same nazwy.'));
  }
  if (!has('slash')) out.push(tr('Bez „/” wszystkie pliki trafią do jednego folderu.'));
  const glued = new Set();
  for (let i = 1; i < keys.length; i++) {
    const a = BY_KEY.get(keys[i - 1]);
    const b = BY_KEY.get(keys[i]);
    if (a.field && b.field && !a.padAfter && !b.padBefore) {
      const text = tr('{first} i {second} sklejają się w jedno słowo — dodaj znak między nimi.', { first: a.label, second: b.label });
      if (!glued.has(text)) out.push(text);
      glued.add(text);
    }
  }
  const emptyFolder = keys[0] === 'slash' || keys[keys.length - 1] === 'slash'
    || keys.some((k, i) => k === 'slash' && keys[i + 1] === 'slash');
  if (emptyFolder) out.push(tr('Pusty folder w ścieżce.'));
  return out;
}

const DRAG_START_PX = 6;

export function tileEditor(initialKeys, onChange) {
  ui.loadCss('template-tiles');
  let uid = 0;
  let items = initialKeys.map((key) => ({ id: ++uid, key }));
  let selected = null;

  const line = el('div', { class: 'tt-line', attrs: { role: 'list', 'aria-label': tr('Ułożony szablon') } });
  line.dataset.empty = tr('Kliknij albo przeciągnij tu kafelek z palety poniżej.');
  const moveLeft = ui.button('', () => shift(-1), { kind: 'ghost', title: tr('Przesuń w lewo') });
  const moveRight = ui.button('', () => shift(1), { kind: 'ghost', title: tr('Przesuń w prawo') });
  moveLeft.append(el('span', { text: '←' }));
  moveRight.append(el('span', { text: '→' }));
  const tools = el('div', { class: 'tt-tools' }, moveLeft, moveRight,
    ui.button(tr('Usuń'), () => remove(selected), { kind: 'ghost', iconName: 'trash-2' }));
  const addHint = el('span', { class: 'faint small' });
  let dragged = false;
  const paletteRow = (label, tiles) => [
    el('span', { class: 'tt-label', text: label }),
    el('div', { class: 'tt-row', attrs: { role: 'group', 'aria-label': label } }, tiles.map((t) => {
      const b = chip(t);
      b.addEventListener('pointerdown', (e) => startDrag(e, { id: ++uid, key: t.key }, b, true));
      // A drag that ends back on the chip still fires click; only a press without movement adds at the end.
      b.addEventListener('click', () => { if (!dragged) insert(t.key); });
      return b;
    })),
  ];
  const palette = el('div', { class: 'tt-palette' },
    paletteRow(tr('Dane'), TILES.filter((t) => t.field)),
    paletteRow(tr('Znaki'), TILES.filter((t) => !t.field)));
  const warnings = el('ul', { class: 'tt-warns', attrs: { 'aria-live': 'polite' } });
  const root = el('div', { class: 'tt' },
    line, tools,
    el('div', { class: 'tt-add' }, el('span', { class: 'tt-label', text: tr('Dodaj') }), addHint),
    palette,
    el('p', { class: 'faint small', text: tr('Kafelek z palety kliknij albo przeciągnij w wybrane miejsce szablonu. Ułożone kafelki przestawisz przeciąganiem albo zaznaczeniem i strzałkami.') }));

  function chip(tile) {
    const b = el('button', {
      class: `tt-chip ${tile.field ? 'tt-field' : 'tt-sep'}`,
      attrs: { type: 'button', title: tile.hint || null },
    }, el('span', { text: tile.label }));
    if (tile.hint && !tile.field) b.setAttribute('aria-label', tile.hint);
    return b;
  }

  function emit() {
    showWarnings();
    onChange(joinTiles(items.map((i) => i.key)));
  }

  function showWarnings() {
    warnings.replaceChildren(...templateWarnings(items.map((i) => i.key)).map((text) => el('li', {},
      ui.icon('alert'), el('span', { text }))));
  }

  function draw() {
    line.replaceChildren(...items.map((it) => {
      const b = chip(BY_KEY.get(it.key));
      b.dataset.id = String(it.id);
      b.setAttribute('role', 'listitem');
      b.setAttribute('aria-pressed', it.id === selected ? 'true' : 'false');
      b.classList.toggle('tt-sel', it.id === selected);
      const x = el('span', { class: 'tt-x', text: '✕', attrs: { title: tr('Usuń'), 'aria-hidden': 'true' } });
      // No pointerdown handler here: on narrow tiles ("/") a finger lands on the ✕, and the drag must still start.
      x.addEventListener('click', (e) => { e.stopPropagation(); if (!dragged) remove(it.id); });
      b.append(x);
      b.addEventListener('pointerdown', (e) => startDrag(e, it, b));
      b.addEventListener('keydown', (e) => onKey(e, it));
      return b;
    }));
    tools.hidden = selected === null;
    addHint.textContent = selected === null ? tr('(na końcu)') : tr('(za zaznaczonym)');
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

  // Pointer drag (mouse and touch). In the template a press without movement toggles the selection; from the palette
  // (fromPalette) the new tile joins the template only while the pointer is over it, and a press without movement
  // is left to the chip's click handler (same for a press on the ✕).
  function startDrag(e, it, node, fromPalette = false) {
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
      if (fromPalette && !overLine(ev)) {
        if (items.includes(it)) {
          items = items.filter((x) => x !== it);
          draw();
        }
        return;
      }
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
    // An interrupted drag from the palette (e.g. a system gesture on a phone) adds nothing.
    const cancel = () => {
      if (fromPalette) items = items.filter((x) => x !== it);
      up();
    };
    const up = () => {
      removeEventListener('pointermove', move);
      removeEventListener('pointerup', up);
      removeEventListener('pointercancel', cancel);
      if (ghost) {
        ghost.remove();
        draw();
        if (!fromPalette || items.includes(it)) emit();
        dragged = true;
        setTimeout(() => { dragged = false; });
      } else if (!fromPalette && !e.target.closest('.tt-x')) {
        selected = selected === it.id ? null : it.id;
        draw();
        focusItem(it.id);
      }
    };
    addEventListener('pointermove', move);
    addEventListener('pointerup', up);
    addEventListener('pointercancel', cancel);
  }

  // Over the template box, with some slack so a drop on its edge still counts.
  function overLine(ev) {
    const r = line.getBoundingClientRect();
    const m = 12;
    return ev.clientX >= r.left - m && ev.clientX <= r.right + m && ev.clientY >= r.top - m && ev.clientY <= r.bottom + m;
  }

  draw();
  showWarnings();
  return {
    el: root,
    warnings,
    set(keys) {
      items = keys.map((key) => ({ id: ++uid, key }));
      selected = null;
      draw();
      showWarnings();
    },
  };
}

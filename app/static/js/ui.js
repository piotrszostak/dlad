// Shared UI components, screens and extension slots (owner: T15, contract ZADANIA.md 4.8).
// Rule: external data only via textContent / setAttribute; dynamic styles via el.style or classes.
import { tr } from './i18n.js';

// ---------------------------------------------------------------- slots and CSS
const slots = new Map();

export function registerSlot(slot, render) {
  if (!slots.has(slot)) slots.set(slot, []);
  slots.get(slot).push(render);
}

export function renderSlots(slot, container, ctx) {
  for (const render of slots.get(slot) || []) {
    try { render(container, ctx); } catch (err) { console.error(`slot ${slot}`, err); }
  }
}

export function hasSlot(slot) {
  return (slots.get(slot) || []).length > 0;
}

const loadedCss = new Set();
export function loadCss(name) {
  if (loadedCss.has(name)) return;
  loadedCss.add(name);
  const link = document.createElement('link');
  link.rel = 'stylesheet';
  link.href = `/static/css/${name}.css`;
  document.head.append(link);
}

// ---------------------------------------------------------------- screens
// A screen module calls registerScreen(id, {render(container, ctx), onShow?(container), title?}).
// render runs once, on the first visit; the screen element is then kept and only hidden,
// so screen state (and its SSE subscriptions) survives navigation.
export const screens = new Map();
const screenListeners = new Set();

export function registerScreen(id, def) {
  screens.set(id, def);
  for (const fn of screenListeners) fn(id);
}

export function onScreenRegistered(fn) {
  screenListeners.add(fn);
}

// ---------------------------------------------------------------- DOM helpers
const SVG_NS = 'http://www.w3.org/2000/svg';

// el('div', {class: 'a b', text: 'x', attrs: {title: 't'}, on: {click: fn}}, child, ...)
export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  if (props.class) node.className = props.class;
  if (props.text !== undefined && props.text !== null) node.textContent = String(props.text);
  for (const [k, v] of Object.entries(props.attrs || {})) {
    if (v === false || v === null || v === undefined) continue;
    if (k === 'style') throw new Error('use element.style');
    node.setAttribute(k, v === true ? '' : String(v));
  }
  for (const [k, v] of Object.entries(props.on || {})) node.addEventListener(k, v);
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

export function icon(name, cls = 'icon') {
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('class', cls);
  svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS(SVG_NS, 'use');
  use.setAttribute('href', `/static/icons.svg#${name}`);
  svg.append(use);
  return svg;
}

export function clear(node) {
  node.replaceChildren();
  return node;
}

// An icon-only button (no label) gets its title as the accessible name too.
export function button(label, onClick, { kind = '', iconName = null, title = null } = {}) {
  return el('button', {
    class: `btn ${kind}`.trim(),
    attrs: { type: 'button', title, 'aria-label': label ? null : title },
    on: { click: onClick },
  }, iconName ? icon(iconName) : null, label ? el('span', { text: label }) : null);
}

// Only same-origin URLs reach <img src> (CoverCandidate URLs are app URLs).
export function safeUrl(url) {
  return typeof url === 'string' && url.startsWith('/') && !url.startsWith('//') ? url : null;
}

export function img(src, alt = '', cls = '') {
  const node = el('img', { class: cls, attrs: { alt, loading: 'lazy', decoding: 'async' } });
  const url = safeUrl(src);
  if (url) node.src = url;
  return node;
}

// A cover on its way to the library: a grey print that regains its colour from the bottom.
// Keep one element while the progress lasts; a redrawn one would not animate.
export function risingCover() {
  const layers = ['rise-img', 'rise-img rise-color'].map((cls) => el('img', { class: cls, attrs: { alt: '', decoding: 'async' } }));
  const empty = icon('music', 'icon big');
  const fill = el('span', { class: 'rise-fill' }); // shows the progress when there is no cover
  const node = el('span', { class: 'rise' }, fill, empty, ...layers);
  let shown;
  const use = (url) => { for (const layer of layers) { layer.hidden = !url; if (url) layer.src = url; } };
  // thumb, full: app URLs; full true = the full image that belongs to the thumbnail (app/covers.py).
  function show(thumb, full = null) {
    const url = safeUrl(thumb);
    if (url === shown) return;
    shown = url;
    use(url);
    empty.classList.toggle('hidden', !!url);
    fill.hidden = !!url;
    const large = full === true && url ? url.replace(/\/thumb$/, '/full') : safeUrl(full);
    if (!url || !large) return;
    const loader = new Image();
    loader.onload = () => { if (shown === url) use(large); };
    loader.src = large;
  }
  // null: not on its way, plain colours.
  function progress(percent) {
    node.classList.toggle('on', percent !== null);
    layers[1].style.clipPath = `inset(${100 - (percent || 0)}% 0 0 0)`;
    fill.style.clipPath = `inset(${percent < 100 ? 100 - (percent || 0) : 100}% 0 0 0)`; // a finished one is plain again
  }
  progress(null);
  return { el: node, show, progress };
}

// ---------------------------------------------------------------- components

// Row of buttons instead of <select>. options: [{value, label, hint?}].
export function buttonRow(options, value, onChange, { label = null } = {}) {
  const row = el('div', { class: 'btn-row', attrs: { role: 'radiogroup', 'aria-label': label } });
  let current = value;
  const buttons = options.map((opt) => {
    const b = el('button', {
      class: 'btn-seg',
      text: opt.label,
      attrs: { type: 'button', role: 'radio', title: opt.hint || null },
      on: {
        click: () => {
          if (current === opt.value) return;
          set(opt.value);
          onChange(opt.value);
        },
      },
    });
    b.dataset.value = String(opt.value);
    return b;
  });
  function set(v) {
    current = v;
    for (const b of buttons) {
      const on = b.dataset.value === String(v);
      b.classList.toggle('active', on);
      b.setAttribute('aria-checked', on ? 'true' : 'false');
    }
  }
  row.append(...buttons);
  set(value);
  return { el: row, set, get: () => current };
}

export function toggle(label, checked, onChange) {
  const input = el('input', { attrs: { type: 'checkbox', role: 'switch' } });
  input.checked = !!checked;
  input.addEventListener('change', () => onChange(input.checked));
  const node = el('label', { class: 'toggle' }, input, el('span', { class: 'toggle-track' }),
    el('span', { text: label }));
  return { el: node, set: (v) => { input.checked = !!v; }, get: () => input.checked };
}

// Small "i" button with an explanation shown above the page, next to it (works on touch screens, unlike title).
// more: nodes under the text, e.g. links. Returns {el}: place el where the long hint used to be.
// A mouse opens it by hovering; a click, tap or Enter pins it open until a second one, Escape or a click outside.
const INFO_OPEN_MS = 120;
const INFO_CLOSE_MS = 250; // time to carry the pointer across the gap to the bubble
let closeInfo = () => {}; // one explanation at a time
let infoCount = 0;

export function info(text, { label = tr('Wyjaśnienie'), more = [] } = {}) {
  const id = `info-${++infoCount}`;
  const bubble = el('div', { class: 'info-text small', text, attrs: { id, popover: 'manual' } }, ...more);
  const btn = el('button', {
    class: 'btn ghost icon-only info-btn',
    attrs: { type: 'button', 'aria-label': label, 'aria-expanded': 'false', 'aria-controls': id },
  }, icon('info'));
  const node = el('span', { class: 'info' }, btn, bubble);
  let pinned = false;
  let timer = null;
  const isOpen = () => bubble.matches(':popover-open');

  // Beside the button on the right if there is room, otherwise below or above; always inside the window.
  const place = () => {
    const gap = parseFloat(getComputedStyle(bubble).getPropertyValue('--info-gap'));
    const { clientWidth: vw, clientHeight: vh } = document.documentElement;
    const at = btn.getBoundingClientRect();
    bubble.style.maxHeight = '';
    const width = bubble.offsetWidth;
    let height = bubble.offsetHeight;
    const clamp = (v, size, room) => Math.max(gap, Math.min(v, room - size - gap));
    let left;
    let top;
    if (at.right + gap + width <= vw - gap) {
      left = at.right + gap;
      top = clamp(at.top, height, vh);
    } else {
      const below = vh - at.bottom - 2 * gap;
      const above = at.top - 2 * gap;
      const under = height <= below || below >= above;
      if (height > (under ? below : above)) {
        height = under ? below : above;
        bubble.style.maxHeight = `${height}px`;
      }
      left = clamp(at.left + (at.width - width) / 2, width, vw);
      top = under ? at.bottom + gap : at.top - gap - height;
    }
    bubble.style.left = `${left}px`;
    bubble.style.top = `${top}px`;
  };

  const close = () => {
    clearTimeout(timer);
    pinned = false;
    if (isOpen()) bubble.hidePopover();
    btn.setAttribute('aria-expanded', 'false');
    document.removeEventListener('click', outside, true);
    document.removeEventListener('keydown', onKey, true);
    document.removeEventListener('scroll', follow, true);
    window.removeEventListener('resize', follow);
    window.removeEventListener('hashchange', close);
  };
  const open = () => {
    clearTimeout(timer);
    if (isOpen() || !node.isConnected) return;
    closeInfo();
    closeInfo = close;
    bubble.showPopover();
    place();
    btn.setAttribute('aria-expanded', 'true');
    document.addEventListener('click', outside, true);
    document.addEventListener('keydown', onKey, true);
    document.addEventListener('scroll', follow, true);
    window.addEventListener('resize', follow);
    window.addEventListener('hashchange', close);
  };
  const outside = (e) => { if (!node.contains(e.target)) close(); };
  // Capture phase and preventDefault: Escape closes only the bubble, not the modal around it.
  const onKey = (e) => {
    if (e.key !== 'Escape') return;
    if (!isOpen()) { close(); return; } // removed from the page by a redraw
    e.preventDefault();
    e.stopPropagation();
    if (node.contains(document.activeElement)) btn.focus();
    close();
  };
  const follow = (e) => {
    if (e.target === bubble) return;
    const at = btn.getBoundingClientRect();
    if (!isOpen() || at.bottom < 0 || at.top > document.documentElement.clientHeight) close();
    else place();
  };

  const enter = (e) => {
    if (e.pointerType !== 'mouse') return;
    clearTimeout(timer);
    if (!isOpen()) timer = setTimeout(open, INFO_OPEN_MS);
  };
  const leave = (e) => {
    if (e.pointerType !== 'mouse') return;
    clearTimeout(timer);
    if (isOpen() && !pinned) timer = setTimeout(close, INFO_CLOSE_MS);
  };
  for (const part of [btn, bubble]) {
    part.addEventListener('pointerenter', enter);
    part.addEventListener('pointerleave', leave);
  }
  btn.addEventListener('click', () => {
    if (isOpen() && pinned) { close(); return; }
    open();
    clearTimeout(timer);
    pinned = true;
  });
  // Tabbing on past the links must not leave the bubble over what gets the focus.
  node.addEventListener('focusout', (e) => {
    const next = e.relatedTarget;
    if (next && !node.contains(next) && !next.contains(node)) close();
  });
  return { el: node };
}

export function tile({ src = null, title = '', subtitle = '', selected = false, onClick = null }) {
  const node = el('button', {
    class: `tile${selected ? ' selected' : ''}`,
    attrs: { type: 'button' },
    on: onClick ? { click: onClick } : {},
  }, src ? img(src, title, 'tile-img') : el('div', { class: 'tile-img placeholder' }, icon('music')),
  el('span', { class: 'tile-title', text: title }),
  subtitle ? el('span', { class: 'tile-sub', text: subtitle }) : null);
  return node;
}

// Collapsible panel built on <details>. content: Node or () => Node (built on first open).
// note: Node with the current state, shown at the end of the title's line also when closed (class collapsible-note).
export function collapsible(title, content, { open = false, onToggle = null, note = null } = {}) {
  const body = el('div', { class: 'collapsible-body' });
  const node = el('details', { class: 'collapsible' },
    el('summary', {}, note ? el('span', { class: 'collapsible-name' }, el('span', { text: title }), note) : el('span', { text: title }), icon('chevron-down', 'icon chevron')), body);
  let built = false;
  const build = () => {
    if (built) return;
    built = true;
    body.append(typeof content === 'function' ? content() : content);
  };
  node.addEventListener('toggle', () => {
    if (node.open) build();
    if (onToggle) onToggle(node.open);
  });
  if (open) {
    node.open = true;
    build();
  }
  return node;
}

// Modal window (<dialog>). Returns {close}.
export function modal({ title = '', content = null, actions = [], wide = false } = {}) {
  const dialog = el('dialog', { class: `modal${wide ? ' wide' : ''}` });
  const close = () => {
    dialog.close();
    dialog.remove();
  };
  dialog.replaceChildren(...[
    el('header', { class: 'modal-head' }, el('h2', { text: title }),
      button('', close, { kind: 'ghost icon-only', iconName: 'x', title: tr('Zamknij') })),
    el('div', { class: 'modal-body' }, content),
    actions.length ? el('footer', { class: 'modal-foot' }, actions.map((a) =>
      button(a.label, () => { if (a.onClick() !== false) close(); }, { kind: a.kind || '' }))) : null,
  ].filter(Boolean));
  dialog.addEventListener('click', (e) => { if (e.target === dialog) close(); });
  dialog.addEventListener('cancel', (e) => { e.preventDefault(); close(); });
  document.body.append(dialog);
  dialog.showModal();
  return { close, el: dialog };
}

// List loaded page by page when its end scrolls into view.
// fetchPage(cursor) -> {items, next_cursor}; renderItem(item) -> Node; empty: text or () => text.
export function lazyList({ fetchPage, renderItem, empty = tr('Brak pozycji.'), cls = '' }) {
  const list = el('div', { class: `lazy-list ${cls}`.trim() });
  const sentinel = el('div', { class: 'lazy-sentinel' });
  const root = el('div', {}, list, sentinel);
  let cursor = null;
  let done = false;
  let loading = false;
  let observer = null;
  async function more() {
    if (loading || done) return;
    loading = true;
    sentinel.textContent = tr('Wczytywanie…');
    try {
      const page = await fetchPage(cursor);
      for (const item of page.items || []) list.append(renderItem(item));
      cursor = page.next_cursor || null;
      done = !cursor;
      sentinel.textContent = done && !list.childElementCount ? (typeof empty === 'function' ? empty() : empty) : '';
    } catch (err) {
      sentinel.textContent = tr('Nie udało się wczytać listy.');
      done = true;
      console.error(err);
    } finally {
      loading = false;
    }
    if (done && observer) observer.disconnect();
  }
  observer = new IntersectionObserver((entries) => {
    if (entries.some((e) => e.isIntersecting)) more();
  }, { rootMargin: '400px' });
  observer.observe(sentinel);
  const reset = () => {
    list.replaceChildren();
    cursor = null;
    done = false;
    observer.observe(sentinel);
    more();
  };
  return { el: root, reset, more };
}

// Toast notification at the bottom of the screen. kind: '', 'error', 'ok'.
// Every toast hides on its own: timeout in ms, anything else (0, null) means the kind's default.
// Hover or focus inside pauses the countdown. actions: [{ label, onClick }]; action is the one-button form.
const TOAST_DEFAULT_MS = { error: 10000 };
const TOAST_ICONS = { ok: 'check', error: 'alert' };

// title: a bold line above the message; cover: thumbnail instead of the kind's icon.
export function toast(message, { kind = '', timeout = null, action = null, actions = [], title = null, cover = null } = {}) {
  let box = document.getElementById('toasts');
  if (!box) {
    box = el('div', { attrs: { id: 'toasts', role: 'status', 'aria-live': 'polite' } });
    document.body.append(box);
  }
  const node = el('div', { class: `toast ${kind}`.trim() });
  let closed = false;
  let timer = null;
  const close = () => {
    if (closed) return;
    closed = true;
    clearTimeout(timer);
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) { node.remove(); return; }
    node.classList.add('leaving');
    node.addEventListener('animationend', () => node.remove(), { once: true });
    setTimeout(() => node.remove(), 400);
  };

  const buttons = [...(action ? [action] : []), ...actions].map((a) => button(
    a.label, () => { a.onClick(); close(); }, { kind: 'link' },
  ));
  node.append(
    safeUrl(cover) ? img(cover, '', 'toast-cover') : icon(TOAST_ICONS[kind] || 'info', 'icon toast-icon'),
    el('div', { class: 'toast-body' },
      el('span', { class: 'toast-msg' }, title ? el('strong', { text: title }) : null, el('span', { text: message })),
      buttons.length ? el('div', { class: 'toast-actions' }, buttons) : null),
    button('', close, { kind: 'ghost icon-only toast-close', iconName: 'x', title: tr('Zamknij') }),
  );
  box.append(node);

  let remaining = Number.isFinite(timeout) && timeout > 0 ? timeout : (TOAST_DEFAULT_MS[kind] || 5000);
  let startedAt = 0;
  let hovered = false;
  let focused = false;
  const run = () => {
    if (closed || hovered || focused) return;
    startedAt = Date.now();
    timer = setTimeout(close, remaining);
  };
  const pause = () => {
    if (timer === null) return;
    clearTimeout(timer);
    timer = null;
    remaining = Math.max(1000, remaining - (Date.now() - startedAt));
  };
  node.addEventListener('pointerenter', () => { hovered = true; pause(); });
  node.addEventListener('pointerleave', () => { hovered = false; run(); });
  node.addEventListener('focusin', () => { focused = true; pause(); });
  node.addEventListener('focusout', (e) => {
    if (node.contains(e.relatedTarget)) return;
    focused = false;
    run();
  });
  run();
  return close;
}

// == fix: version format ==
// yt-dlp versions are dates: YYYY.MM.DD on GitHub ("2026.12.06"), PEP 440-normalised on PyPI ("2026.12.6");
// nightly builds add a part ("2026.12.10.232943.dev0"). Source: github.com/yt-dlp/yt-dlp/releases and
// pypi.org/project/yt-dlp/#history, checked 2026-12-12. Shown as an ISO date (user decision 2026-12-12,
// docs/decyzje.md); the extra part goes in brackets; anything else is shown unchanged.
export function formatDateVersion(v) {
  const m = typeof v === 'string' ? /^(\d{4})\.(\d{1,2})\.(\d{1,2})(?:\.(.+))?$/.exec(v) : null;
  if (!m || +m[2] < 1 || +m[2] > 12 || +m[3] < 1 || +m[3] > 31) return v;
  const date = `${m[1]}-${m[2].padStart(2, '0')}-${m[3].padStart(2, '0')}`;
  return m[4] ? `${date} (.${m[4]})` : date;
}

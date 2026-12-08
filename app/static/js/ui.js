// Shared UI components and extension slots (owner: T15, contract ZADANIA.md 4.8).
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

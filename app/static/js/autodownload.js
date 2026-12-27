// "Pobieraj bez klikania": one switch shown on two screens (Wklej link, Ustawienia). Kept per browser; the server's
// download_immediately is only the starting value.
const KEY = 'dlad.downloadImmediately';
const listeners = new Set();

export function get(settings = null) {
  const stored = localStorage.getItem(KEY);
  return stored === null ? !!(settings && settings.download_immediately) : stored === '1';
}

export function set(on) {
  localStorage.setItem(KEY, on ? '1' : '0');
  for (const fn of listeners) fn(on);
}

// Returns a function that stops listening.
export function onChange(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

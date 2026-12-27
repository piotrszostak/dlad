// Light or dark look, kept per browser (docs/decyzje.md). A classic script loaded before the styles, not a module:
// modules run after the first paint, so a dark page would flash white on every load.
(() => {
  const KEY = 'dlad.theme'; // 'light' | 'dark'; missing = as in the system
  const system = matchMedia('(prefers-color-scheme: dark)');
  const get = () => {
    const stored = localStorage.getItem(KEY);
    return stored === 'light' || stored === 'dark' ? stored : 'auto';
  };
  const apply = () => {
    const choice = get();
    document.documentElement.dataset.theme = choice === 'auto' ? (system.matches ? 'dark' : 'light') : choice;
  };
  const set = (choice) => {
    if (choice === 'auto') localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, choice);
    apply();
  };
  system.addEventListener('change', apply);
  addEventListener('storage', (e) => { if (e.key === KEY || e.key === null) apply(); }); // changed in another tab
  apply();
  window.dladTheme = { get, set };
})();

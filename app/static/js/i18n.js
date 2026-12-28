// Interface language. Texts are written in Polish in the code and wrapped, as in app/i18n.py:
//   tr('Zapisano {n} plików.', { n })                  translated text; {name} is replaced
//   plural(n, 'plik', 'pliki', 'plików')              the right word form, without the number
// English: /static/locales/en/<area>.json, key = Polish text (plural: 'plik|pliki|plików' -> 'file|files').
// The server picks the language and writes it into <html lang>; changing it reloads the page.
// Write each text as one literal (no '+' inside tr()), so tests/test_i18n.py can find it.
const AREAS = ['common', 'settings', 'download', 'queue', 'library', 'extras', 'folders'];

export const lang = document.documentElement.lang === 'en' ? 'en' : 'pl';

// For dates and numbers: keep the browser's own kind of English (en-US, en-GB, …).
export const locale = lang === 'pl' ? 'pl-PL'
  : (navigator.languages || []).find((l) => /^en\b/i.test(l)) || 'en-GB';

async function loadArea(area) {
  const res = await fetch(`/static/locales/${lang}/${area}.json`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

const catalog = new Map();
if (lang !== 'pl') {
  await Promise.all(AREAS.map(async (area) => {
    try {
      for (const [key, value] of Object.entries(await loadArea(area))) catalog.set(key, value);
    } catch (err) {
      console.error(`translations ${area}`, err); // that area stays in Polish
    }
  }));
}

export function tr(text, params = null) {
  const out = catalog.get(text) ?? text;
  return params ? out.replace(/\{(\w+)\}/g, (m, name) => (name in params ? String(params[name]) : m)) : out;
}

export function plural(n, one, few, many) {
  const forms = catalog.get(`${one}|${few}|${many}`);
  if (forms) return forms.split('|')[n === 1 ? 0 : 1];
  if (n === 1) return one;
  const tens = n % 100;
  return n % 10 >= 2 && n % 10 <= 4 && !(tens >= 12 && tens <= 14) ? few : many;
}

// "3 pliki" / "3 files"
export const counted = (n, one, few, many) => `${n} ${plural(n, one, few, many)}`;

#!/usr/bin/env node
// Spójny wygląd: kolory, odstępy i zaokrąglenia w stylach tylko ze zmiennych w :root.
// Poza :root odrzuca surowy kolor (#hex, rgb()) i px/rem w margin/padding/gap/inset/border-radius innych niż 0 i 1px.
// Sprawdza pliki .css i bloki <style> w .svelte, .vue i .html. Stare miejsca (sprzed narzędzia) są w liście
// wyjątków narzedzia/style-wyjatki.txt i nie blokują; blokują tylko nowe.
// Użycie (z folderu projektu):
//   node narzedzia/style-zmienne.js              cały projekt
//   node narzedzia/style-zmienne.js --bramka     tylko pliki w commicie, w wersji z commitu (.githooks/pre-commit)
//   node narzedzia/style-zmienne.js --wyjatki [folder]   lista wyjątków z obecnego stanu (wypisuje ją na ekran)
// Kod wyjścia: 0 – w porządku, 1 – nowe miejsca, 2 – zły sposób użycia.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { spawnSync } = require('node:child_process');

const PLIK_WYJATKOW = 'narzedzia/style-wyjatki.txt';
const NAGLOWEK_LISTY = [
  '# Stare miejsca w stylach sprzed narzędzia narzedzia/style-zmienne.js: bramka commitu ich nie blokuje.',
  '# Jedna linia na miejsce: plik: właściwość: wartość (kolejność i numery linii nie mają znaczenia).',
  '# Nowe style biorą kolory, odstępy i zaokrąglenia ze zmiennych w :root. Poprawione miejsce można stąd usunąć.',
  '',
].join('\n');
const PODPOWIEDZ = 'użyj zmiennej z :root (albo dopisz nową do skali)';

const SUROWY_KOLOR = /#[0-9a-f]{3,8}\b|\brgba?\(/i;
const WLASCIWOSC_ODSTEPU = /^(scroll-)?(margin|padding|inset)(-|$)|^(row-|column-)?gap$|^border(-[a-z]+)*-radius$/;
const DLUGOSC = /(-?\d*\.?\d+)(px|rem)\b/g;
const ROZSZERZENIA_CSS = new Set(['.css']);
const ROZSZERZENIA_Z_BLOKAMI = new Set(['.svelte', '.vue', '.html', '.htm']);
const POMIJANE_FOLDERY = new Set(['node_modules']);

const plikStylu = plik => {
  const r = path.extname(plik).toLowerCase();
  return ROZSZERZENIA_CSS.has(r) || ROZSZERZENIA_Z_BLOKAMI.has(r);
};

// Treść CSS pliku: .css w całości, z .svelte/.vue/.html tylko wnętrza <style>; reszta zamieniona na spacje,
// żeby numery linii zgadzały się z plikiem.
function cssZPliku(tekst, plik) {
  if (ROZSZERZENIA_CSS.has(path.extname(plik).toLowerCase())) return tekst;
  const wyjscie = tekst.replace(/[^\n]/g, ' ').split('');
  for (const m of tekst.matchAll(/(<style\b[^>]*>)([\s\S]*?)<\/style\s*>/gi)) {
    const start = m.index + m[1].length;
    for (let i = 0; i < m[2].length; i++) wyjscie[start + i] = m[2][i];
  }
  return wyjscie.join('');
}

// Deklaracje „właściwość: wartość” z numerem linii i informacją, czy leżą w bloku :root.
function deklaracje(css) {
  const bezKomentarzy = css.replace(/\/\*[\s\S]*?\*\//g, m => m.replace(/[^\n]/g, ' '));
  const wynik = [];
  const stos = [];
  let fragment = '';
  let poczatek = 0;
  let linia = 1;
  const zamknijDeklaracje = () => {
    const tekst = fragment.trim();
    const dwukropek = tekst.indexOf(':');
    if (stos.length && dwukropek > 0 && !stos[stos.length - 1].startsWith('@')) {
      wynik.push({
        wlasciwosc: tekst.slice(0, dwukropek).trim().toLowerCase(),
        wartosc: tekst.slice(dwukropek + 1).trim().replace(/\s+/g, ' '),
        linia: poczatek,
        wRoot: stos.some(s => s === ':root'),
      });
    }
    fragment = '';
  };
  for (const znak of bezKomentarzy) {
    if (znak === '{') { stos.push(fragment.trim()); fragment = ''; }
    else if (znak === '}') { zamknijDeklaracje(); stos.pop(); }
    else if (znak === ';') zamknijDeklaracje();
    else {
      if (!fragment.trim() && znak.trim()) poczatek = linia;
      fragment += znak;
    }
    if (znak === '\n') linia++;
  }
  return wynik;
}

// Miejsca poza :root z surowym kolorem albo odstępem/zaokrągleniem na sztywno, w kolejności w pliku.
function naruszenia(tekst, plik) {
  if (!plikStylu(plik)) return [];
  const lista = [];
  for (const d of deklaracje(cssZPliku(tekst, plik))) {
    if (d.wRoot || d.wlasciwosc.startsWith('--')) continue;
    const powody = [];
    if (SUROWY_KOLOR.test(d.wartosc)) powody.push('surowy kolor');
    if (WLASCIWOSC_ODSTEPU.test(d.wlasciwosc)) {
      const sztywne = [...d.wartosc.matchAll(DLUGOSC)].filter(([, liczba, jednostka]) =>
        Number(liczba) !== 0 && !(Number(liczba) === 1 && jednostka === 'px'));
      if (sztywne.length) powody.push('odstęp albo zaokrąglenie na sztywno');
    }
    if (!powody.length) continue;
    const deklaracja = `${d.wlasciwosc}: ${d.wartosc}`;
    lista.push({ plik, linia: d.linia, deklaracja, klucz: `${plik}: ${deklaracja}`,
      komunikat: `${plik}:${d.linia}: ${deklaracja} – ${powody.join(', ')}; ${PODPOWIEDZ}` });
  }
  return lista;
}

// Lista wyjątków: klucz „plik: właściwość: wartość” → ile takich miejsc wolno (każda linia to jedno miejsce).
function czytajWyjatki(tekst) {
  const wyjatki = new Map();
  for (const surowa of tekst.split('\n')) {
    const linia = surowa.trim();
    if (!linia || linia.startsWith('#')) continue;
    const i = linia.indexOf(': ');
    const j = i < 0 ? -1 : linia.indexOf(':', i + 2);
    if (j < 0) continue;
    const klucz = `${linia.slice(0, i)}: ${linia.slice(i + 2, j).trim().toLowerCase()}: ${linia.slice(j + 1).trim().replace(/\s+/g, ' ')}`;
    wyjatki.set(klucz, (wyjatki.get(klucz) || 0) + 1);
  }
  return wyjatki;
}

// pliki: [{ plik, tekst }]. Zwraca nowe miejsca i wpisy listy dla tych plików, których już nie ma.
function sprawdz(pliki, wyjatki) {
  const zostalo = new Map(wyjatki);
  const nowe = [];
  for (const { plik, tekst } of pliki) {
    for (const n of naruszenia(tekst, plik)) {
      const ile = zostalo.get(n.klucz) || 0;
      if (ile > 0) zostalo.set(n.klucz, ile - 1);
      else nowe.push(n);
    }
  }
  const sprawdzone = new Set(pliki.map(p => p.plik));
  const nieaktualne = [];
  for (const [klucz, ile] of zostalo) {
    if (sprawdzone.has(klucz.slice(0, klucz.indexOf(': ')))) for (let k = 0; k < ile; k++) nieaktualne.push(klucz);
  }
  return { nowe, nieaktualne };
}

function listaWyjatkow(pliki) {
  return NAGLOWEK_LISTY + pliki.flatMap(({ plik, tekst }) => naruszenia(tekst, plik)).map(n => `${n.klucz}\n`).join('');
}

function git(folder, ...args) {
  const r = spawnSync('git', ['-C', folder, ...args], { maxBuffer: 1 << 28 });
  return r.status === 0 ? r.stdout : null;
}

// Pliki stylów projektu (ścieżki względem folderu, z ukośnikami): z gita (śledzone i nowe, bez ignorowanych),
// a bez gita – z dysku, bez node_modules i ukrytych folderów.
function plikiProjektu(folder) {
  const zGita = git(folder, 'rev-parse', '--is-inside-work-tree') && git(folder, 'ls-files', '-z', '--cached', '--others', '--exclude-standard');
  let lista;
  if (zGita) {
    lista = [...new Set(zGita.toString().split('\0').filter(Boolean))].filter(p => fs.existsSync(path.join(folder, p)));
  } else {
    lista = [];
    (function chodz(wzgl) {
      for (const wpis of fs.readdirSync(path.join(folder, wzgl), { withFileTypes: true })) {
        const p = wzgl ? `${wzgl}/${wpis.name}` : wpis.name;
        if (wpis.isDirectory()) { if (!wpis.name.startsWith('.') && !POMIJANE_FOLDERY.has(wpis.name)) chodz(p); }
        else if (wpis.isFile()) lista.push(p);
      }
    })('');
  }
  return lista.filter(p => plikStylu(p) && !p.split('/').some(c => POMIJANE_FOLDERY.has(c))).sort()
    .map(plik => ({ plik, tekst: fs.readFileSync(path.join(folder, plik), 'utf8') }));
}

// Pliki stylów w commicie (dodane, zmienione, przemianowane) w wersji z indeksu gita.
function plikiWCommicie(folder) {
  const nazwy = git(folder, '-c', 'core.quotePath=false', 'diff', '--cached', '--name-only', '-z', '--diff-filter=ACMR');
  return (nazwy ? nazwy.toString().split('\0').filter(Boolean) : []).filter(plikStylu).sort()
    .map(plik => ({ plik, tekst: (git(folder, 'show', `:${plik}`) || '').toString() }));
}

function wyjatkiProjektu(folder, zIndeksu) {
  const zGita = zIndeksu && git(folder, 'show', `:${PLIK_WYJATKOW}`);
  if (zGita) return czytajWyjatki(zGita.toString());
  const p = path.join(folder, PLIK_WYJATKOW);
  return czytajWyjatki(fs.existsSync(p) ? fs.readFileSync(p, 'utf8') : '');
}

function glowna(argumenty) {
  const [tryb, folderArg] = argumenty;
  if (tryb === '--wyjatki') {
    process.stdout.write(listaWyjatkow(plikiProjektu(path.resolve(folderArg || '.'))));
    return 0;
  }
  if (tryb !== undefined && tryb !== '--bramka') {
    process.stderr.write('Użycie: node narzedzia/style-zmienne.js [--bramka | --wyjatki [folder]]\n');
    return 2;
  }
  const folder = (git('.', 'rev-parse', '--show-toplevel') || '.').toString().trim() || '.';
  const bramka = tryb === '--bramka';
  const pliki = bramka ? plikiWCommicie(folder) : plikiProjektu(folder);
  if (!pliki.length) return 0;
  const { nowe, nieaktualne } = sprawdz(pliki, wyjatkiProjektu(folder, bramka));
  if (nieaktualne.length) {
    process.stdout.write(`Style: ${nieaktualne.length} ${nieaktualne.length === 1 ? 'stare miejsce z listy jest już poprawione' : 'starych miejsc z listy jest już poprawionych'} – można usunąć z ${PLIK_WYJATKOW}:\n`
      + nieaktualne.map(k => `  ${k}\n`).join(''));
  }
  if (!nowe.length) return 0;
  process.stderr.write(`${bramka ? 'Bramka: ' : ''}nowe kolory, odstępy albo zaokrąglenia spoza zmiennych w :root:\n`
    + nowe.map(n => `  ${n.komunikat}\n`).join('')
    + `Stare miejsca sprzed narzędzia są w ${PLIK_WYJATKOW}; nowych tam nie dopisuj bez zgody użytkownika.\n`);
  return 1;
}

module.exports = { PLIK_WYJATKOW, plikStylu, cssZPliku, deklaracje, naruszenia, czytajWyjatki, sprawdz, listaWyjatkow };

if (require.main === module) process.exitCode = glowna(process.argv.slice(2));

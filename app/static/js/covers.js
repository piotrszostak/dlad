// Cover tiles (T18): grid with source and resolution, full-size view, "Wklej adres obrazka",
// "Wgraj własny plik". Slot download.details for the preview; coverGrid / openCoverPicker
// are exported for the Library ("Zmień okładkę", T21). API: app/api/cover_sources.py.
import * as api from './api.js';
import * as ui from './ui.js';
import { tr } from './i18n.js';

const { el, icon } = ui;

const SOURCE_LABELS = {
  coverartarchive: 'Cover Art Archive', musicbrainz: 'Cover Art Archive', itunes: 'iTunes',
  deezer: 'Deezer', ytmusic: 'YouTube Music', youtube: 'YouTube', user: tr('Własna'),
};
const HINT = tr('Okładki z Cover Art Archive, iTunes, Deezera i YouTube; domyślnie pierwsza co najmniej 600×600 według kolejności źródeł z Ustawień. Kliknij kafelek, żeby zobaczyć ją w pełnym rozmiarze.');

ui.loadCss('covers');

const label = (c) => SOURCE_LABELS[c.source] || c.source;
const size = (c) => `${c.width}×${c.height}`;

// Full-size view with "Użyj tej okładki" and "Zamknij".
function openFull(c, onUse, chosen) {
  const actions = [{ label: tr('Zamknij'), onClick: () => {} }];
  if (!chosen) actions.unshift({ label: tr('Użyj tej okładki'), kind: 'primary', onClick: () => { onUse(c.id); } });
  ui.modal({
    title: `${label(c)} · ${size(c)}`,
    content: ui.img(c.full_url, tr('Okładka'), 'full'),
    actions,
    wide: true,
  });
}

function actionTile(iconName, text, onClick) {
  return el('button', { class: 'tile cover-add', attrs: { type: 'button' }, on: { click: onClick } },
    el('span', { class: 'tile-img placeholder' }, icon(iconName)),
    el('span', { class: 'tile-title', text }));
}

function pasteUrl(previewId, onAdded) {
  const input = el('input', {
    class: 'input',
    attrs: { type: 'url', placeholder: 'https://…', 'aria-label': tr('Adres obrazka'), spellcheck: 'false' },
  });
  let busy = false;
  const send = () => {
    const url = input.value.trim();
    if (!url || busy) return false;
    busy = true;
    api.post('/covers/from-url', { url, preview_id: previewId || null })
      .then((r) => { m.close(); onAdded(r.cover); })
      .catch((err) => ui.toast(api.errorMessage(err, tr('Nie udało się pobrać obrazka.')), { kind: 'error' }))
      .finally(() => { busy = false; });
    return false; // closed after the answer
  };
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); send(); } });
  const m = ui.modal({
    title: tr('Wklej adres obrazka'),
    content: el('div', { class: 'cover-url' }, input,
      el('p', { class: 'faint small', text: tr('Aplikacja pobierze obrazek sama i sprawdzi go; plik do 20 MB.') })),
    actions: [{ label: tr('Dodaj'), kind: 'primary', onClick: send }, { label: tr('Anuluj'), onClick: () => {} }],
  });
  input.focus();
}

function uploadFile(previewId, onAdded) {
  const input = el('input', { attrs: { type: 'file', accept: 'image/*', hidden: true } });
  input.addEventListener('change', () => {
    const file = input.files && input.files[0];
    input.remove();
    if (!file) return;
    const form = new FormData();
    form.append('file', file);
    if (previewId) form.append('preview_id', previewId);
    api.post('/covers/upload', form)
      .then((r) => onAdded(r.cover))
      .catch((err) => ui.toast(api.errorMessage(err, tr('Nie udało się wgrać pliku.')), { kind: 'error' }));
  });
  document.body.append(input);
  input.click();
}

// Grid of square tiles. covers: [CoverCandidate]; onUse(id) chooses a cover; onAdded(cover)
// receives a pasted or uploaded one (already added to the preview when previewId is given).
export function coverGrid({ covers, chosen = null, onUse, onAdded, previewId = null }) {
  const grid = el('div', { class: 'cover-tiles' });
  for (const c of covers || []) {
    grid.append(ui.tile({
      src: c.thumb_url,
      title: label(c),
      subtitle: size(c),
      selected: c.id === chosen,
      onClick: () => openFull(c, onUse, c.id === chosen),
    }));
  }
  grid.append(
    actionTile('external-link', tr('Wklej adres obrazka'), () => pasteUrl(previewId, onAdded)),
    actionTile('arrow-up', tr('Wgraj własny plik'), () => uploadFile(previewId, onAdded)),
  );
  return grid;
}

// Library: search covers of an album and let the user pick one. onChoose(id) -> Promise.
export function openCoverPicker({ artist, album, mbReleaseId = null, chosen = null, onChoose }) {
  const body = el('div', { class: 'cover-picker' },
    el('p', { class: 'muted' }, icon('loader', 'icon spin'), el('span', { text: tr('Szukam okładek…') })));
  const m = ui.modal({ title: tr('Zmień okładkę'), content: body, wide: true });
  const use = (id) => {
    Promise.resolve(onChoose(id)).then(() => m.close()).catch(() => {});
  };
  let found = [];
  const show = () => body.replaceChildren(coverGrid({
    covers: found, chosen, onUse: use, onAdded: (c) => { found = [...found, c]; use(c.id); },
  }));
  api.post('/covers/search', { artist, album, mb_release_id: mbReleaseId })
    .then((r) => { found = r.covers || []; show(); })
    .catch((err) => {
      ui.toast(api.errorMessage(err, tr('Nie udało się wyszukać okładek.')), { kind: 'error' });
      show();
    });
  return m;
}

function renderSlot(container, ctx) {
  const p = ctx.preview;
  if (!p || p.layout === 'playlist' || !p.tracks || !p.tracks.length) return;
  const choose = (id) => ctx.patch({ cover: id }).catch(() => {});
  const head = el('h3', { class: 'cover-head' }, icon('image'), el('span', { text: tr('Okładka') }), ui.info(HINT).el);
  container.append(el('div', { class: 'field covers' }, head, coverGrid({
    covers: p.covers,
    chosen: p.chosen_cover,
    previewId: p.id,
    onUse: choose,
    onAdded: (c) => choose(c.id),
  })));
}

ui.registerSlot('download.details', renderSlot);

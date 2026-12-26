// T19: channel tiles (slot download.link), album in one video (download.preview),
// SponsorBlock in "Szczegóły" (download.details). External data only via textContent.
import * as ui from './ui.js';
import { tr, counted } from './i18n.js';

const { el, icon, button } = ui;
const KIND_LABELS = { album: 'Album', single: tr('Singiel'), release: tr('Wydanie') };

function seconds(s) {
  const total = Math.round(s || 0);
  if (total < 60) return `${total} s`;
  const rest = total % 60;
  return rest ? `${Math.floor(total / 60)} min ${rest} s` : `${total / 60} min`;
}

// ---------------------------------------------------------------- channel (download.link)
// Selected tiles go to the link box as one link per line: download.js turns every line into
// its own preview (the slot context has no other way to add previews).
function openPreviews(urls) {
  const box = document.querySelector('.link-bar textarea');
  if (!box) return false;
  box.value = urls.join('\n');
  box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
  return true;
}

function renderChannel(container, { url, api }) {
  ui.loadCss('channel');
  const panel = el('section', { class: 'ch-panel', attrs: { 'aria-label': tr('Kanał') } });
  const close = button('', () => ui.clear(container), { kind: 'ghost icon-only', iconName: 'x', title: tr('Zamknij') });
  panel.append(el('div', { class: 'ch-head' }, icon('loader', 'icon spin'),
    el('span', { class: 'ch-title', text: tr('Wczytywanie albumów i singli z kanału…') }), close));
  container.append(panel);

  api.post('/channels', { url }).then((data) => {
    if (panel.isConnected) showItems(container, panel, data);
  }).catch((err) => {
    if (!panel.isConnected) return;
    ui.clear(panel).append(el('div', { class: 'ch-head' }, icon('alert'),
      el('span', { class: 'ch-title', text: api.errorMessage(err, tr('Nie udało się odczytać kanału.')) }), close));
  });
}

function showItems(container, panel, data) {
  const items = data.items || [];
  const chosen = new Set();
  const kinds = [...new Set(items.map((i) => i.kind))];
  let filter = 'all';

  const grid = el('div', { class: 'ch-grid' });
  const go = button('', () => {
    const urls = items.filter((i) => chosen.has(i.id)).map((i) => i.url);
    if (urls.length && openPreviews(urls)) ui.clear(container);
  }, { kind: 'primary', iconName: 'download' });
  const all = button(tr('Zaznacz widoczne'), () => {
    const visible = shown();
    const every = visible.every((i) => chosen.has(i.id));
    for (const i of visible) { if (every) chosen.delete(i.id); else chosen.add(i.id); }
    draw();
  }, { kind: 'ghost small' });

  const shown = () => items.filter((i) => filter === 'all' || i.kind === filter);
  function draw() {
    ui.clear(grid);
    for (const item of shown()) {
      const sub = [KIND_LABELS[item.kind] || tr('Wydanie'), item.year].filter(Boolean).join(' · ');
      const tile = ui.tile({
        src: item.cover, title: item.title, subtitle: sub, selected: chosen.has(item.id),
        onClick: () => {
          if (chosen.has(item.id)) chosen.delete(item.id); else chosen.add(item.id);
          draw();
        },
      });
      tile.setAttribute('aria-pressed', chosen.has(item.id) ? 'true' : 'false');
      tile.title = item.title;
      grid.append(tile);
    }
    go.querySelector('span')?.remove();
    go.append(el('span', { text: chosen.size ? tr('Otwórz podgląd ({size})', { size: chosen.size }) : tr('Zaznacz albumy') }));
    go.disabled = chosen.size === 0;
  }

  const tools = el('div', { class: 'ch-tools' });
  if (kinds.length > 1) {
    const options = [{ value: 'all', label: tr('Wszystko') },
      ...kinds.map((k) => ({ value: k, label: k === 'album' ? tr('Albumy') : k === 'single' ? tr('Single') : tr('Wydania') }))];
    tools.append(ui.buttonRow(options, filter, (v) => { filter = v; draw(); }, { label: tr('Rodzaj') }).el);
  }
  tools.append(all);

  const name = data.name ? `${data.name}: ` : '';
  ui.clear(panel).append(
    el('div', { class: 'ch-head' }, icon('library'),
      el('span', { class: 'ch-title', text: `${name}${counted(items.length, 'album lub singiel', 'albumy i single', 'albumów i singli')}` }),
      ui.info(tr('Zaznacz kafelki. Każdy zaznaczony album otworzy się jako osobny podgląd.'), { label: tr('Jak pobrać z kanału') }).el,
      button('', () => ui.clear(container), { kind: 'ghost icon-only', iconName: 'x', title: tr('Zamknij') })),
    tools, grid, el('div', { class: 'ch-actions' }, go));
  draw();
}

ui.registerSlot('download.link', renderChannel);

// ---------------------------------------------------------------- chapters (download.preview)
ui.registerSlot('download.preview', (container, { preview }) => {
  const chapters = (preview.tracks || []).filter((t) => t.origin === 'chapter');
  if (!chapters.length) return;
  ui.loadCss('channel');
  container.append(el('div', { class: 'ch-note small muted' }, icon('film'),
    el('span', { text: tr('Album w jednym filmie: {chapters}, każdy jako osobny utwór.', { chapters: counted(chapters.length, 'rozdział', 'rozdziały', 'rozdziałów') }) }),
    ui.info(tr('Film pobiera się raz, a rozdziały są z niego wycinane bez ponownego kodowania, więc jakość się nie zmienia.'),
      { label: tr('Jak działają rozdziały') }).el));
});

// ---------------------------------------------------------------- SponsorBlock (download.details)
ui.registerSlot('download.details', (container, { preview, api }) => {
  const sb = preview.sources && preview.sources.youtube && preview.sources.youtube.sponsorblock;
  const fromVideo = (preview.tracks || []).filter((t) => t.origin === 'video' || t.origin === 'chapter');
  if (!sb || !fromVideo.length) return;
  ui.loadCss('channel');
  const box = el('div', { class: 'sb-box' });
  const toggle = ui.toggle('SponsorBlock', sb.enabled, async (on) => {
    try {
      await api.put(`/sponsorblock/${encodeURIComponent(preview.id)}`, { enabled: on });
    } catch (err) {
      toggle.set(!on);
      ui.toast(api.errorMessage(err, tr('Nie udało się zapisać zmiany.')), { kind: 'error' });
    }
  });
  box.append(el('div', { class: 'sb-head' }, toggle.el,
    ui.info(tr('Wycina z filmu fragmenty oznaczone w bazie SponsorBlock: reklamy, wstępy, zakończenia, rozmowy i inne fragmenty bez muzyki. Kategorie wybierasz w Ustawieniach.'),
      { label: tr('Co robi SponsorBlock') }).el));

  let status;
  if (sb.status === 'pending') status = tr('Sprawdzam fragmenty do wycięcia…');
  else if (sb.status === 'error') status = tr('SponsorBlock nie odpowiedział. Fragmenty zostaną sprawdzone przy pobieraniu.');
  else if (!sb.total_s) status = tr('Brak fragmentów do wycięcia.');
  else status = sb.enabled ? tr('Zostanie wyciętych {time}.', { time: seconds(sb.total_s) })
    : tr('Po włączeniu zostałoby wyciętych {time}.', { time: seconds(sb.total_s) });
  box.append(el('p', { class: 'small muted', text: status }));

  const cuts = sb.cuts || {};
  const cutTracks = fromVideo.filter((t) => (cuts[t.key] || 0) >= 1);
  if (cutTracks.length && fromVideo.length > 1) {
    box.append(el('ul', { class: 'sb-list small' }, ...cutTracks.map((t) => el('li', {},
      el('span', { class: 'sb-name', text: t.title }), el('span', { class: 'faint', text: `−${seconds(cuts[t.key])}` })))));
  }
  container.append(box);
});

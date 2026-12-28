// T19: channel wall (slot download.link), album in one video (download.preview),
// SponsorBlock in "Popraw" (download.details). External data only via textContent.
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

// While a channel is open it takes the whole screen: the link box and the downloads step aside (channel.css).
function renderChannel(container, { url, api }) {
  ui.loadCss('channel');
  const panel = el('section', { class: 'ch-panel', attrs: { 'aria-label': tr('Kanał') } });
  const close = () => button(tr('Zamknij kanał'), () => ui.clear(container), { kind: 'link', iconName: 'x' });
  panel.append(el('p', { class: 'ch-wait muted', attrs: { role: 'status' } }, icon('loader', 'icon spin'),
    el('span', { text: tr('Wczytywanie albumów i singli z kanału…') })), el('div', {}, close()));
  container.append(panel);

  api.post('/channels', { url }).then((data) => {
    if (panel.isConnected) showItems(container, panel, data, close());
  }).catch((err) => {
    if (!panel.isConnected) return;
    ui.clear(panel).append(el('p', { class: 'warn-line' }, icon('alert'),
      el('span', { text: api.errorMessage(err, tr('Nie udało się odczytać kanału.')) })), el('div', {}, close()));
  });
}

function showItems(container, panel, data, close) {
  const items = data.items || [];
  const boxes = new Map(); // item id -> checkbox; the tiles stay, a filter only hides them
  const tiles = new Map();
  const kinds = [...new Set(items.map((i) => i.kind))];
  let filter = 'all';
  const shown = () => items.filter((i) => filter === 'all' || i.kind === filter);

  const go = button('…', () => {
    const urls = items.filter((i) => boxes.get(i.id).checked).map((i) => i.url);
    if (urls.length && openPreviews(urls)) ui.clear(container);
  }, { kind: 'primary ch-go', iconName: 'check' });
  const all = button('…', () => {
    const visible = shown();
    const every = visible.every((i) => boxes.get(i.id).checked);
    for (const i of visible) boxes.get(i.id).checked = !every;
    refresh();
  }, { kind: 'link' });

  function refresh() {
    const visible = shown();
    for (const i of items) tiles.get(i.id).hidden = !visible.includes(i);
    const count = items.filter((i) => boxes.get(i.id).checked).length;
    go.lastChild.textContent = count ? tr('Otwórz podgląd ({size})', { size: count }) : tr('Zaznacz albumy');
    go.disabled = count === 0;
    all.lastChild.textContent = visible.length && visible.every((i) => boxes.get(i.id).checked) ? tr('Odznacz widoczne') : tr('Zaznacz widoczne');
  }

  const grid = el('div', { class: 'ch-grid' }, items.map((item) => {
    const box = el('input', { attrs: { type: 'checkbox' }, on: { change: refresh } });
    boxes.set(item.id, box);
    const tile = el('label', { class: 'ch-tile' },
      el('span', { class: 'ch-cover' }, item.cover ? ui.img(item.cover) : icon('music', 'icon big')),
      el('span', { class: 'ch-caption' }, box, el('span', {}, el('strong', { text: item.title }),
        el('span', { class: 'small muted', text: [KIND_LABELS[item.kind] || tr('Wydanie'), item.year].filter(Boolean).join(', ') }))));
    tiles.set(item.id, tile);
    return tile;
  }));

  const tools = el('div', { class: 'ch-tools' });
  if (kinds.length > 1) {
    const options = [{ value: 'all', label: tr('Wszystko') },
      ...kinds.map((k) => ({ value: k, label: k === 'album' ? tr('Albumy') : k === 'single' ? tr('Single') : tr('Wydania') }))];
    tools.append(ui.buttonRow(options, filter, (v) => { filter = v; refresh(); }, { label: tr('Rodzaj') }).el);
  }
  tools.append(all, go);

  ui.clear(panel).append(
    el('div', { class: 'ch-head' }, el('div', {}, el('h1', { class: 'dl-title', text: data.name || tr('Kanał') }),
      el('p', { class: 'muted', text: counted(items.length, 'album lub singiel', 'albumy i single', 'albumów i singli') })), close),
    el('p', { class: 'small muted', text: tr('Zaznacz okładki. Każdy zaznaczony album otworzy się jako osobny podgląd.') }),
    tools, grid);
  refresh();
  window.scrollTo(0, 0);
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

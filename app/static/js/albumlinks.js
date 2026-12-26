// Links from a finished job to its library album (fix/queue): "W bibliotece" and "Otwórz folder"
// in the queue and in the "Pobrano album" toast. job.album_id: app/jobs.py docstring.
import * as api from './api.js';
import * as ui from './ui.js';
import { tr } from './i18n.js';

// app.js routes by the part before the first '/', so the album id goes after it.
export function libraryAlbumHash(albumId) {
  return `#/library/album/${encodeURIComponent(albumId)}`;
}

export function showInLibrary(albumId) {
  location.hash = libraryAlbumHash(albumId);
}

// POST /library/{id}/open works in native mode only; in a container (409 container_mode) the
// folder path is copied instead, like the album card in library.js.
export async function openAlbumFolder(albumId) {
  const id = encodeURIComponent(albumId);
  try {
    await api.post(`/library/${id}/open`);
  } catch (err) {
    if (api.errorCode(err) !== 'container_mode') {
      ui.toast(api.errorMessage(err, tr('Nie udało się otworzyć folderu.')), { kind: 'error' });
      return;
    }
    try {
      const album = await api.get(`/library/${id}`);
      await copyPath(album.folder_path);
    } catch (e) {
      ui.toast(api.errorMessage(e, tr('Nie udało się odczytać folderu albumu.')), { kind: 'error' });
    }
  }
}

async function copyPath(path) {
  try {
    await navigator.clipboard.writeText(path);
    ui.toast(tr('Skopiowano ścieżkę folderu.'), { kind: 'ok', timeout: 2500 });
  } catch {
    ui.modal({ title: tr('Skopiuj ścieżkę'), content: ui.el('code', { class: 'lib-path', text: path }) });
  }
}

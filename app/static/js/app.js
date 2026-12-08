// Entry point (owner: T15). Loads modules from a fixed list; a missing file is silent.
export const MODULES = ['download', 'queue', 'settings', 'library', 'covers', 'channel', 'update'];

export const loaded = {};
await Promise.all(MODULES.map(async (name) => {
  try {
    loaded[name] = await import(`./${name}.js`);
  } catch (err) {
    if (!String(err).includes('Failed to fetch')) console.warn(`module ${name}`, err);
  }
}));

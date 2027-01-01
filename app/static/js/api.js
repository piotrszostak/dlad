// API client with CSRF token and SSE client (owner: T15).
import { tr } from './i18n.js';

function csrfToken() {
  const m = document.cookie.match(/(?:^|; )dlad_csrf=([^;]+)/);
  return m ? decodeURIComponent(m[1]) : '';
}

export async function request(method, path, body) {
  const opts = { method, headers: {}, credentials: 'same-origin' };
  if (method !== 'GET') opts.headers['X-CSRF-Token'] = csrfToken();
  if (body instanceof FormData) opts.body = body;
  else if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(`/api${path}`, opts);
  } catch (err) {
    throw Object.assign(new Error('network'), { status: 0, data: null, cause: err });
  }
  const type = res.headers.get('content-type') || '';
  const data = type.includes('json') ? await res.json() : await res.text();
  if (!res.ok) throw Object.assign(new Error(`HTTP ${res.status}`), { status: res.status, data });
  return data;
}

export const get = (path) => request('GET', path);
export const post = (path, body) => request('POST', path, body);
export const put = (path, body) => request('PUT', path, body);
export const patch = (path, body) => request('PATCH', path, body);
export const del = (path) => request('DELETE', path);

// Error body is {"detail": {"code", "message_pl"}} (FastAPI) or {"code", "message_pl"}.
function errorDetail(err) {
  const d = err && err.data;
  if (!d || typeof d !== 'object') return {};
  return d.detail && typeof d.detail === 'object' ? d.detail : d;
}

export function errorCode(err) {
  return errorDetail(err).code || null;
}

// Editions to pick from, sent with the code "choose_release" (app/library.py ChooseRelease).
export function errorReleases(err) {
  return errorDetail(err).releases || [];
}

export function errorMessage(err, fallback = tr('Coś poszło nie tak.')) {
  if (err && err.status === 0) return tr('Brak połączenia z aplikacją.');
  const msg = errorDetail(err).message_pl;
  return typeof msg === 'string' && msg ? msg : fallback;
}

// SSE: one EventSource for all topics (GET /api/events?topics=a,b). Every message is
// unnamed; its data is JSON {"topic", "type", "data"} (app/api/events.py).
const handlers = new Map(); // topic -> Set(handler(type, data, topic))
let source = null;
let reopenTimer = null;
let retryMs = 1000;

function matches(pattern, topic) {
  return pattern === topic || (pattern.endsWith(':*') && topic.startsWith(pattern.slice(0, -1)));
}

function dispatch(msg) {
  for (const [pattern, set] of handlers) {
    if (!matches(pattern, msg.topic)) continue;
    for (const fn of set) {
      try { fn(msg.type, msg.data, msg.topic); } catch (err) { console.error('sse handler', err); }
    }
  }
}

function open() {
  clearTimeout(reopenTimer);
  reopenTimer = null;
  if (source) source.close();
  source = null;
  const topics = [...handlers.keys()];
  if (!topics.length) return;
  const es = new EventSource(`/api/events?topics=${encodeURIComponent(topics.join(','))}`);
  source = es;
  es.onopen = () => { retryMs = 1000; };
  es.onmessage = (e) => {
    let msg;
    try { msg = JSON.parse(e.data); } catch { return; }
    if (msg && typeof msg.topic === 'string') dispatch(msg);
  };
  es.onerror = () => {
    // The browser retries by itself while CONNECTING; a CLOSED stream needs a new one.
    if (es.readyState === EventSource.CLOSED && source === es) {
      reopenTimer = setTimeout(open, retryMs);
      retryMs = Math.min(retryMs * 2, 15000);
    }
  };
}

function scheduleOpen() {
  clearTimeout(reopenTimer);
  reopenTimer = setTimeout(open, 50); // batch several subscribe/unsubscribe calls
}

export function subscribe(topic, handler) {
  if (!handlers.has(topic)) {
    handlers.set(topic, new Set());
    scheduleOpen();
  }
  handlers.get(topic).add(handler);
  return () => {
    const set = handlers.get(topic);
    if (!set) return;
    set.delete(handler);
    if (!set.size) {
      handlers.delete(topic);
      scheduleOpen();
    }
  };
}

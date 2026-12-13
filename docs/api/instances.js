// NeoOS Cloud gateway for the Podroid VPS API.
//
// The browser talks only to this function; the node address and API token stay
// in the deployment environment. Without NEOOS_BACKEND_URL it fails closed.
//
// Caller authentication: every non-OPTIONS request must carry a Supabase
// access token (Authorization: Bearer <jwt>) from a signed-in site session.
// The token is verified against the Supabase Auth API before anything else —
// including the backend_not_configured fallback — so reconnecting the Podroid
// backend never exposes container control to anonymous callers.
//
// Allowed surface:
//   GET    /api/instances                    -> list + live stats
//   POST   /api/instances                    -> create a guest container
//   POST   /api/instances/cleanup            -> remove every expired guest
//   POST   /api/instances/{id}/start|stop|reboot|exec|extend
//   DELETE /api/instances/{id}               -> destroy (protected ids refused)

// The phone backend can take 10+ seconds to answer (it gathers docker stats
// on a phone), and the proxy below waits up to 55s for it. Without an
// explicit maxDuration the function is killed at the platform default long
// before that, so /cloud can never see the real backend.
export const config = { maxDuration: 60 };

const SLUG = '[a-zA-Z0-9][a-zA-Z0-9_.-]{1,63}';
const COLLECTION = /^\/api\/instances$/;
const CLEANUP = /^\/api\/instances\/cleanup$/;
const ITEM = new RegExp('^/api/instances/' + SLUG + '$');
const ACTION = new RegExp('^/api/instances/' + SLUG + '/(start|stop|reboot|exec|extend)$');
const KNOWN_PATHS = [COLLECTION, CLEANUP, ITEM, ACTION];
const ROUTES = [
  { method: 'GET', path: COLLECTION },
  { method: 'POST', path: COLLECTION },
  { method: 'POST', path: CLEANUP },
  { method: 'POST', path: ACTION },
  { method: 'DELETE', path: ITEM }
];

// Supabase project that issues the site login sessions (docs/auth.js).
// The publishable key is a public browser key; it only identifies the project
// to the Auth API — the caller's own JWT is what gets verified.
const SUPABASE_URL = (process.env.SUPABASE_URL || 'https://tqsppgvcudzpyqviikbg.supabase.co').trim().replace(/\/+$/, '');
const SUPABASE_ANON_KEY = 'sb_publishable_T4BL6XgVWiKKZm0DFqIQAw_eIPQBuNz';

// Only the site itself (Vercel + the GitHub Pages mirror of docs/) may call
// this gateway cross-origin.
const ALLOWED_ORIGINS = [
  'https://neoos-2.vercel.app',
  'https://gw140427-rgb.github.io'
];

function allowedMethods(path) {
  const methods = ROUTES.filter((route) => route.path.test(path)).map((route) => route.method);
  return Array.from(new Set(methods)).concat('OPTIONS').join(', ');
}

function cors(res) {
  res.setHeader('Access-Control-Allow-Methods', 'GET, POST, DELETE, OPTIONS');
  res.setHeader('Access-Control-Allow-Headers', 'Content-Type, Accept, Authorization');
  res.setHeader('Access-Control-Max-Age', '86400');
}

// Echo the request origin only when it is one of the site's own origins;
// anything else gets no Access-Control-Allow-Origin and the browser blocks it.
function applyCorsOrigin(req, res) {
  const origin = String((req.headers && req.headers.origin) || '');
  res.setHeader('Vary', 'Origin');
  if (ALLOWED_ORIGINS.includes(origin)) {
    res.setHeader('Access-Control-Allow-Origin', origin);
  }
}

// Verify the caller's Supabase access token with the Auth API.
// Returns the user object for a live session, null for anything else.
async function verifyCaller(req) {
  const header = String((req.headers && req.headers.authorization) || '');
  const match = /^Bearer\s+(.+)$/i.exec(header);
  if (!match) return null;
  const token = match[1].trim();
  if (!token) return null;
  try {
    const response = await fetch(`${SUPABASE_URL}/auth/v1/user`, {
      headers: { Authorization: `Bearer ${token}`, apikey: SUPABASE_ANON_KEY },
      redirect: 'error'
    });
    if (!response.ok) return null;
    const user = await response.json();
    return user && user.id ? user : null;
  } catch (err) {
    return null;
  }
}

function bearerToken(req) {
  const header = String((req.headers && req.headers.authorization) || '');
  const match = /^Bearer\s+(.+)$/i.exec(header);
  return match ? match[1].trim() : '';
}

// A valid JWT is not enough: a banned account must be refused by the API too,
// not only hidden in the UI. The lookup uses the caller's own token (RLS), and
// fails open on a database hiccup so an outage never locks everyone out.
async function callerBanned(caller, accessToken) {
  if (!caller || !caller.id || !accessToken) return false;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 3000);
  try {
    const url = `${SUPABASE_URL}/rest/v1/profiles?id=eq.${encodeURIComponent(caller.id)}&select=banned_until,banned_forever&limit=1`;
    const response = await fetch(url, {
      headers: { apikey: SUPABASE_ANON_KEY, Authorization: `Bearer ${accessToken}`, Accept: 'application/json' },
      signal: controller.signal,
      redirect: 'error'
    });
    if (!response.ok) return false;
    const rows = await response.json();
    const row = Array.isArray(rows) ? rows[0] : null;
    if (!row) return false;
    if (row.banned_forever === true) return true;
    return Boolean(row.banned_until && new Date(row.banned_until).getTime() > Date.now());
  } catch (err) {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

function validCreateBody(text) {
  let body;
  try {
    body = JSON.parse(text || '{}');
  } catch (err) {
    return null;
  }
  if (!body || typeof body !== 'object' || Array.isArray(body)) return null;
  if (typeof body.name !== 'string' || !/^[a-zA-Z0-9][a-zA-Z0-9_.-]{1,30}$/.test(body.name)) return null;
  if (!['ubuntu', 'debian', 'alpine'].includes(body.os)) return null;
  if (body.instance_type !== undefined && (typeof body.instance_type !== 'string' || body.instance_type.length > 32)) return null;
  if (body.volume_gb !== undefined && (!Number.isInteger(body.volume_gb) || body.volume_gb < 1 || body.volume_gb > 64)) return null;
  if (body.ssh_public_key !== undefined && (typeof body.ssh_public_key !== 'string' || body.ssh_public_key.length > 1024)) return null;
  return body;
}

function bodyText(req) {
  if (req.body !== undefined && req.body !== null) {
    return typeof req.body === 'string' ? req.body : JSON.stringify(req.body);
  }
  return '';
}

export default async function handler(req, res) {
  res.setHeader('Cache-Control', 'no-store');
  cors(res);
  applyCorsOrigin(req, res);

  const method = (req.method || 'GET').toUpperCase();
  if (method === 'OPTIONS') {
    res.setHeader('Allow', 'GET, POST, DELETE, OPTIONS');
    return res.status(204).end();
  }

  // Every real call needs a signed-in site session — no exceptions, so the
  // local-engine fallback signal below is only ever revealed to signed-in
  // users and anonymous probes learn nothing about the backend state.
  const caller = await verifyCaller(req);
  if (!caller) {
    res.setHeader('WWW-Authenticate', 'Bearer');
    return res.status(401).json({
      error: 'session_unauthorized',
      message: '로그인이 필요합니다. 사이트에서 로그인한 뒤 다시 시도해 주세요.'
    });
  }
  if (await callerBanned(caller, bearerToken(req))) {
    return res.status(403).json({
      error: 'account_banned',
      message: '이용이 정지된 계정이에요. 서버를 조작할 수 없습니다.'
    });
  }

  const BACKEND_URL = (process.env.NEOOS_BACKEND_URL || '').trim().replace(/\/+$/, '');
  const TOKEN = (process.env.NEOOS_API_TOKEN || '').trim();

  if (!BACKEND_URL) {
    // GET degrades to 200: the API is up, the phone backend is just offline.
    // The /cloud page keys its local-engine fallback off the error field.
    return res.status(method === 'GET' ? 200 : 503).json({
      error: 'backend_not_configured',
      message: 'Set NEOOS_BACKEND_URL in the deployment environment.'
    });
  }

  const rawPath = (req.url || '/api/instances').split('?')[0];
  const path = rawPath.replace(/\/+$/, '') || '/';
  if (!KNOWN_PATHS.some((known) => known.test(path))) {
    return res.status(404).json({ error: 'not_found' });
  }
  const route = ROUTES.find((candidate) => candidate.method === method && candidate.path.test(path));
  if (!route) {
    res.setHeader('Allow', allowedMethods(path));
    return res.status(405).json({ error: 'method_not_allowed' });
  }

  let text = '';
  if (method === 'POST') {
    text = bodyText(req);
    if (COLLECTION.test(path) && !validCreateBody(text)) {
      return res.status(400).json({
        error: 'invalid_payload',
        message: 'name(2~31자), os(ubuntu|debian|alpine), volume_gb(1~64)만 허용됩니다.'
      });
    }
    const contentType = String((req.headers && req.headers['content-type']) || '');
    if (!/^application\/json(;|$)/i.test(contentType)) {
      return res.status(415).json({ error: 'unsupported_media_type' });
    }
  }

  const headers = { Accept: 'application/json' };
  if (TOKEN) headers.Authorization = `Bearer ${TOKEN}`;
  if (text) headers['Content-Type'] = 'application/json';
  const init = { method, headers, redirect: 'error', body: text || undefined };
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 55 * 1000);
  init.signal = controller.signal;

  try {
    const response = await fetch(`${BACKEND_URL}${path}`, init);
    const responseText = await response.text();
    // Distinct from backend_not_configured (env unset, a permanent
    // config state): the backend is configured but unreachable right
    // now — phone asleep, tunnel down. The console keeps showing the
    // last real list for this code instead of dropping to practice
    // mode and making real servers vanish.
    const localFallback = () => res.status(method === 'GET' ? 200 : 503).json({
      error: 'backend_unreachable',
      message: 'Podroid 백엔드에 연결할 수 없어요.'
    });
    // A JSON body means the real backend answered: pass its status and
    // payload through untouched, errors included (capacity_full,
    // docker_error, container_not_found, ...). Translating those into
    // backend_not_configured made the console report the wrong problem —
    // and for actions it even faked a local-mode success. Only a non-JSON
    // body (ngrok's HTML error page when the phone is offline) becomes
    // the local-engine fallback signal.
    let parsed = null;
    try {
      parsed = JSON.parse(responseText);
    } catch (err) {
      parsed = null;
    }
    if (!parsed || typeof parsed !== 'object') return localFallback();
    res.setHeader('Content-Type', 'application/json');
    return res.status(response.status).send(responseText);
  } catch (err) {
    const timedOut = err && (err.name === 'AbortError' || err.name === 'TimeoutError');
    if (method === 'GET') {
      return res.status(200).json({
        error: 'backend_unreachable',
        message: 'Podroid 백엔드에 연결할 수 없어요.'
      });
    }
    return res.status(timedOut ? 504 : 502).json({
      error: timedOut ? 'backend_timeout' : 'backend_gateway_error',
      message: timedOut ? '백엔드 응답이 너무 늦었습니다.' : 'Podroid 백엔드에 연결하지 못했습니다.'
    });
  } finally {
    clearTimeout(timer);
  }
}

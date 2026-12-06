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
//
// Sub-paths never reach this file as a file on Vercel (a function only owns
// its exact path), so vercel.json rewrites /api/instances/(.*) here with the
// rest of the path in the __path query. Depending on the routing layer the
// original path may still be in req.url; both shapes are accepted below.

const REWRITE_HINT = '__path';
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
  if (typeof body.name !== 'string' || !/^[a-zA-Z0-9][a-zA-Z0-9_.-]{1,63}$/.test(body.name)) return null;
  if (!['ubuntu', 'debian', 'alpine'].includes(body.os)) return null;
  if (body.instance_type !== undefined && (typeof body.instance_type !== 'string' || body.instance_type.length > 32)) return null;
  if (body.volume_gb !== undefined && (!Number.isInteger(body.volume_gb) || body.volume_gb < 1 || body.volume_gb > 64)) return null;
  return body;
}

// The sub-path that the vercel.json rewrite appends as ?__path=… .
// Anything that does not look like a plain path (spaces, dots-only, encoded
// separators) is left as-is so the strict KNOWN_PATHS check below refuses it
// instead of forwarding it to the backend.
function subPathHint(req, search) {
  let value = '';
  try {
    value = new URLSearchParams(search || '').get(REWRITE_HINT) || '';
  } catch (err) {
    value = '';
  }
  if (!value && req.query && typeof req.query === 'object') {
    const fromQuery = req.query[REWRITE_HINT];
    if (Array.isArray(fromQuery)) value = fromQuery[0] || '';
    else if (typeof fromQuery === 'string') value = fromQuery;
  }
  let decoded = String(value || '');
  try {
    decoded = decodeURIComponent(decoded);
  } catch (err) {
    // 잘못된 % 인코딩은 그대로 두고 아래 경로 검사에서 거절한다.
  }
  return decoded.replace(/^\/+|\/+$/g, '');
}

// Effective gateway path: the URL's own path when it already names a sub-path,
// otherwise the rewrites' hint. GET/POST on the bare collection keeps meaning
// "list/create" so a dropped hint can never turn cleanup into a new guest.
function requestPath(req) {
  const raw = String((req && req.url) || '/api/instances');
  const cut = raw.indexOf('?');
  const pathname = cut === -1 ? raw : raw.slice(0, cut);
  const search = cut === -1 ? '' : raw.slice(cut + 1);
  const clean = (pathname || '/').replace(/\/+$/, '') || '/';
  if (clean !== '/api/instances') return clean;
  const hint = subPathHint(req, search);
  return hint ? `/api/instances/${hint}` : clean;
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
      error: 'unauthorized',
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

  const path = requestPath(req);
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
        message: 'name(2~64자), os(ubuntu|debian|alpine), volume_gb(1~64)만 허용됩니다.'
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
    const localFallback = () => res.status(method === 'GET' ? 200 : 503).json({
      error: 'backend_not_configured',
      message: 'Podroid 백엔드에 연결할 수 없어. 콘솔이 로컬 엔진으로 전환합니다.'
    });
    if (!responseText.trim()) return localFallback();
    let parsed;
    try {
      parsed = JSON.parse(responseText);
    } catch (err) {
      return localFallback();
    }
    // Wrong or rotated API token: tell the operator plainly instead of
    // pretending the backend is missing (and never answer 401 here, which the
    // console would read as an expired site login).
    if (response.status === 401 || response.status === 403) {
      return res.status(502).json({
        error: 'backend_auth_failed',
        message: '서버가 접속 토큰을 거부했어요. NEOOS_API_TOKEN 값을 확인해 주세요.'
      });
    }
    // A real answer from the backend (capacity_full, protected_container,
    // docker_error, …) is forwarded as-is so the console can explain it. Only
    // transport failures and non-JSON answers degrade to the local engine.
    if (!response.ok && !(parsed && typeof parsed === 'object' && typeof parsed.error === 'string')) {
      return localFallback();
    }
    res.setHeader('Content-Type', 'application/json');
    return res.status(response.status).send(responseText);
  } catch (err) {
    const timedOut = err && (err.name === 'AbortError' || err.name === 'TimeoutError');
    if (method === 'GET') {
      return res.status(200).json({
        error: 'backend_not_configured',
        message: 'Podroid 백엔드에 연결할 수 없어. 콘솔이 로컬 엔진으로 전환합니다.'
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

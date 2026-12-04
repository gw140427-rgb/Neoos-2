/**
 * NeoOS · 서버리스 함수 공용 HTTP 도구 (요청 파싱 · JSON 응답 · CORS)
 *
 * /api/instances.js 와 같은 규칙을 쓴다: 사이트 오리진에서 온 호출만 허용하고,
 * 응답은 항상 no-store JSON. 비밀 키는 어디에도 내보내지 않는다.
 */

export const SITE_ORIGINS = Object.freeze([
  'https://neoos-2.vercel.app',
  'https://gw140427-rgb.github.io'
]);

export function env(name) {
  const value = process.env[name];
  return typeof value === 'string' ? value.trim() : '';
}

export function header(req, name) {
  const headers = (req && req.headers) || {};
  const raw = headers[name] || headers[name.toLowerCase()];
  if (Array.isArray(raw)) return String(raw[0] || '').trim();
  return typeof raw === 'string' ? raw.trim() : '';
}

export function originAllowed(req) {
  const origin = header(req, 'origin');
  if (!origin) return true; // 같은 오리진 fetch·서버 간 호출은 Origin 이 없다
  if (SITE_ORIGINS.includes(origin)) return true;
  // Vercel 미리보기 배포(*.vercel.app)는 열어 둔다 — 사이트 자신의 빌드라서.
  try {
    const host = new URL(origin).host.toLowerCase();
    return /\.vercel\.app$/.test(host);
  } catch (err) {
    return false;
  }
}

export function applyCors(req, res) {
  const origin = header(req, 'origin');
  res.setHeader('Vary', 'Origin');
  if (origin && originAllowed(req)) res.setHeader('Access-Control-Allow-Origin', origin);
  res.setHeader('Access-Control-Allow-Methods', 'GET, POST, DELETE, OPTIONS');
  res.setHeader('Access-Control-Allow-Headers', 'Content-Type, Accept, Authorization');
  res.setHeader('Access-Control-Max-Age', '86400');
}

export function json(res, status, payload) {
  res.setHeader('Content-Type', 'application/json; charset=utf-8');
  res.setHeader('Cache-Control', 'no-store');
  res.status(status).json(payload);
  return res;
}

/** 요청 본문을 문자열로 돌려준다. Vercel 은 JSON 을 파싱해 두기도 하고 아닐 때도 있다. */
export function rawBody(req) {
  if (req.body === undefined || req.body === null) return '';
  if (typeof req.body === 'string') return req.body;
  if (Buffer.isBuffer(req.body)) return req.body.toString('utf8');
  try {
    return JSON.stringify(req.body);
  } catch (err) {
    return '';
  }
}

/** JSON 본문 파싱. {error:'BAD_JSON'} 또는 {body} 를 돌려준다. */
export function parseJson(req) {
  const body = req.body;
  if (body && typeof body === 'object' && !Buffer.isBuffer(body)) {
    if (Array.isArray(body)) return { error: 'BAD_BODY' };
    return { body };
  }
  const text = rawBody(req);
  if (!text) return { body: {} };
  try {
    const parsed = JSON.parse(text);
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return { error: 'BAD_BODY' };
    return { body: parsed };
  } catch (err) {
    return { error: 'BAD_JSON' };
  }
}

export function requestPath(req) {
  const raw = String((req && req.url) || '/');
  return raw.split('?')[0].replace(/\/+$/, '') || '/';
}

export function clientIp(req) {
  const forwarded = header(req, 'x-forwarded-for');
  if (forwarded) return forwarded.split(',')[0].trim();
  const real = header(req, 'x-real-ip');
  return real || 'unknown';
}

/** 아주 단순한 메모리 버킷 (익명 남용 방지용). 인스턴스가 살아 있는 동안만 센다. */
export function createRateLimiter({ limit, windowMs, now = () => Date.now() }) {
  const buckets = new Map();
  return function hit(key) {
    const at = now();
    const bucket = buckets.get(key);
    if (!bucket || bucket.resetAt <= at) {
      buckets.set(key, { count: 1, resetAt: at + windowMs });
      return { allowed: true, remaining: limit - 1, resetAt: at + windowMs };
    }
    if (bucket.count >= limit) {
      return { allowed: false, remaining: 0, resetAt: bucket.resetAt };
    }
    bucket.count += 1;
    return { allowed: true, remaining: limit - bucket.count, resetAt: bucket.resetAt };
  };
}

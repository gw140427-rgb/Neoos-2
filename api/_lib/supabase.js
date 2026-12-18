/**
 * NeoOS · Supabase 서버 도우미 (service_role 전용 경로)
 *
 * - verifyUser(): 브라우저가 보낸 Supabase access token(JWT)을 Auth API 로 확인한다.
 * - rpc():        security definer 함수를 service_role 키로 호출한다 (한도 차감 · 리딤 · 업그레이드).
 * - selectOne():  사용자 한 명의 플랜/사용량 행을 읽는다.
 *
 * service_role 키는 여기(서버)에서만 쓰고 응답·로그·클라이언트 코드에는 절대 넣지 않는다.
 * 키가 없으면 ready=false 이고, 부르는 쪽이 "미리보기 모드"로 떨어진다.
 */

import { env } from './http.js';

// instances.js 와 같은 Supabase 프로젝트. 공개 키(anon)는 브라우저 공개용이라 기본값으로 둔다.
const DEFAULT_URL = 'https://tqsppgvcudzpyqviikbg.supabase.co';
const DEFAULT_ANON_KEY = 'sb_publishable_T4BL6XgVWiKKZm0DFqIQAw_eIPQBuNz';

export function dbConfig() {
  const url = (env('SUPABASE_URL') || DEFAULT_URL).replace(/\/+$/, '');
  const serviceKey = env('SUPABASE_SERVICE_ROLE_KEY');
  const anonKey = env('SUPABASE_ANON_KEY') || DEFAULT_ANON_KEY;
  return {
    url,
    anonKey,
    serviceKey,
    ready: Boolean(serviceKey),
    source: env('SUPABASE_URL') ? 'env' : 'default'
  };
}

function timeout(ms) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), ms);
  return { signal: controller.signal, clear: () => clearTimeout(timer) };
}

/** Authorization: Bearer <jwt> 를 Supabase Auth API 로 확인한다. */
export async function verifyUser(req) {
  const raw = String((req && req.headers && req.headers.authorization) || '');
  const match = /^Bearer\s+(.+)$/i.exec(raw);
  if (!match) return null;
  const token = match[1].trim();
  if (!token) return null;
  const { url, anonKey } = dbConfig();
  const t = timeout(8000);
  try {
    const response = await fetch(`${url}/auth/v1/user`, {
      headers: { Authorization: `Bearer ${token}`, apikey: anonKey },
      redirect: 'error',
      signal: t.signal
    });
    if (!response.ok) return null;
    const user = await response.json();
    if (!user || !user.id) return null;
    return { id: user.id, email: user.email || null };
  } catch (err) {
    return null;
  } finally {
    t.clear();
  }
}

function serviceHeaders(extra) {
  const { serviceKey } = dbConfig();
  return Object.assign(
    {
      apikey: serviceKey,
      Authorization: `Bearer ${serviceKey}`,
      'Content-Type': 'application/json',
      Accept: 'application/json'
    },
    extra || {}
  );
}

/**
 * PostgREST RPC 호출. 반환: {ok, status, data, error}
 * error 는 {code, message} 로 정리해서 그대로 응답에 쓰지 않고 서버 로그용으로만 둔다.
 */
export async function rpc(name, args, { ms = 8000 } = {}) {
  const config = dbConfig();
  if (!config.ready) return { ok: false, status: 0, data: null, error: { code: 'not_configured', message: '플랜 저장소가 아직 연결되지 않았어.' } };
  const t = timeout(ms);
  try {
    const response = await fetch(`${config.url}/rest/v1/rpc/${encodeURIComponent(name)}`, {
      method: 'POST',
      headers: serviceHeaders({ Prefer: 'return=representation' }),
      body: JSON.stringify(args || {}),
      redirect: 'error',
      signal: t.signal
    });
    const text = await response.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch (err) {
      data = null;
    }
    if (!response.ok) {
      const detail = (data && (data.message || data.hint)) || text.slice(0, 300);
      return {
        ok: false,
        status: response.status,
        data: null,
        error: { code: (data && data.code) || 'rpc_failed', message: String(detail || '').slice(0, 300) }
      };
    }
    return { ok: true, status: response.status, data, error: null };
  } catch (err) {
    const aborted = err && (err.name === 'AbortError' || err.code === 'ABORT_ERR');
    return { ok: false, status: 0, data: null, error: { code: aborted ? 'timeout' : 'unreachable', message: String((err && err.message) || err).slice(0, 300) } };
  } finally {
    t.clear();
  }
}

/** PostgREST INSERT. 반환: {ok, status, data, error}
 * service_role 키로 넣으므로 RLS 정책을 우회한다. 익명 INSERT 정책이 없어도 된다. */
export async function insertRow(table, row, { ms = 8000 } = {}) {
  const config = dbConfig();
  if (!config.ready) return { ok: false, status: 0, data: null, error: { code: 'not_configured', message: '플랜 저장소가 아직 연결되지 않았어.' } };
  const t = timeout(ms);
  try {
    const response = await fetch(`${config.url}/rest/v1/${encodeURIComponent(table)}`, {
      method: 'POST',
      headers: serviceHeaders({ Prefer: 'return=representation' }),
      body: JSON.stringify(row),
      redirect: 'error',
      signal: t.signal
    });
    const text = await response.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch (err) {
      data = null;
    }
    if (!response.ok) {
      const detail = (data && (data.message || data.hint)) || text.slice(0, 300);
      return {
        ok: false,
        status: response.status,
        data: null,
        error: { code: (data && data.code) || 'insert_failed', message: String(detail || '').slice(0, 300) }
      };
    }
    const rows = Array.isArray(data) ? data : data ? [data] : [];
    return { ok: true, status: response.status, data: rows[0] || null, error: null };
  } catch (err) {
    const aborted = err && (err.name === 'AbortError' || err.code === 'ABORT_ERR');
    return { ok: false, status: 0, data: null, error: { code: aborted ? 'timeout' : 'unreachable', message: String((err && err.message) || err).slice(0, 300) } };
  } finally {
    t.clear();
  }
}

/** 테이블에서 조건에 맞는 행을 여러 개 읽는다(목록용). 반환: {ok, status, data: rows[], error} */
export async function selectRows(table, query, { ms = 8000 } = {}) {
  const config = dbConfig();
  if (!config.ready) return { ok: false, status: 0, data: null, error: { code: 'not_configured', message: '플랜 저장소가 아직 연결되지 않았어.' } };
  const t = timeout(ms);
  try {
    const response = await fetch(`${config.url}/rest/v1/${table}?${query}`, {
      headers: serviceHeaders(),
      redirect: 'error',
      signal: t.signal
    });
    const text = await response.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch (err) {
      data = null;
    }
    if (!response.ok) {
      const detail = (data && (data.message || data.hint)) || text.slice(0, 300);
      return { ok: false, status: response.status, data: null, error: { code: (data && data.code) || 'select_failed', message: String(detail || '').slice(0, 300) } };
    }
    const rows = Array.isArray(data) ? data : data ? [data] : [];
    return { ok: true, status: response.status, data: rows, error: null };
  } catch (err) {
    const aborted = err && (err.name === 'AbortError' || err.code === 'ABORT_ERR');
    return { ok: false, status: 0, data: null, error: { code: aborted ? 'timeout' : 'unreachable', message: String((err && err.message) || err).slice(0, 300) } };
  } finally {
    t.clear();
  }
}

/** 테이블에서 조건에 맞는 행 하나를 읽는다. */
export async function selectOne(table, query, { ms = 8000 } = {}) {
  const config = dbConfig();
  if (!config.ready) return { ok: false, status: 0, data: null, error: { code: 'not_configured', message: '플랜 저장소가 아직 연결되지 않았어.' } };
  const t = timeout(ms);
  try {
    const response = await fetch(`${config.url}/rest/v1/${table}?${query}`, {
      headers: serviceHeaders(),
      redirect: 'error',
      signal: t.signal
    });
    const text = await response.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch (err) {
      data = null;
    }
    if (!response.ok) {
      const detail = (data && (data.message || data.hint)) || text.slice(0, 300);
      return { ok: false, status: response.status, data: null, error: { code: (data && data.code) || 'select_failed', message: String(detail || '').slice(0, 300) } };
    }
    const rows = Array.isArray(data) ? data : data ? [data] : [];
    return { ok: true, status: response.status, data: rows[0] || null, error: null };
  } catch (err) {
    const aborted = err && (err.name === 'AbortError' || err.code === 'ABORT_ERR');
    return { ok: false, status: 0, data: null, error: { code: aborted ? 'timeout' : 'unreachable', message: String((err && err.message) || err).slice(0, 300) } };
  } finally {
    t.clear();
  }
}

/** 테이블의 행을 PATCH 로 고친다(예: 활성 → 비활성). 반환: {ok, status, data: 고친 행 하나|null, error} */
export async function updateRow(table, query, patch, { ms = 8000 } = {}) {
  const config = dbConfig();
  if (!config.ready) return { ok: false, status: 0, data: null, error: { code: 'not_configured', message: '플랜 저장소가 아직 연결되지 않았어.' } };
  const t = timeout(ms);
  try {
    const response = await fetch(`${config.url}/rest/v1/${table}?${query}`, {
      method: 'PATCH',
      headers: serviceHeaders({ Prefer: 'return=representation' }),
      body: JSON.stringify(patch || {}),
      redirect: 'error',
      signal: t.signal
    });
    const text = await response.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch (err) {
      data = null;
    }
    if (!response.ok) {
      const detail = (data && (data.message || data.hint)) || text.slice(0, 300);
      return { ok: false, status: response.status, data: null, error: { code: (data && data.code) || 'update_failed', message: String(detail || '').slice(0, 300) } };
    }
    const rows = Array.isArray(data) ? data : data ? [data] : [];
    return { ok: true, status: response.status, data: rows[0] || null, error: null };
  } catch (err) {
    const aborted = err && (err.name === 'AbortError' || err.code === 'ABORT_ERR');
    return { ok: false, status: 0, data: null, error: { code: aborted ? 'timeout' : 'unreachable', message: String((err && err.message) || err).slice(0, 300) } };
  } finally {
    t.clear();
  }
}

/** user_plans · usage_windows 를 함께 읽어 한 덩어리로 돌려준다. */
export async function loadEntitlements(userId) {
  const [planRow, usageRow] = await Promise.all([
    selectOne('user_plans', `select=*&user_id=eq.${encodeURIComponent(userId)}&limit=1`),
    selectOne('usage_windows', `select=*&user_id=eq.${encodeURIComponent(userId)}&limit=1`)
  ]);
  return {
    ok: planRow.ok && usageRow.ok,
    plan: planRow.data,
    usage: usageRow.data,
    error: planRow.error || usageRow.error || null
  };
}

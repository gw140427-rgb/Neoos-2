/**
 * NeoOS · /api/pro — Pro 인증(리딤 코드) 등록 · 관리자 발급/목록/폐기
 *
 * 외부 결제·계좌·PG 없이 동작한다. 카드 결제는 없다.
 *
 *   GET  /api/pro
 *        → Free / Pro 한도 비교와 코드 저장소 상태 (비밀 없음)
 *   POST /api/pro { action: "redeem", code }                       (로그인 사용자)
 *        → 코드를 확인해 이 계정을 paid(Pro) 로 바꾼다. 코드는 사용 횟수만큼 소진된다.
 *   POST /api/pro { action: "issue", days, reset_tickets, max_uses, expires_at?, note?, code? } (관리자)
 *        → 새 Pro 인증 코드 한 개 발급
 *   POST /api/pro { action: "list" }                               (관리자)
 *        → 발급한 코드 목록 (최신순 200개, 상태 포함)
 *   POST /api/pro { action: "revoke", code }                       (관리자)
 *        → 코드 비활성화(폐기). 이미 등록한 사용자의 Pro 는 그대로 남는다.
 *
 * 저장소
 *   · Supabase 가 연결돼 있으면(SUPABASE_SERVICE_ROLE_KEY) public.redeem_codes 표와
 *     public.redeem_code() 함수(SQL)가 활성·만료·사용 횟수·중복 사용을 확인하고 기록한다.
 *   · NEOOS_PRO_CODES / NEOOS_REDEEM_CODES 환경변수에 적은 코드는 표 없이도 쓸 수 있는 0원 경로다
 *     (대신 사용 횟수는 계정당 1회로만 막는다).
 *   · Supabase 가 없는 로컬/테스트 환경에서는 503 + 안내 메시지로 정직하게 끝난다 (가짜 성공 없음).
 *
 * 관리자 확인: 기존 /admin 과 같은 public.admins 표를 service_role 로 조회해 판단한다.
 * service_role 키는 서버에서만 쓰고 응답·로그에 넣지 않는다.
 */

import { env, json, applyCors, originAllowed, parseJson, requestPath } from './_lib/http.js';
import { dbConfig, verifyUser, rpc, insertRow, selectRows, selectOne, updateRow } from './_lib/supabase.js';
import {
  MAX_CODE_LENGTH,
  normalizeCode,
  generateProCode,
  parseEnvProCodes,
  validateIssueInput,
  codeStatus,
  proCatalog
} from './_lib/pro.js';

export const config = { maxDuration: 30 };

const ACTIONS = ['redeem', 'issue', 'list', 'revoke'];

function unauthorized(res) {
  res.setHeader('WWW-Authenticate', 'Bearer');
  return json(res, 401, {
    error: 'unauthorized',
    message: 'Pro 인증은 로그인이 필요해. 사이트에서 GitHub 또는 이메일로 로그인한 뒤 다시 시도해줘.'
  });
}

function notConfigured(res) {
  return json(res, 503, {
    error: 'pro_not_configured',
    message: 'Pro 인증 코드 저장소가 아직 연결되지 않았어. 운영자가 SUPABASE_SERVICE_ROLE_KEY 를 설정하면 바로 쓸 수 있어.',
    missing: ['SUPABASE_SERVICE_ROLE_KEY']
  });
}

function tableMissing(res, error) {
  if (error && (error.code === '42P01' || error.code === 'PGRST205')) {
    return json(res, 503, {
      error: 'pro_table_missing',
      message: 'Pro 인증 코드 표가 아직 없어. supabase/migrations/20261204_plans_usage_billing.sql 을 Supabase 에서 실행해줘.'
    });
  }
  return null;
}

/** 환경변수 코드: NEOOS_PRO_CODES 와 기존 NEOOS_REDEEM_CODES 를 함께 본다. */
function envCodes() {
  return parseEnvProCodes(env('NEOOS_PRO_CODES') + ',' + env('NEOOS_REDEEM_CODES'));
}

function handleCatalog(res) {
  const db = dbConfig();
  return json(res, 200, proCatalog({
    codeEngine: db.ready ? 'supabase' : 'preview',
    envCodeCount: envCodes().size
  }));
}

async function handleRedeem(req, res, body) {
  const raw = normalizeCode(body.code);
  if (!raw) {
    return json(res, 400, { error: 'code_required', message: 'Pro 인증 코드를 입력해줘.' });
  }
  if (raw.length > MAX_CODE_LENGTH) {
    return json(res, 400, { error: 'code_too_long', message: 'Pro 인증 코드가 너무 길어.' });
  }

  const user = await verifyUser(req);
  if (!user) return unauthorized(res);
  if (!dbConfig().ready) return notConfigured(res);

  // 1) 환경변수 코드 (표에 넣지 않고 배포만으로 쓰는 0원 경로)
  const envCode = envCodes().get(raw.toLowerCase());
  if (envCode) {
    const result = await rpc('grant_paid', {
      p_user_id: user.id,
      p_days: envCode.days,
      p_reset_tickets: envCode.reset_tickets,
      p_source: 'redeem:env',
      p_external_id: 'env:' + envCode.code.toLowerCase()
    });
    if (!result.ok) {
      return json(res, 502, { error: 'redeem_failed', message: '코드는 맞는데 플랜을 저장하지 못했어. 잠시 뒤에 다시 시도해줘.' });
    }
    if (result.data && result.data.already_redeemed) {
      return json(res, 409, {
        error: 'already_redeemed',
        message: '이미 사용한 코드야. 계정마다 한 번만 쓸 수 있어.',
        plan: result.data.plan || 'paid'
      });
    }
    return json(res, 200, Object.assign({ ok: true, plan: 'paid', code_source: 'env' }, result.data || {}));
  }

  // 2) Supabase public.redeem_codes 표 — redeem_code() 가 활성·만료·횟수·중복을 확인하고 소진한다.
  const result = await rpc('redeem_code', { p_user_id: user.id, p_code: raw });
  if (!result.ok) {
    if (result.error && (result.error.code === '42883' || result.error.code === 'PGRST202')) {
      return json(res, 503, {
        error: 'pro_table_missing',
        message: 'Pro 인증 코드 함수가 아직 없어. supabase/migrations/20261204_plans_usage_billing.sql 을 Supabase 에서 실행해줘.'
      });
    }
    return json(res, 502, { error: 'redeem_failed', message: '코드 확인에 실패했어. 잠시 뒤에 다시 시도해줘.' });
  }
  const data = result.data || {};
  if (data.ok === false) {
    const reason = data.error || 'invalid_code';
    if (reason === 'expired' || reason === 'exhausted' || reason === 'inactive') {
      return json(res, 409, {
        error: 'code_unavailable',
        reason,
        message:
          reason === 'expired'
            ? '기간이 지난 코드야.'
            : reason === 'exhausted'
              ? '사용 횟수를 다 쓴 코드야.'
              : '폐기됐거나 지금은 쓸 수 없는 코드야.'
      });
    }
    if (reason === 'already_redeemed') {
      return json(res, 409, { error: 'already_redeemed', message: '이미 사용한 코드야. 계정마다 한 번만 쓸 수 있어.' });
    }
    return json(res, 404, { error: 'invalid_code', message: '그런 코드는 없어. 철자를 확인해줘.' });
  }
  return json(res, 200, Object.assign({ ok: true, plan: 'paid', code_source: 'supabase' }, data));
}

/** 로그인 + 관리자(public.admins) 확인. 통과하면 user 를 돌려주고, 아니면 응답을 끝내고 null. */
async function requireAdmin(req, res) {
  const user = await verifyUser(req);
  if (!user) {
    unauthorized(res);
    return null;
  }
  if (!dbConfig().ready) {
    notConfigured(res);
    return null;
  }
  const check = await selectOne('admins', `select=user_id&user_id=eq.${encodeURIComponent(user.id)}&limit=1`);
  if (!check.ok) {
    json(res, 502, { error: 'admin_check_failed', message: '관리자 확인에 실패했어. 잠시 뒤에 다시 시도해줘.' });
    return null;
  }
  if (!check.data) {
    json(res, 403, { error: 'admin_required', message: '관리자만 쓸 수 있는 기능이야.' });
    return null;
  }
  return user;
}

async function handleIssue(req, res, body) {
  const admin = await requireAdmin(req, res);
  if (!admin) return res;

  const checked = validateIssueInput(body, Date.now());
  if (!checked.ok) {
    return json(res, 400, { error: checked.error, message: checked.message });
  }
  const value = checked.value;
  const generated = !value.code;
  let lastError = null;

  for (let attempt = 0; attempt < (generated ? 3 : 1); attempt += 1) {
    const code = value.code || generateProCode();
    const row = {
      code,
      plan: 'paid',
      days: value.days,
      reset_tickets: value.reset_tickets,
      max_uses: value.max_uses,
      expires_at: value.expires_at,
      note: value.note || null,
      active: true
    };
    const inserted = await insertRow('redeem_codes', row);
    if (inserted.ok) {
      const saved = Object.assign({ used_count: 0, active: true }, row, inserted.data || {});
      return json(res, 201, { ok: true, created: true, code: Object.assign({}, saved, { status: codeStatus(saved) }) });
    }
    lastError = inserted.error || {};
    const duplicate = inserted.status === 409 || lastError.code === '23505';
    if (duplicate && generated) continue; // 무작위 충돌이면 새 코드로 한 번 더
    if (duplicate) {
      return json(res, 409, { error: 'code_exists', message: '이미 같은 코드가 있어. 다른 코드를 정해줘.' });
    }
    const missing = tableMissing(res, lastError);
    if (missing) return missing;
    return json(res, 502, { error: 'issue_failed', message: '코드를 저장하지 못했어. 잠시 뒤에 다시 시도해줘.' });
  }
  return json(res, 502, { error: 'issue_failed', message: '코드를 저장하지 못했어. 잠시 뒤에 다시 시도해줘.' });
}

async function handleList(req, res) {
  const admin = await requireAdmin(req, res);
  if (!admin) return res;

  const result = await selectRows('redeem_codes', 'select=*&order=created_at.desc&limit=200');
  if (!result.ok) {
    const missing = tableMissing(res, result.error);
    if (missing) return missing;
    return json(res, 502, { error: 'list_failed', message: '코드 목록을 불러오지 못했어. 잠시 뒤에 다시 시도해줘.' });
  }
  const now = Date.now();
  const codes = (result.data || []).map((row) =>
    Object.assign({}, row, {
      used_count: Number(row.used_count) || 0,
      max_uses: Number(row.max_uses) || 1,
      reset_tickets: Number(row.reset_tickets) || 0,
      days: Number(row.days) || 0,
      active: row.active !== false,
      status: codeStatus(row, now)
    })
  );
  return json(res, 200, { ok: true, code_engine: 'supabase', count: codes.length, codes });
}

async function handleRevoke(req, res, body) {
  const admin = await requireAdmin(req, res);
  if (!admin) return res;

  const code = normalizeCode(body.code);
  if (!code) {
    return json(res, 400, { error: 'code_required', message: '폐기할 코드를 알려줘.' });
  }
  if (code.length > MAX_CODE_LENGTH) {
    return json(res, 400, { error: 'code_too_long', message: '코드가 너무 길어.' });
  }

  // 대소문자 구분 없이 찾는다 (저장된 표기를 그대로 쓴다).
  const found = await selectOne('redeem_codes', `select=*&code=ilike.${encodeURIComponent(code)}&limit=1`);
  if (!found.ok) {
    const missing = tableMissing(res, found.error);
    if (missing) return missing;
    return json(res, 502, { error: 'revoke_failed', message: '코드를 확인하지 못했어. 잠시 뒤에 다시 시도해줘.' });
  }
  if (!found.data) {
    return json(res, 404, { error: 'code_not_found', message: '그런 코드는 없어.' });
  }
  const stored = String(found.data.code);
  if (found.data.active === false) {
    const already = Object.assign({}, found.data, { used_count: Number(found.data.used_count) || 0, status: 'revoked' });
    return json(res, 200, { ok: true, revoked: true, already_revoked: true, code: already });
  }

  const updated = await updateRow('redeem_codes', `code=eq.${encodeURIComponent(stored)}`, { active: false });
  if (!updated.ok) {
    const missing = tableMissing(res, updated.error);
    if (missing) return missing;
    return json(res, 502, { error: 'revoke_failed', message: '코드를 폐기하지 못했어. 잠시 뒤에 다시 시도해줘.' });
  }
  const row = Object.assign({}, found.data, updated.data || {}, { active: false });
  row.used_count = Number(row.used_count) || 0;
  row.status = 'revoked';
  return json(res, 200, { ok: true, revoked: true, code: row });
}

export default async function handler(req, res) {
  applyCors(req, res);
  res.setHeader('Cache-Control', 'no-store');
  const method = String(req.method || 'GET').toUpperCase();
  if (method === 'OPTIONS') {
    res.setHeader('Allow', 'GET, POST, OPTIONS');
    return res.status(204).end();
  }
  if (!originAllowed(req)) {
    return json(res, 403, { error: 'CORS_ORIGIN_BLOCKED', message: '이 API 는 NeoOS 사이트에서만 호출할 수 있어.' });
  }
  if (requestPath(req) !== '/api/pro') {
    return json(res, 404, { error: 'not_found', message: '없는 경로야.' });
  }
  if (method === 'GET') {
    return handleCatalog(res);
  }
  if (method !== 'POST') {
    res.setHeader('Allow', 'GET, POST, OPTIONS');
    return json(res, 405, { error: 'method_not_allowed', message: 'GET 또는 POST 만 받아.' });
  }

  const parsed = parseJson(req);
  if (parsed.error === 'BAD_JSON') {
    return json(res, 400, { error: 'bad_json', message: '요청 본문이 올바른 JSON 이 아니야.' });
  }
  if (parsed.error) return json(res, 400, { error: 'bad_body', message: 'JSON 객체 하나를 보내줘.' });

  const body = parsed.body || {};
  const action = String(body.action || '').trim().toLowerCase();
  if (!ACTIONS.includes(action)) {
    return json(res, 400, {
      error: 'unknown_action',
      message: 'action 은 ' + ACTIONS.join(' · ') + ' 중 하나여야 해.'
    });
  }
  if (action === 'redeem') return handleRedeem(req, res, body);
  if (action === 'issue') return handleIssue(req, res, body);
  if (action === 'list') return handleList(req, res);
  return handleRevoke(req, res, body);
}

/**
 * NeoOS · /api/chat — /ai 와 /ask(웹 베타 콘솔) 가 함께 쓰는 AI 프록시
 *
 * 하는 일
 *   POST { mode: 'ask'|'code'|'chat', messages: [{role, content}], model? }
 *     → { reply, model, provider, mode, quota }
 *
 * 한도
 *   로그인 + SUPABASE_SERVICE_ROLE_KEY 가 있으면 DB(SQL 함수 consume_quota)가 실제로 강제한다.
 *   둘 중 하나라도 없으면 enforced:false 로 답하고, 화면이 로컬 미리보기 계산을 보여 준다.
 *   무료는 Ask 만 주간 한도, 코딩(code)은 유료 플랜 기능이다.
 *
 * 제공자·모델은 api/_lib/ai.js 가 정한다. 키가 하나도 없으면 503 ai_not_configured.
 */

import { env, json, applyCors, originAllowed, parseJson, header, clientIp, createRateLimiter } from './_lib/http.js';
import { resolveProvider, complete, systemPromptFor, providerStatus } from './_lib/ai.js';
import { dbConfig, verifyUser, rpc } from './_lib/supabase.js';
import { MODES, limits, normalizeUsage, quotaPayload, featuresFor } from './_lib/plans.js';

export const config = { maxDuration: 60 };

const MAX_MESSAGES = 40;
const MAX_CHARS = 32000;

const NO_PROVIDER_MESSAGE =
  'AI 키가 아직 설정되지 않았어. Vercel 환경변수에 OPENROUTER_API_KEY · GROQ_API_KEY · ' +
  'GEMINI_API_KEY 중 하나(또는 AI_BACKEND_URL)를 넣으면 바로 답하기 시작해.';

const anonLimiter = createRateLimiter({ limit: 30, windowMs: 10 * 60 * 1000 });

function sanitizeMessages(input) {
  if (!Array.isArray(input)) return { error: 'MESSAGES_REQUIRED' };
  const picked = input.slice(-MAX_MESSAGES);
  const messages = [];
  let chars = 0;
  for (const item of picked) {
    if (!item || typeof item !== 'object') continue;
    const role = ['system', 'user', 'assistant'].includes(item.role) ? item.role : 'user';
    const content = typeof item.content === 'string' ? item.content : '';
    if (!content) continue;
    chars += content.length;
    if (chars > MAX_CHARS) return { error: 'MESSAGES_TOO_LONG' };
    messages.push({ role, content });
  }
  if (!messages.length) return { error: 'MESSAGES_REQUIRED' };
  return { messages };
}

function previewQuota(mode, { source, note } = {}) {
  const planLimits = limits().free;
  const usage = normalizeUsage(null, planLimits);
  return {
    quota: quotaPayload({
      plan: 'free',
      mode,
      usage,
      applied: usage,
      resetTickets: 0,
      source: source || 'preview',
      enforced: false
    }),
    note: note || null,
    user: null
  };
}

/**
 * 이 요청을 받아도 되는지 확인하고, 받기로 했으면 사용량을 1 올린다.
 * DB 를 쓸 수 없으면 미리보기(free·enforced=false)로 떨어뜨린다.
 */
async function takeQuota(req, mode, { consume = true } = {}) {
  const db = dbConfig();
  if (!db.ready) {
    return previewQuota(mode, { note: 'SUPABASE_SERVICE_ROLE_KEY 가 없어 서버 한도는 미리보기로만 계산돼.' });
  }
  const user = await verifyUser(req);
  if (!user) return previewQuota(mode, { note: '로그인하면 서버가 실제 한도로 계산해.' });

  // consume=false 는 상태 조회용(GET). 증가 없이 지금 상태만 읽는다.
  const result = await rpc(consume ? 'consume_quota' : 'get_quota', { p_user_id: user.id, p_mode: mode });
  if (!result.ok || !result.data || typeof result.data !== 'object') {
    // 마이그레이션이 아직 실행되지 않은 경우 등: 막지 않고 미리보기로 알린다.
    return previewQuota(mode, {
      source: 'preview',
      note: '한도 테이블이 아직 DB에 없어 미리보기로 계산했어 (supabase/migrations 적용 필요).'
    });
  }
  const data = result.data;
  const plan = data.plan === 'paid' ? 'paid' : 'free';
  return {
    quota: {
      plan,
      mode,
      enforced: true,
      source: 'supabase',
      reset_tickets: Number(data.reset_tickets) || 0,
      features: featuresFor(plan),
      limits: data.limits || limits()[plan],
      usage: data.usage || null,
      allowed: data.allowed !== false,
      reason: data.reason || null,
      window: data.window || null,
      reset_at: data.reset_at || null,
      required_plan: data.required_plan || null
    },
    note: null,
    user,
    consumed: consume && data.allowed !== false
  };
}

async function refundQuota(user, mode) {
  if (!user || !dbConfig().ready) return;
  try {
    await rpc('refund_quota', { p_user_id: user.id, p_mode: mode });
  } catch (err) {
    /* 환불 실패는 응답을 막지 않는다 — 다음 사용 때 1회 손해일 뿐이다 */
  }
}

function upstreamResponse(res, err) {
  if (err && (err.name === 'AbortError' || err.code === 'ABORT_ERR')) {
    return json(res, 504, {
      error: 'TIMEOUT',
      message: '모델 응답이 45초 안에 오지 않았어. 잠시 뒤에 다시 시도해줘.'
    });
  }
  if (err && err.code === 'MESSAGES_REQUIRED') {
    return json(res, 400, { error: 'MESSAGES_REQUIRED', message: 'messages 배열이 필요해.' });
  }
  if (err && err.code === 'EMPTY_REPLY') {
    return json(res, 502, { error: 'EMPTY_REPLY', message: '모델이 빈 응답을 보냈어. 모델 이름을 확인해줘.' });
  }
  if (err && err.code === 'UPSTREAM_ERROR') {
    const status = err.upstreamStatus;
    const hint =
      status === 401 || status === 403
        ? ' (제공자 키 권한을 확인해줘)'
        : status === 404
          ? ' (모델 이름이 제공자에 없어. OPENROUTER_MODEL · GROQ_MODEL · GEMINI_MODEL 로 바꿔줘)'
          : status === 429
            ? ' (제공자 쪽 무료 한도에 걸렸어. 조금 뒤에 다시 시도해줘)'
            : '';
    return json(res, 502, {
      error: 'UPSTREAM_ERROR',
      upstreamStatus: status || null,
      message: '모델 서버가 오류를 돌려줬어: ' + String(err.message).slice(0, 300) + hint
    });
  }
  return json(res, 502, {
    error: 'UPSTREAM_UNREACHABLE',
    message: '모델 서버에 닿지 않았어: ' + String((err && err.message) || err).slice(0, 300)
  });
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
    return json(res, 403, {
      error: 'CORS_ORIGIN_BLOCKED',
      message: '이 프록시는 NeoOS 사이트에서만 호출할 수 있어.'
    });
  }

  const status = providerStatus();

  if (method === 'GET') {
    const db = dbConfig();
    return json(res, 200, {
      ok: status.configured,
      configured: status.configured,
      provider: status.provider,
      model: status.model,
      env: status.env,
      modes: MODES,
      limits: limits(),
      features: { free: featuresFor('free'), paid: featuresFor('paid') },
      quota_engine: db.ready ? 'supabase' : 'preview',
      message: status.configured ? null : NO_PROVIDER_MESSAGE
    });
  }

  if (method !== 'POST') {
    res.setHeader('Allow', 'GET, POST, OPTIONS');
    return json(res, 405, { error: 'METHOD_NOT_ALLOWED', message: 'GET 또는 POST 만 받아.' });
  }

  const parsed = parseJson(req);
  if (parsed.error === 'BAD_JSON') {
    return json(res, 400, { error: 'BAD_JSON', message: '요청 본문이 올바른 JSON 이 아니야.' });
  }
  if (parsed.error) {
    return json(res, 400, { error: parsed.error, message: 'JSON 객체 하나를 보내줘.' });
  }

  const body = parsed.body || {};
  const mode = String(body.mode || 'chat').trim().toLowerCase();
  if (!MODES.includes(mode)) {
    return json(res, 400, {
      error: 'UNKNOWN_MODE',
      message: 'mode 는 ' + MODES.join(' · ') + ' 중 하나여야 해.'
    });
  }

  const sanitized = sanitizeMessages(body.messages);
  if (sanitized.error === 'MESSAGES_TOO_LONG') {
    return json(res, 400, {
      error: 'MESSAGES_TOO_LONG',
      message: '메시지가 너무 길어 (' + MAX_CHARS + '자 제한). 대화를 줄이거나 새로 시작해줘.'
    });
  }
  if (sanitized.error) {
    return json(res, 400, {
      error: 'MESSAGES_REQUIRED',
      message: 'messages 배열에 role/content 가 있는 항목이 필요해.'
    });
  }

  // 키가 없으면 한도도 차감하지 않고 바로 알려 준다.
  const provider = resolveProvider(body.model);
  if (!provider) {
    return json(res, 503, {
      error: 'ai_not_configured',
      message: NO_PROVIDER_MESSAGE,
      env: status.known
    });
  }

  let taken;
  try {
    taken = await takeQuota(req, mode);
  } catch (err) {
    taken = previewQuota(mode, { note: '한도 확인 중 오류가 나서 미리보기로 계산했어.' });
  }
  const quota = taken.quota;
  const planFeatures = featuresFor(quota.plan);

  // 코딩(code)은 유료 플랜 기능이다 — 로그인 전(미리보기)에도 똑같이 막는다.
  if (!planFeatures.modes.includes(mode)) {
    return json(res, 403, {
      error: 'plan_required',
      feature: mode,
      message: '코딩 모드는 유료 플랜 기능이야. 초기화권이나 리딤 코드로 업그레이드하면 바로 열려.',
      quota
    });
  }

  if (quota.enforced && quota.allowed === false) {
    return json(res, 429, {
      error: 'quota_exceeded',
      window: quota.window,
      reset_at: quota.reset_at,
      message: (quota.window === 'weekly' ? '주간' : quota.window === 'daily' ? '일' : '5시간') +
        ' 한도를 다 썼어. 초기화권을 쓰거나 업그레이드하면 이어서 쓸 수 있어.',
      quota
    });
  }

  // 로그인 전(강제 불가) 요청은 IP 기준으로 느슨하게 막아 둔다 — 익명 대량 호출 방지.
  if (!quota.enforced) {
    const bucket = anonLimiter(clientIp(req));
    if (!bucket.allowed) {
      return json(res, 429, {
        error: 'rate_limited',
        reset_at: new Date(bucket.resetAt).toISOString(),
        message: '잠깐 사이에 너무 많이 보냈어. 로그인하면 실제 한도로 이어서 쓸 수 있어.',
        quota
      });
    }
  }

  const started = Date.now();
  const messages = [{ role: 'system', content: systemPromptFor(mode) }].concat(sanitized.messages);

  try {
    const result = await complete(provider, { messages, model: provider.model, mode });
    return json(res, 200, {
      reply: result.reply,
      model: result.model,
      provider: provider.source,
      mode,
      quota,
      note: taken.note,
      usage: result.usage || null,
      latency_ms: Date.now() - started
    });
  } catch (err) {
    if (taken.consumed) await refundQuota(taken.user, mode);
    return upstreamResponse(res, err);
  }
}

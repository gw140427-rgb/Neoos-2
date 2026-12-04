/**
 * NeoOS · /api/billing — 플랜 상태 · 업그레이드(체크아웃/리딤 코드) · 결제 웹훅
 *
 *   GET  /api/billing                → 로그인한 사용자의 플랜·사용량·초기화권·결제 연결 상태
 *   POST /api/billing                {action:"checkout"}                      → 결제 페이지 URL
 *   POST /api/billing                {action:"redeem", code:"..."}           → 리딤 코드로 즉시 유료 전환
 *   POST /api/billing                {action:"reset_ticket", window:"weekly"} → 초기화권 1장 사용
 *   POST /api/billing/webhook        → PG(Polar·Toss·PortOne·Stripe) 결제 완료 → 유료 전환
 *
 * 정직하게 동작하는 방식
 *   · 카드 결제는 PAYMENT_CHECKOUT_URL 이 없으면 503 billing_pending 으로 막는다. 가짜로 결제된 척 하지 않는다.
 *   · 리딤 코드는 실제 DB(user_plans·usage_windows·billing_events)에 기록되는 진짜 업그레이드다.
 *     코드 출처 두 가지: 서버 환경변수 NEOOS_REDEEM_CODES, 또는 Supabase 의 public.redeem_codes 표.
 *   · service_role 키는 서버에서만 쓰고 응답에 절대 담지 않는다.
 */

import crypto from 'node:crypto';
import { env, json, applyCors, originAllowed, parseJson, rawBody, header, requestPath } from './_lib/http.js';
import { dbConfig, verifyUser, rpc, loadEntitlements } from './_lib/supabase.js';
import {
  PLANS,
  MODES,
  limits,
  featuresFor,
  effectivePlan,
  normalizeUsage,
  quotaPayload,
  DEFAULT_PAID_DAYS,
  DEFAULT_RESET_TICKETS
} from './_lib/plans.js';

export const config = { maxDuration: 30 };

/** 결제 완료로 인정하는 이벤트 이름 (제공자마다 이름이 달라서 넓게 받는다) */
const PAID_EVENTS = new Set([
  'paid',
  'payment.succeeded',
  'payment.paid',
  'checkout.completed',
  'checkout.session.completed',
  'order.paid',
  'subscription.active',
  'subscription.renewed'
]);

const RESET_WINDOWS = ['weekly', 'daily', 'window_5h', 'all'];

function billingConfig() {
  const checkoutUrl = env('PAYMENT_CHECKOUT_URL');
  const mode = (env('PAYMENT_CHECKOUT_MODE') || 'api').toLowerCase() === 'link' ? 'link' : 'api';
  return {
    checkoutUrl,
    checkoutMode: mode,
    provider: env('PAYMENT_PROVIDER') || null,
    webhookSecret: env('PAYMENT_WEBHOOK_SECRET'),
    siteUrl: (env('NEOOS_SITE_URL') || 'https://neoos-2.vercel.app').replace(/\/+$/, ''),
    checkoutReady: Boolean(checkoutUrl),
    webhookReady: Boolean(checkoutUrl) && Boolean(env('PAYMENT_WEBHOOK_SECRET'))
  };
}

/**
 * NEOOS_REDEEM_CODES='NEOOS-BETA-2026:30:3, TEAM-PASS:90:5, SIMPLE'
 * 형식: CODE[:일수[:초기화권수]] — 쉼표나 줄바꿈으로 구분. 대소문자 구분 없이 찾는다.
 */
export function parseRedeemCodes(raw) {
  const codes = new Map();
  String(raw || '')
    .split(/[,\s]+/)
    .map((entry) => entry.trim())
    .filter(Boolean)
    .forEach((entry) => {
      const parts = entry.split(':');
      const code = (parts[0] || '').trim();
      if (!code) return;
      const days = Number(parts[1]);
      const tickets = Number(parts[2]);
      codes.set(code.toLowerCase(), {
        code,
        days: Number.isFinite(days) && days > 0 ? Math.min(Math.floor(days), 3650) : DEFAULT_PAID_DAYS,
        reset_tickets:
          Number.isFinite(tickets) && tickets >= 0 ? Math.min(Math.floor(tickets), 100) : DEFAULT_RESET_TICKETS
      });
    });
  return codes;
}

function redeemSourceLabel(config) {
  const envCodes = parseRedeemCodes(env('NEOOS_REDEEM_CODES')).size > 0;
  const db = dbConfig().ready;
  if (envCodes && db) return 'env+supabase';
  if (db) return 'supabase';
  if (envCodes) return 'env-only';
  return 'pending';
}

function billingState(config) {
  return {
    provider: config.provider,
    checkout: config.checkoutReady ? 'ready' : 'pending',
    checkout_mode: config.checkoutMode,
    webhook: config.webhookReady ? 'ready' : 'pending',
    redeem: redeemSourceLabel(config),
    reset_tickets: dbConfig().ready ? 'ready' : 'pending',
    missing: [
      config.checkoutReady ? null : 'PAYMENT_CHECKOUT_URL',
      config.webhookReady ? null : 'PAYMENT_WEBHOOK_SECRET',
      dbConfig().ready ? null : 'SUPABASE_SERVICE_ROLE_KEY'
    ].filter(Boolean)
  };
}

async function requireUser(req, res) {
  const user = await verifyUser(req);
  if (!user) {
    res.setHeader('WWW-Authenticate', 'Bearer');
    json(res, 401, {
      error: 'unauthorized',
      message: '로그인이 필요해. 사이트에서 GitHub 또는 이메일로 로그인한 뒤 다시 시도해줘.'
    });
    return null;
  }
  return user;
}

function notConfigured(res) {
  return json(res, 503, {
    error: 'billing_not_configured',
    message:
      '플랜 저장소가 아직 연결되지 않았어. Vercel 환경변수에 SUPABASE_SERVICE_ROLE_KEY 를 넣고 ' +
      'supabase/migrations 의 SQL 을 한 번 실행하면 실제 플랜·초기화권이 켜져.',
    missing: dbConfig().ready ? [] : ['SUPABASE_SERVICE_ROLE_KEY']
  });
}

async function handleStatus(req, res, config) {
  const user = await requireUser(req, res);
  if (!user) return res;

  const billing = billingState(config);
  if (!dbConfig().ready) {
    return json(res, 200, {
      ok: true,
      configured: false,
      plan: PLANS.FREE,
      plan_source: null,
      plan_expires_at: null,
      early_access: false,
      reset_tickets: 0,
      usage: normalizeUsage(null, limits().free),
      limits: limits(),
      features: { free: featuresFor(PLANS.FREE), paid: featuresFor(PLANS.PAID) },
      billing,
      note: 'SUPABASE_SERVICE_ROLE_KEY 가 없어서 서버는 미리보기 상태야. 리딤 코드도 저장할 수 없어.'
    });
  }

  const entitlements = await loadEntitlements(user.id);
  if (!entitlements.ok) {
    return json(res, 502, {
      error: 'billing_unavailable',
      message: '플랜 정보를 읽지 못했어. (supabase/migrations 적용 여부 확인)',
      billing
    });
  }
  const plan = effectivePlan(entitlements.plan);
  const planLimits = limits()[plan];
  const usage = normalizeUsage(entitlements.usage, planLimits);
  return json(res, 200, {
    ok: true,
    configured: true,
    plan,
    plan_source: entitlements.plan ? entitlements.plan.plan_source || null : null,
    plan_expires_at: entitlements.plan ? entitlements.plan.plan_expires_at || null : null,
    early_access: plan === PLANS.PAID ? true : Boolean(entitlements.plan && entitlements.plan.early_access),
    reset_tickets: entitlements.plan ? Number(entitlements.plan.reset_tickets) || 0 : 0,
    usage,
    limits: limits(),
    features: { free: featuresFor(PLANS.FREE), paid: featuresFor(PLANS.PAID) },
    billing,
    quota: quotaPayload({
      plan,
      mode: MODES[0],
      usage,
      applied: usage,
      resetTickets: entitlements.plan ? entitlements.plan.reset_tickets : 0,
      source: 'supabase',
      enforced: true
    })
  });
}

async function handleCheckout(req, res, user, config) {
  if (!dbConfig().ready) return notConfigured(res);
  if (!config.checkoutReady) {
    return json(res, 503, {
      error: 'billing_pending',
      message:
        '카드 결제는 아직 연결되지 않았어 (PAYMENT_CHECKOUT_URL 없음). 지금은 리딤 코드로 실제 업그레이드할 수 있어.',
      missing: ['PAYMENT_CHECKOUT_URL', config.webhookReady ? null : 'PAYMENT_WEBHOOK_SECRET'].filter(Boolean),
      redeem: redeemSourceLabel(config)
    });
  }

  const successUrl = `${config.siteUrl}/ask?upgrade=success`;
  const cancelUrl = `${config.siteUrl}/ask?upgrade=cancel`;

  if (config.checkoutMode === 'link') {
    // Polar 같은 고정 결제 링크: 사용자 구분만 붙여서 돌려준다.
    return json(res, 200, {
      ok: true,
      mode: 'link',
      url: config.checkoutUrl,
      note: '결제가 끝나면 웹훅이 플랜을 올려. 링크에는 사용자 구분(reference)을 함께 보내줘.'
    });
  }

  const payload = {
    user_id: user.id,
    email: user.email,
    plan: PLANS.PAID,
    days: DEFAULT_PAID_DAYS,
    success_url: successUrl,
    cancel_url: cancelUrl,
    metadata: { user_id: user.id, product: 'neoos-ask-paid' }
  };

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 12000);
  try {
    const response = await fetch(config.checkoutUrl, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(payload),
      signal: controller.signal,
      redirect: 'error'
    });
    const text = await response.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch (err) {
      data = null;
    }
    if (!response.ok) {
      return json(res, 502, {
        error: 'checkout_failed',
        upstreamStatus: response.status,
        message: '결제 페이지를 만들지 못했어: ' + String((data && (data.message || data.error)) || text.slice(0, 200)),
        missing: []
      });
    }
    const url =
      (data && (data.url || data.checkout_url || data.checkoutUrl || data.redirect_url || data.redirectUrl)) ||
      (data && data.data && (data.data.url || data.data.checkout_url)) ||
      null;
    if (!url || !/^https?:\/\//i.test(String(url))) {
      return json(res, 502, {
        error: 'checkout_url_missing',
        message: '결제 서버가 결제 주소를 돌려주지 않았어. PAYMENT_CHECKOUT_URL 응답 형식을 확인해줘.'
      });
    }
    return json(res, 200, { ok: true, mode: 'api', url, provider: config.provider });
  } catch (err) {
    const aborted = err && (err.name === 'AbortError' || err.code === 'ABORT_ERR');
    return json(res, aborted ? 504 : 502, {
      error: aborted ? 'checkout_timeout' : 'checkout_unreachable',
      message: '결제 서버에 닿지 못했어. 잠시 뒤에 다시 시도해줘.'
    });
  } finally {
    clearTimeout(timer);
  }
}

async function handleRedeem(req, res, user, config, body) {
  const raw = String(body.code || '').trim();
  if (!raw) {
    return json(res, 400, { error: 'code_required', message: '리딤 코드를 입력해줘.' });
  }
  if (raw.length > 64) {
    return json(res, 400, { error: 'code_too_long', message: '리딤 코드가 너무 길어.' });
  }
  if (!dbConfig().ready) return notConfigured(res);

  // 1) 서버 환경변수에 넣어 둔 코드 (배포만 하면 바로 쓸 수 있는 0원 경로)
  const envCode = parseRedeemCodes(env('NEOOS_REDEEM_CODES')).get(raw.toLowerCase());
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
        plan: result.data.plan
      });
    }
    return json(res, 200, Object.assign({ ok: true, code_source: 'env' }, result.data || {}));
  }

  // 2) Supabase public.redeem_codes 표 (여러 명에게 뿌리는 코드, 사용 횟수 제한 가능)
  const result = await rpc('redeem_code', { p_user_id: user.id, p_code: raw });
  if (!result.ok) {
    return json(res, 502, {
      error: 'redeem_failed',
      message: '코드 확인에 실패했어. (supabase/migrations 적용 여부 확인)'
    });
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
              : '지금은 쓸 수 없는 코드야.'
      });
    }
    if (reason === 'already_redeemed') {
      return json(res, 409, { error: 'already_redeemed', message: '이미 사용한 코드야. 계정마다 한 번만 쓸 수 있어.' });
    }
    return json(res, 404, { error: 'invalid_code', message: '그런 코드는 없어. 철자를 확인해줘.' });
  }
  return json(res, 200, Object.assign({ ok: true, code_source: 'supabase' }, data));
}

async function handleResetTicket(req, res, user, body) {
  if (!dbConfig().ready) return notConfigured(res);
  const target = String(body.window || 'all').trim();
  if (!RESET_WINDOWS.includes(target)) {
    return json(res, 400, {
      error: 'bad_window',
      message: 'window 는 ' + RESET_WINDOWS.join(' · ') + ' 중 하나여야 해.'
    });
  }
  const result = await rpc('use_reset_ticket', { p_user_id: user.id, p_window: target });
  if (!result.ok) {
    return json(res, 502, { error: 'reset_failed', message: '초기화권을 쓰지 못했어. 잠시 뒤에 다시 시도해줘.' });
  }
  const data = result.data || {};
  if (data.ok === false) {
    if (data.error === 'no_ticket') {
      return json(res, 409, {
        error: 'no_ticket',
        message: '초기화권이 없어. 업그레이드하면 초기화권이 같이 들어와.',
        reset_tickets: 0
      });
    }
    return json(res, 409, { error: data.error || 'reset_denied', message: '초기화권을 쓸 수 없어.' });
  }
  return json(res, 200, Object.assign({ ok: true }, data));
}

/** 서명 확인: x-neoos-signature(sha256=hex 또는 hex) · Stripe 형식 t=...,v1=... · x-signature */
export function signatureValid(raw, headerValue, secret, now = Date.now()) {
  if (!secret || !headerValue) return false;
  const parts = String(headerValue)
    .split(',')
    .map((part) => part.trim())
    .filter(Boolean);
  const map = {};
  for (const part of parts) {
    const idx = part.indexOf('=');
    if (idx === -1) {
      map.value = part;
      continue;
    }
    map[part.slice(0, idx).trim()] = part.slice(idx + 1).trim();
  }

  const candidates = [];
  if (map.t && map.v1) {
    // Stripe: HMAC(secret, `${t}.${payload}`), 5분 이내만
    const timestamp = Number(map.t);
    if (!Number.isFinite(timestamp) || Math.abs(now / 1000 - timestamp) > 300) return false;
    candidates.push({ payload: `${map.t}.${raw}`, expected: map.v1 });
  }
  const direct = map.sha256 || map.v1 || map.value;
  if (direct) candidates.push({ payload: raw, expected: direct.replace(/^sha256=/i, '') });

  for (const candidate of candidates) {
    const digest = crypto.createHmac('sha256', secret).update(candidate.payload, 'utf8').digest('hex');
    const expected = String(candidate.expected || '').toLowerCase();
    if (expected.length !== digest.length) continue;
    try {
      if (crypto.timingSafeEqual(Buffer.from(digest, 'utf8'), Buffer.from(expected, 'utf8'))) return true;
    } catch (err) {
      /* 길이가 다르면 위에서 걸린다 */
    }
  }
  return false;
}

function extractEvent(body) {
  const data = (body && body.data) || {};
  const object = data.object || data;
  const metadata = object.metadata || data.metadata || {};
  const userId =
    object.user_id || metadata.user_id || object.client_reference_id || data.user_id || body.user_id || null;
  const externalId = body.id || object.id || body.event_id || data.id || null;
  const days = Number(object.days || metadata.days || body.days);
  const tickets = Number(object.reset_tickets || metadata.reset_tickets || body.reset_tickets);
  return {
    type: String(body.type || body.event || '').toLowerCase(),
    userId: typeof userId === 'string' && userId ? userId : null,
    externalId: externalId ? String(externalId).slice(0, 200) : null,
    days: Number.isFinite(days) && days > 0 ? Math.floor(days) : DEFAULT_PAID_DAYS,
    tickets: Number.isFinite(tickets) && tickets >= 0 ? Math.floor(tickets) : DEFAULT_RESET_TICKETS
  };
}

async function handleWebhook(req, res, config) {
  if (!dbConfig().ready || !config.webhookReady) {
    return json(res, 503, {
      error: 'webhook_not_configured',
      message: '웹훅을 받을 준비가 안 됐어.',
      missing: [
        dbConfig().ready ? null : 'SUPABASE_SERVICE_ROLE_KEY',
        config.webhookReady ? null : 'PAYMENT_WEBHOOK_SECRET'
      ].filter(Boolean)
    });
  }
  const raw = rawBody(req);
  if (!raw) return json(res, 400, { error: 'empty_body', message: '본문이 비었어.' });

  const signature =
    header(req, 'x-neoos-signature') || header(req, 'x-signature') || header(req, 'stripe-signature');
  if (!signatureValid(raw, signature, config.webhookSecret)) {
    return json(res, 401, { error: 'bad_signature', message: '서명이 맞지 않아. PAYMENT_WEBHOOK_SECRET 을 확인해줘.' });
  }

  const parsed = parseJson(req);
  if (parsed.error || !parsed.body) {
    return json(res, 400, { error: 'bad_payload', message: 'JSON 본문이 필요해.' });
  }
  const event = extractEvent(parsed.body);
  if (!PAID_EVENTS.has(event.type)) {
    return json(res, 202, { ok: true, ignored: true, type: event.type || null });
  }
  if (!event.userId) {
    return json(res, 422, {
      error: 'missing_user',
      message: '웹훅에 user_id(또는 metadata.user_id · client_reference_id)가 없어.'
    });
  }

  const result = await rpc('grant_paid', {
    p_user_id: event.userId,
    p_days: event.days,
    p_reset_tickets: event.tickets,
    p_source: 'webhook:' + (config.provider || 'custom'),
    p_external_id: event.externalId
  });
  if (!result.ok) {
    return json(res, 502, { error: 'grant_failed', message: '결제는 확인됐는데 플랜을 저장하지 못했어. 다시 보내면 재시도돼.' });
  }
  return json(res, 200, Object.assign({ ok: true, type: event.type }, result.data || {}));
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

  const config = billingConfig();
  const path = requestPath(req);

  if (path === '/api/billing/webhook') {
    if (method !== 'POST') {
      res.setHeader('Allow', 'POST, OPTIONS');
      return json(res, 405, { error: 'method_not_allowed', message: '웹훅은 POST 로만 받아.' });
    }
    return handleWebhook(req, res, config);
  }

  if (path !== '/api/billing') {
    return json(res, 404, { error: 'not_found', message: '없는 경로야.' });
  }

  if (method === 'GET') {
    return handleStatus(req, res, config);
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
  if (!['checkout', 'redeem', 'reset_ticket'].includes(action)) {
    return json(res, 400, {
      error: 'unknown_action',
      message: 'action 은 checkout · redeem · reset_ticket 중 하나여야 해.'
    });
  }

  const user = await requireUser(req, res);
  if (!user) return res;

  if (action === 'checkout') return handleCheckout(req, res, user, config);
  if (action === 'redeem') return handleRedeem(req, res, user, config, body);
  return handleResetTicket(req, res, user, body);
}

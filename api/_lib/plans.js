/**
 * NeoOS · 플랜과 한도 규칙 (한 곳에서만 정의한다)
 *
 * /api/chat.js (한도 검사) · /api/billing.js (플랜 상태) · supabase/migrations 의 SQL ·
 * docs/ask/index.html (미리보기 계산) 이 모두 같은 숫자를 봐야 해서 따로 뺐다.
 * 브라우저에 노출되는 값이라 비밀은 없다. 서버에서 강제하는 한도는 SQL 함수
 * public.consume_quota() 가 들고 있고, 여기 값은 그 함수의 기본값과 같다.
 *
 * 규칙 (사용자가 정한 그대로):
 *   free : 기본 기능(Ask)만  · 주간 한도
 *   paid : 가입/업그레이드 즉시 열림 · 신기능 먼저 · 초기화권 · 유료 기능 · 코딩 무제한
 *          (단 5시간 · 일 · 주 한도 안에서)
 *
 * 창(window)은 모두 "굴러가는 창(rolling)"이다. 처음 쓴 시각 + 창 길이 동안 유지되고,
 * 끝나면 자동으로 0 으로 돌아간다. SQL 도 같은 방식으로 계산한다.
 */

export const PLANS = Object.freeze({ FREE: 'free', PAID: 'paid' });

/** mode: ask = 한국어로 묻고 명령/설명 받기, code = 코딩, chat = 일반 대화 */
export const MODES = Object.freeze(['ask', 'code', 'chat']);

/** 한도 창 이름 → 길이(ms) */
export const WINDOW_MS = Object.freeze({
  window_5h: 5 * 60 * 60 * 1000,
  daily: 24 * 60 * 60 * 1000,
  weekly: 7 * 24 * 60 * 60 * 1000
});

export const WINDOW_LABEL = Object.freeze({
  window_5h: '5시간',
  daily: '일(24시간)',
  weekly: '주(7일)'
});

/**
 * 기본 한도. 0 은 "이 플랜에서 쓰지 않는 창"이라는 뜻이다.
 * 무료에는 5시간·일 한도가 없고 주간 한도만 있다.
 */
export const DEFAULT_LIMITS = Object.freeze({
  free: Object.freeze({ window_5h: 0, daily: 0, weekly: 40 }),
  paid: Object.freeze({ window_5h: 60, daily: 200, weekly: 600 })
});

/** 플랜별 기능 플래그. 콘솔 HUD 와 결제 응답이 이 값을 그대로 보여준다. */
export const FEATURES = Object.freeze({
  free: Object.freeze({
    modes: Object.freeze(['ask', 'chat']),
    early_access: false,
    reset_tickets: false,
    unlimited_code: false
  }),
  paid: Object.freeze({
    modes: Object.freeze(['ask', 'chat', 'code']),
    early_access: true,
    reset_tickets: true,
    unlimited_code: true
  })
});

/** 유료 플랜 기본 기간(일). 리딤 코드에서 따로 정하면 그 값이 이긴다. */
export const DEFAULT_PAID_DAYS = 30;

/** 리딤/웹훅으로 유료가 될 때 기본으로 주는 초기화권 수 */
export const DEFAULT_RESET_TICKETS = 1;

function env(name) {
  const value = process.env[name];
  return typeof value === 'string' ? value.trim() : '';
}

function positiveInt(value, fallback) {
  const n = Number(value);
  if (!Number.isFinite(n) || n < 0) return fallback;
  return Math.floor(n);
}

/**
 * NEOOS_LIMITS='{"free":{"weekly":40},"paid":{"window_5h":60,"daily":200,"weekly":600}}'
 * 같은 JSON 으로 배포 때 숫자를 바꿀 수 있다. 잘못된 JSON 이면 기본값을 쓴다.
 */
export function limits() {
  const merged = {
    free: Object.assign({}, DEFAULT_LIMITS.free),
    paid: Object.assign({}, DEFAULT_LIMITS.paid)
  };
  const raw = env('NEOOS_LIMITS');
  if (raw) {
    try {
      const parsed = JSON.parse(raw);
      for (const plan of Object.keys(merged)) {
        const override = parsed && parsed[plan];
        if (!override || typeof override !== 'object') continue;
        for (const key of Object.keys(merged[plan])) {
          if (override[key] !== undefined) {
            merged[plan][key] = positiveInt(override[key], merged[plan][key]);
          }
        }
      }
    } catch (err) {
      /* 잘못된 설정은 조용히 기본값으로 — 한도 계산이 죽는 것보다 낫다 */
    }
  }
  return merged;
}

export function featuresFor(plan) {
  return FEATURES[plan === PLANS.PAID ? PLANS.PAID : PLANS.FREE];
}

/**
 * DB 의 user_plans 행을 실제로 적용되는 플랜으로 바꾼다.
 * 유효기간이 지났으면 free 로 떨어진다 (행은 남겨 두고 판단만 바꾼다).
 */
export function effectivePlan(row, now = Date.now()) {
  if (!row || row.plan !== PLANS.PAID) return PLANS.FREE;
  if (!row.plan_expires_at) return PLANS.PAID; // 기간 없는 수동 부여
  const expires = Date.parse(row.plan_expires_at);
  if (!Number.isFinite(expires)) return PLANS.PAID;
  return expires > now ? PLANS.PAID : PLANS.FREE;
}

/**
 * usage_windows 행을 지금 시각 기준으로 정리한다.
 * 창이 끝났으면 사용량 0, 리셋 시각 null (=다음 사용 때 새로 시작).
 * 반환값은 DB 에 다시 쓰지 않아도 되는 "읽기용" 사본이다.
 */
export function normalizeUsage(row, planLimits, now = Date.now()) {
  const usage = {};
  for (const key of Object.keys(WINDOW_MS)) {
    const limit = positiveInt(planLimits[key], 0);
    const used = row ? positiveInt(row[key + '_used'], 0) : 0;
    const resetAtRaw = row ? row[key + '_reset_at'] : null;
    const resetAt = resetAtRaw ? Date.parse(resetAtRaw) : NaN;
    const active = Number.isFinite(resetAt) && resetAt > now;
    usage[key] = {
      limit,
      used: active ? Math.min(used, limit || used) : 0,
      reset_at: active ? new Date(resetAt).toISOString() : null
    };
    usage[key].remaining = limit > 0 ? Math.max(0, limit - usage[key].used) : null;
  }
  return usage;
}

/**
 * 한 번의 요청을 받을 수 있는지 판단한다 (증가시키지 않는다).
 * allowed=false 일 때 reason 은 'plan_required' | 'quota_exceeded'.
 */
export function evaluateQuota({ plan, mode, usage, planLimits, now = Date.now() }) {
  const effective = plan === PLANS.PAID ? PLANS.PAID : PLANS.FREE;
  const features = featuresFor(effective);
  if (!features.modes.includes(mode)) {
    return {
      allowed: false,
      reason: 'plan_required',
      plan: effective,
      mode,
      window: null,
      reset_at: null,
      required_plan: PLANS.PAID
    };
  }
  // 무료에는 주간만, 유료에는 5시간 → 일 → 주 순서로 본다 (가장 빨리 차는 것부터).
  const order = effective === PLANS.PAID ? ['window_5h', 'daily', 'weekly'] : ['weekly'];
  for (const key of order) {
    const bucket = usage[key];
    if (!bucket || bucket.limit <= 0) continue; // 이 플랜에서 안 쓰는 창
    if (bucket.used >= bucket.limit) {
      return {
        allowed: false,
        reason: 'quota_exceeded',
        plan: effective,
        mode,
        window: key,
        reset_at: bucket.reset_at,
        required_plan: null
      };
    }
  }
  return { allowed: true, reason: null, plan: effective, mode, window: null, reset_at: null, required_plan: null };
}

/** 요청 하나를 반영한 사용량 사본 (서버 SQL 이 없을 때의 미리보기·응답 표시용) */
export function consumeLocally({ plan, usage, planLimits, now = Date.now() }) {
  const effective = plan === PLANS.PAID ? PLANS.PAID : PLANS.FREE;
  const order = effective === PLANS.PAID ? ['window_5h', 'daily', 'weekly'] : ['weekly'];
  const next = {};
  for (const key of Object.keys(usage)) next[key] = Object.assign({}, usage[key]);
  for (const key of order) {
    const bucket = next[key];
    if (!bucket || bucket.limit <= 0) continue;
    bucket.used += 1;
    if (!bucket.reset_at) bucket.reset_at = new Date(now + WINDOW_MS[key]).toISOString();
    bucket.remaining = Math.max(0, bucket.limit - bucket.used);
  }
  return next;
}

/**
 * 클라이언트가 그대로 HUD 에 그리는 응답 조각.
 * source: 'supabase' (서버가 DB 로 강제) | 'preview' (로그인 전·서버 미설정 → 로컬 계산)
 */
export function quotaPayload({ plan, mode, usage, applied, resetTickets, source, enforced }) {
  const effective = plan === PLANS.PAID ? PLANS.PAID : PLANS.FREE;
  const planLimits = limits()[effective];
  return {
    plan: effective,
    mode,
    enforced: Boolean(enforced),
    source: source || (enforced ? 'supabase' : 'preview'),
    reset_tickets: Math.max(0, positiveInt(resetTickets, 0)),
    features: featuresFor(effective),
    limits: planLimits,
    usage: applied || usage || null,
    plan_limits: limits()
  };
}

/**
 * NeoOS · Pro 인증 코드 규칙 (외부 결제·계좌·PG 없음)
 *
 * /api/pro.js (발급 · 목록 · 폐기 · 등록)와 /ai · /admin 화면이 같은 규칙을 본다.
 * 코드는 기존 Supabase 표 public.redeem_codes 에 저장하고, 등록할 때는
 * public.redeem_code() 함수가 활성·만료·사용 횟수·중복 사용을 확인한 뒤
 * redeem_redemptions 에 기록하고 used_count 를 1 올린다(사용 횟수만큼 소진).
 * Supabase 가 없는 로컬/테스트 환경에서도 이 파일의 순수 함수들은 그대로 동작한다.
 *
 * 비밀 값은 없다 — 여기 있는 건 형식·기본값·상태 판단뿐이다.
 */

import crypto from 'node:crypto';
import { limits, featuresFor, PLANS } from './plans.js';

/** 코드 한 개의 최대 길이 (prefix 포함) */
export const MAX_CODE_LENGTH = 64;

/** 자동 생성 코드의 앞부분 */
export const CODE_PREFIX = 'NEOOS-PRO';

/** 사람이 읽고 옮겨 적기 쉬운 문자만 (0/O, 1/I 빠짐 — 32글자) */
const ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';

/** 사용자 정의 코드에 허용하는 문자 */
const CUSTOM_CODE_RE = /^[A-Z0-9][A-Z0-9-]{3,47}$/;

export const ISSUE_DEFAULTS = Object.freeze({
  days: 30,
  reset_tickets: 1,
  max_uses: 1
});

export const ISSUE_LIMITS = Object.freeze({
  days: Object.freeze({ min: 1, max: 3650 }),
  reset_tickets: Object.freeze({ min: 0, max: 100 }),
  max_uses: Object.freeze({ min: 1, max: 100000 }),
  note: 200
});

/** 앞뒤 공백을 지우고 대소문자를 하나로 — 사람이 소문자로 입력해도 찾는다. */
export function normalizeCode(raw) {
  return String(raw == null ? '' : raw).trim().toUpperCase();
}

/** NEOOS-PRO-XXXX-XXXX 형식의 무작위 코드 한 개. 32글자 알파벳 × 8자리 = 40비트. */
export function generateProCode(randomBytes) {
  const read = typeof randomBytes === 'function' ? randomBytes : crypto.randomBytes;
  const bytes = read(8);
  let out = '';
  for (let i = 0; i < 8; i += 1) {
    if (i === 4) out += '-';
    out += ALPHABET[bytes[i] & 31];
  }
  return CODE_PREFIX + '-' + out;
}

/**
 * NEOOS_PRO_CODES='NEOOS-PRO-AB12-CD34:30:1, BETAPASS:90:3'
 * 형식: CODE[:일수[:초기화권수]] — 쉼표나 공백으로 구분, 대소문자 구분 없이 찾는다.
 * (기존 NEOOS_REDEEM_CODES 와 같은 형식이라 /ask 와 /ai 가 같은 코드를 알아본다.)
 */
export function parseEnvProCodes(raw) {
  const codes = new Map();
  String(raw || '')
    .split(/[,\s]+/)
    .map((entry) => entry.trim())
    .filter(Boolean)
    .forEach((entry) => {
      const parts = entry.split(':');
      const code = normalizeCode(parts[0]);
      if (!code) return;
      const days = Number(parts[1]);
      const tickets = Number(parts[2]);
      codes.set(code.toLowerCase(), {
        code,
        days: Number.isFinite(days) && days > 0 ? Math.min(Math.floor(days), ISSUE_LIMITS.days.max) : ISSUE_DEFAULTS.days,
        reset_tickets:
          Number.isFinite(tickets) && tickets >= 0
            ? Math.min(Math.floor(tickets), ISSUE_LIMITS.reset_tickets.max)
            : ISSUE_DEFAULTS.reset_tickets
      });
    });
  return codes;
}

function integerIn(value, fallback, { min, max }) {
  if (value === undefined || value === null || value === '') return fallback;
  const n = Number(value);
  if (!Number.isFinite(n) || Math.floor(n) !== n) return null;
  if (n < min || n > max) return null;
  return n;
}

/**
 * 발급 요청 본문을 검사하고 저장할 값으로 정리한다.
 * 반환: {ok:true, value:{code|empty, days, reset_tickets, max_uses, expires_at, note}}
 *      | {ok:false, error, message}
 */
export function validateIssueInput(body, now = Date.now()) {
  const input = body && typeof body === 'object' ? body : {};

  const days = integerIn(input.days, ISSUE_DEFAULTS.days, ISSUE_LIMITS.days);
  if (days === null) {
    return { ok: false, error: 'bad_days', message: '일수는 1~3650 사이의 정수여야 해.' };
  }
  const resetTickets = integerIn(input.reset_tickets, ISSUE_DEFAULTS.reset_tickets, ISSUE_LIMITS.reset_tickets);
  if (resetTickets === null) {
    return { ok: false, error: 'bad_reset_tickets', message: '초기화권 수는 0~100 사이의 정수여야 해.' };
  }
  const maxUses = integerIn(input.max_uses, ISSUE_DEFAULTS.max_uses, ISSUE_LIMITS.max_uses);
  if (maxUses === null) {
    return { ok: false, error: 'bad_max_uses', message: '사용 횟수는 1~100000 사이의 정수여야 해.' };
  }

  let expiresAt = null;
  if (input.expires_at !== undefined && input.expires_at !== null && String(input.expires_at).trim() !== '') {
    const parsed = Date.parse(String(input.expires_at));
    if (!Number.isFinite(parsed)) {
      return { ok: false, error: 'bad_expires_at', message: '만료일을 읽을 수 없어.' };
    }
    if (parsed <= now) {
      return { ok: false, error: 'bad_expires_at', message: '만료일은 지금보다 뒤여야 해.' };
    }
    expiresAt = new Date(parsed).toISOString();
  }

  const note = String(input.note == null ? '' : input.note).trim();
  if (note.length > ISSUE_LIMITS.note) {
    return { ok: false, error: 'bad_note', message: '메모는 ' + ISSUE_LIMITS.note + '자까지 쓸 수 있어.' };
  }

  let code = '';
  if (input.code !== undefined && input.code !== null && String(input.code).trim() !== '') {
    code = normalizeCode(input.code);
    if (code.length > MAX_CODE_LENGTH || !CUSTOM_CODE_RE.test(code)) {
      return {
        ok: false,
        error: 'bad_code',
        message: '코드는 영문 대문자·숫자·하이픈만 써서 4~48자로 정해줘 (예: NEOOS-PRO-2026).'
      };
    }
  }

  return { ok: true, value: { code, days, reset_tickets: resetTickets, max_uses: maxUses, expires_at: expiresAt, note } };
}

/** 목록에 보여 줄 코드 상태: active | revoked | expired | exhausted */
export function codeStatus(row, now = Date.now()) {
  if (!row) return 'revoked';
  if (row.active === false) return 'revoked';
  if (row.expires_at) {
    const expires = Date.parse(row.expires_at);
    if (Number.isFinite(expires) && expires <= now) return 'expired';
  }
  const max = Number(row.max_uses);
  const used = Number(row.used_count) || 0;
  if (Number.isFinite(max) && max > 0 && used >= max) return 'exhausted';
  return 'active';
}

/** Free 와 Pro(paid) 비교에 쓰는 값 — 숫자는 plans.js 한 곳에서 온다. */
export function proPlans() {
  const lim = limits();
  return {
    free: {
      plan: PLANS.FREE,
      label: 'Free',
      price: '0원',
      limits: lim.free,
      features: featuresFor(PLANS.FREE)
    },
    pro: {
      plan: PLANS.PAID,
      label: 'Pro',
      price: '인증 코드',
      limits: lim.paid,
      features: featuresFor(PLANS.PAID)
    }
  };
}

/** GET /api/pro 응답에 넣는 공개 정보 (비밀 없음) */
export function proCatalog({ codeEngine, envCodeCount }) {
  return {
    ok: true,
    product: 'neoos-pro',
    plan_key: PLANS.PAID,
    limits: limits(),
    plans: proPlans(),
    code_engine: codeEngine || 'preview',
    env_codes: Math.max(0, Number(envCodeCount) || 0),
    payment: 'code-only',
    message: codeEngine === 'supabase' ? null : 'Pro 인증 코드 저장소가 아직 연결되지 않아 미리보기 상태야.'
  };
}

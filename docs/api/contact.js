/**
 * NeoOS · /api/contact — 문의 폼 접수
 *
 * POST { name?, email, kind?, message } → Supabase inquiries 테이블에 저장.
 * 이메일 발송은 안 한다 (발송 서비스가 없다). 답은 운영자가 Supabase 대시보드에서 확인한다.
 * 테이블이 없으면 503을 돌려준다 — Supabase SQL Editor에서
 * supabase/migrations/20261211_inquiries.sql 을 실행하면 된다.
 */

import { json, applyCors, originAllowed, parseJson, clientIp, createRateLimiter } from './_lib/http.js';
import { dbConfig, insertRow } from './_lib/supabase.js';

export const config = { maxDuration: 30 };

const KINDS = new Set(['server', 'bug', 'other']);
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const limitContact = createRateLimiter({ limit: 5, windowMs: 10 * 60 * 1000 });

export default async function handler(req, res) {
  applyCors(req, res);
  res.setHeader('Cache-Control', 'no-store');

  const method = String(req.method || 'GET').toUpperCase();
  if (method === 'OPTIONS') {
    res.setHeader('Allow', 'POST, OPTIONS');
    return res.status(204).end();
  }
  if (method !== 'POST') {
    res.setHeader('Allow', 'POST, OPTIONS');
    return json(res, 405, { error: 'METHOD_NOT_ALLOWED', message: 'POST 만 받아.' });
  }
  if (!originAllowed(req)) {
    return json(res, 403, { error: 'CORS_ORIGIN_BLOCKED', message: '이 폼은 NeoOS 사이트에서만 보낼 수 있어.' });
  }

  const hit = limitContact(clientIp(req));
  if (!hit.allowed) {
    return json(res, 429, { error: 'RATE_LIMITED', message: '잠시 뒤 다시 보내 주세요.' });
  }

  const parsed = parseJson(req);
  if (parsed.error) {
    return json(res, 400, { error: 'BAD_JSON', message: '내용을 읽을 수 없어요. 다시 보내 주세요.' });
  }
  const body = parsed.body || {};
  const name = String(body.name || '').trim().slice(0, 100);
  const email = String(body.email || '').trim().slice(0, 200);
  const kind = KINDS.has(String(body.kind || '')) ? String(body.kind) : 'other';
  const message = String(body.message || '').trim();

  if (!EMAIL_RE.test(email)) {
    return json(res, 400, { error: 'BAD_EMAIL', message: '이메일 주소를 확인해 주세요.' });
  }
  if (message.length < 1 || message.length > 5000) {
    return json(res, 400, { error: 'BAD_MESSAGE', message: '문의 내용을 1자 이상 5000자 이하로 적어 주세요.' });
  }

  const db = dbConfig();
  if (!db.ready) {
    return json(res, 503, { error: 'NOT_CONFIGURED', message: '문의 저장이 아직 연결되지 않았어요. 운영자가 연결하면 바로 쓸 수 있어요.' });
  }

  const saved = await insertRow('inquiries', {
    name: name || null,
    email,
    kind,
    message,
    status: 'new'
  });
  if (!saved.ok) {
    const missing = saved.status === 404 || (saved.error && String(saved.error.code || '') === 'PGRST205');
    return json(res, 503, {
      error: missing ? 'TABLE_MISSING' : 'SAVE_FAILED',
      message: missing
        ? '문의 저장이 아직 준비되지 않았어요. 운영자가 테이블을 만들면 바로 쓸 수 있어요.'
        : '지금은 저장이 안 돼요. 잠시 뒤 다시 보내 주세요.'
    });
  }

  return json(res, 200, { ok: true, id: saved.data && saved.data.id ? saved.data.id : null });
}

/**
 * NeoOS · /api/status — 서비스 상태 한눈에 보기
 *
 * GET → { ok, checked_at, targets: [{ id, label, status: 'up'|'down', detail }] }
 * 확인 대상 3개만 가볍게 본다. 전부 병렬로 확인하고, 느린 대상은 짧게 끊는다.
 * - site: NeoOS 사이트 자체 (홈페이지 200 확인)
 * - phone: 폰 백엔드 ngrok 터널. 본문에 ERR_NGROK 이나 'is offline'이 있으면 꺼진 것.
 *   상태 코드만으로는 안 된다 (백엔드가 살아 있어도 404를 내기 때문).
 * - ai: AI 백엔드. /api/health 가 ok:true 를 주면 켜진 것.
 */

import { json, applyCors, originAllowed, clientIp, createRateLimiter } from './_lib/http.js';

export const config = { maxDuration: 30 };

const SITE_URL = 'https://neoos-2.vercel.app/';
const PHONE_URL = 'https://detonator-grooving-evolve.ngrok-free.dev/';
const HEALTH_URL = 'https://neoos-2.vercel.app/api/health';
const limitStatus = createRateLimiter({ limit: 30, windowMs: 60 * 1000 });

function fetchTimeout(url, ms) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), ms);
  return { promise: fetch(url, { redirect: 'error', signal: controller.signal }), clear: () => clearTimeout(timer) };
}

async function checkSite() {
  const t = fetchTimeout(SITE_URL, 5000);
  try {
    const res = await t.promise;
    const text = await res.text();
    const ok = res.status === 200 && text.includes('</html>');
    return { id: 'site', label: 'NeoOS 사이트', status: ok ? 'up' : 'down', detail: ok ? '홈페이지가 열리고 있어요.' : '홈페이지가 열리지 않아요.' };
  } catch (err) {
    return { id: 'site', label: 'NeoOS 사이트', status: 'down', detail: '홈페이지에 연결되지 않아요.' };
  } finally {
    t.clear();
  }
}

async function checkPhone() {
  const t = fetchTimeout(PHONE_URL, 5000);
  try {
    const res = await t.promise;
    const text = await res.text();
    if (text.includes('ERR_NGROK') || text.includes('is offline')) {
      return { id: 'phone', label: '폰 백엔드 (NeoVPS)', status: 'down', detail: 'ngrok 터널이 꺼져 있어요.' };
    }
    return { id: 'phone', label: '폰 백엔드 (NeoVPS)', status: 'up', detail: '터널이 연결돼 있어요.' };
  } catch (err) {
    return { id: 'phone', label: '폰 백엔드 (NeoVPS)', status: 'down', detail: '터널에 연결되지 않아요.' };
  } finally {
    t.clear();
  }
}

async function checkAi() {
  const t = fetchTimeout(HEALTH_URL, 8000);
  try {
    const res = await t.promise;
    const data = await res.json();
    const ok = Boolean(data && data.ok);
    return { id: 'ai', label: 'AI 백엔드 (Neo-1 Plus)', status: ok ? 'up' : 'down', detail: ok ? 'AI가 답할 수 있어요.' : 'AI가 지금 답할 수 없어요.' };
  } catch (err) {
    return { id: 'ai', label: 'AI 백엔드 (Neo-1 Plus)', status: 'down', detail: 'AI 상태를 확인할 수 없어요.' };
  } finally {
    t.clear();
  }
}

export default async function handler(req, res) {
  applyCors(req, res);
  res.setHeader('Cache-Control', 'no-store');

  const method = String(req.method || 'GET').toUpperCase();
  if (method === 'OPTIONS') {
    res.setHeader('Allow', 'GET, OPTIONS');
    return res.status(204).end();
  }
  if (method !== 'GET') {
    res.setHeader('Allow', 'GET, OPTIONS');
    return json(res, 405, { error: 'METHOD_NOT_ALLOWED', message: 'GET 만 받아.' });
  }
  if (!originAllowed(req)) {
    return json(res, 403, { error: 'CORS_ORIGIN_BLOCKED', message: '이 상태 확인은 NeoOS 사이트에서만 쓸 수 있어.' });
  }

  const hit = limitStatus(clientIp(req));
  if (!hit.allowed) {
    return json(res, 429, { error: 'RATE_LIMITED', message: '잠시 뒤 다시 확인해 주세요.' });
  }

  const targets = await Promise.all([checkSite(), checkPhone(), checkAi()]);
  const ok = targets.every((t) => t.status === 'up');
  return json(res, 200, { ok, checked_at: new Date().toISOString(), targets });
}

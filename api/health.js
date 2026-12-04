/**
 * NeoOS · /api/health — 사이트가 "지금 답할 수 있나"를 물어보는 곳
 *
 * 200 { ok, configured, provider, model, quota_engine, ... }
 *   ok=false 는 서버 고장이 아니라 "아직 AI 키가 없다"는 뜻이다. 페이지는 이 값으로 상태 배지를 고른다.
 * AI_BACKEND_URL 이 설정돼 있으면 그 백엔드의 /health 도 짧게 확인해서 같이 알려 준다.
 */

import { env, json, applyCors, originAllowed } from './_lib/http.js';
import { providerStatus, DEFAULT_MODELS } from './_lib/ai.js';
import { dbConfig } from './_lib/supabase.js';
import { limits } from './_lib/plans.js';

export const config = { maxDuration: 30 };

async function probeBackend(base) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 5000);
  try {
    const response = await fetch(base.replace(/\/+$/, '') + '/health', {
      headers: { Accept: 'application/json' },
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
    return {
      configured: true,
      reachable: response.ok,
      status: response.status,
      model: (data && (data.model || data.upstream_model)) || null
    };
  } catch (err) {
    return { configured: true, reachable: false, status: 0, model: null };
  } finally {
    clearTimeout(timer);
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
    return json(res, 403, { error: 'CORS_ORIGIN_BLOCKED', message: '이 프록시는 NeoOS 사이트에서만 호출할 수 있어.' });
  }

  const status = providerStatus();
  const db = dbConfig();
  const backendBase = env('AI_BACKEND_URL');
  const backend = backendBase ? await probeBackend(backendBase) : { configured: false, reachable: false, status: null, model: null };

  const payload = {
    ok: status.configured && (!backend.configured || backend.reachable),
    configured: status.configured,
    provider: status.provider,
    model: status.model,
    defaults: DEFAULT_MODELS,
    quota_engine: db.ready ? 'supabase' : 'preview',
    limits: limits(),
    backend,
    checked_at: new Date().toISOString(),
    env: status.known,
    message: status.configured
      ? null
      : 'AI 키가 아직 없어. Vercel 환경변수에 OPENROUTER_API_KEY · GROQ_API_KEY · GEMINI_API_KEY 중 하나를 넣어줘.'
  };
  return json(res, 200, payload);
}

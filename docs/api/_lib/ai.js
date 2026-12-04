/**
 * NeoOS · AI 제공자 연결 (프록시 하나로 여러 키를 받는다)
 *
 * 우선순위 (먼저 설정된 것을 쓴다):
 *   1. AI_BACKEND_URL  → NeoOS 자체 백엔드(neo_ai_server.py 등)의 /chat 로 그대로 넘긴다
 *   2. OPENROUTER_API_KEY → https://openrouter.ai/api/v1 (기본 모델은 :free 모델)
 *   3. GROQ_API_KEY       → https://api.groq.com/openai/v1
 *   4. GEMINI_API_KEY     → https://generativelanguage.googleapis.com/v1beta
 *
 * 키가 하나도 없으면 부르는 쪽(api/chat.js)이 503 ai_not_configured 로 답한다.
 * 모델 이름은 전부 환경변수로 바꿀 수 있고, 기본값은 2026-12 현재 실제로 서비스 중인
 * 모델이다 (OPENROUTER_MODEL · GROQ_MODEL · GEMINI_MODEL 로 덮어쓴다).
 */

import { env } from './http.js';

export const DEFAULT_MODELS = Object.freeze({
  openrouter: 'google/gemma-4-31b-it:free',
  groq: 'openai/gpt-oss-120b',
  gemini: 'gemini-3.5-flash'
});

const TIMEOUT_MS = 45000;

export const SYSTEM_PROMPTS = Object.freeze({
  ask:
    '너는 NeoOS 의 터미널 도우미 ask-cli 의 웹 버전이야. 사용자는 한국어로 무엇을 하고 싶은지 말하고, ' +
    '너는 (1) 바로 실행할 수 있는 명령어를 코드블록 하나로, (2) 각 옵션이 무슨 뜻인지, ' +
    '(3) 실행 전에 조심할 점을 짧게 알려줘. 명령은 복사해서 바로 쓸 수 있게 한 줄로 줘. ' +
    '모르면 모른다고 말하고 지어내지 마. 위험한 명령(rm -rf /, 디스크 포맷 등)은 먼저 경고해.',
  code:
    '너는 NeoOS 의 코딩 도우미야. 사용자의 코드·에러를 한국어로 설명하고, 고칠 코드는 ' +
    '완성된 형태로 코드블록에 담아 줘. 추측과 확인된 사실을 구분해서 말하고, 테스트하지 않은 것은 ' +
    '테스트하지 않았다고 밝혀. 짧고 실행 가능한 답을 우선해.',
  chat:
    '너는 NeoOS 의 AI 도우미야. 한국어로 짧고 정확하게 답해. 확실하지 않은 것은 확실하지 않다고 말해.'
});

export function systemPromptFor(mode) {
  return SYSTEM_PROMPTS[mode] || SYSTEM_PROMPTS.chat;
}

function modelSafe(value) {
  const text = String(value || '').trim();
  return /^[A-Za-z0-9._:\/-]{1,120}$/.test(text) ? text : '';
}

/**
 * 설정된 제공자를 고른다. 없으면 null.
 * 반환: {kind, source, key, base, model, envName}
 */
export function resolveProvider(requestedModel) {
  const override = modelSafe(requestedModel);
  const backend = env('AI_BACKEND_URL').replace(/\/+$/, '');
  if (backend) {
    return {
      kind: 'backend',
      source: 'backend',
      base: backend,
      key: env('AI_BACKEND_TOKEN'),
      model: override || env('AI_MODEL') || 'neo-1-plus',
      envName: 'AI_BACKEND_URL'
    };
  }
  const openrouter = env('OPENROUTER_API_KEY');
  if (openrouter) {
    return {
      kind: 'openai',
      source: 'openrouter',
      base: 'https://openrouter.ai/api/v1',
      key: openrouter,
      model: override || env('OPENROUTER_MODEL') || env('AI_MODEL') || DEFAULT_MODELS.openrouter,
      envName: 'OPENROUTER_API_KEY'
    };
  }
  const groq = env('GROQ_API_KEY');
  if (groq) {
    return {
      kind: 'openai',
      source: 'groq',
      base: 'https://api.groq.com/openai/v1',
      key: groq,
      model: override || env('GROQ_MODEL') || env('AI_MODEL') || DEFAULT_MODELS.groq,
      envName: 'GROQ_API_KEY'
    };
  }
  const gemini = env('GEMINI_API_KEY');
  if (gemini) {
    return {
      kind: 'gemini',
      source: 'gemini',
      base: '',
      key: gemini,
      model: override || env('GEMINI_MODEL') || DEFAULT_MODELS.gemini,
      envName: 'GEMINI_API_KEY'
    };
  }
  return null;
}

/** /api/health 와 GET /api/chat 이 보여 주는 상태 (키 값은 절대 내보내지 않는다) */
export function providerStatus() {
  const provider = resolveProvider('');
  return {
    configured: Boolean(provider),
    provider: provider ? provider.source : null,
    model: provider ? provider.model : null,
    env: provider ? provider.envName : null,
    known: ['AI_BACKEND_URL', 'OPENROUTER_API_KEY', 'GROQ_API_KEY', 'GEMINI_API_KEY']
  };
}

function upstreamError(status, detail) {
  const error = new Error(String(detail || 'upstream error').slice(0, 300));
  error.code = 'UPSTREAM_ERROR';
  error.upstreamStatus = status;
  return error;
}

async function fetchWithTimeout(url, init) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
  try {
    return await fetch(url, Object.assign({}, init, { signal: controller.signal, redirect: 'error' }));
  } finally {
    clearTimeout(timer);
  }
}

function parseJson(text) {
  try {
    return text ? JSON.parse(text) : null;
  } catch (err) {
    return null;
  }
}

function detailOf(data, text) {
  const fromData =
    data && data.error && (typeof data.error === 'string' ? data.error : data.error.message || JSON.stringify(data.error));
  return fromData || (data && data.message) || text.slice(0, 300);
}

function emptyReply() {
  const error = new Error('모델이 빈 응답을 보냈어.');
  error.code = 'EMPTY_REPLY';
  return error;
}

async function callOpenAICompatible(provider, messages, model) {
  const url = provider.base.replace(/\/+$/, '') + '/chat/completions';
  const headers = { 'Content-Type': 'application/json' };
  if (provider.key) headers.Authorization = 'Bearer ' + provider.key;
  if (provider.source === 'openrouter') {
    headers['HTTP-Referer'] = 'https://neoos-2.vercel.app';
    headers['X-Title'] = 'NeoOS ask-cli Web Beta';
  }
  const payload = { model, messages, stream: false };
  const maxTokens = Number(env('AI_MAX_TOKENS'));
  if (Number.isFinite(maxTokens) && maxTokens > 0) payload.max_tokens = Math.floor(maxTokens);

  const response = await fetchWithTimeout(url, {
    method: 'POST',
    headers,
    body: JSON.stringify(payload)
  });
  const text = await response.text();
  const data = parseJson(text);
  if (!response.ok) throw upstreamError(response.status, detailOf(data, text));
  const choice = data && data.choices && data.choices[0];
  const content = choice && ((choice.message && choice.message.content) || choice.text);
  const reply = typeof content === 'string' ? content.trim() : '';
  if (!reply) throw emptyReply();
  return { reply, model: (data && data.model) || model, usage: (data && data.usage) || null };
}

async function callGemini(provider, messages, model) {
  const system = messages.filter((m) => m.role === 'system').map((m) => m.content).join('\n\n');
  const turns = [];
  for (const message of messages) {
    if (message.role === 'system') continue;
    const role = message.role === 'assistant' ? 'model' : 'user';
    const last = turns[turns.length - 1];
    if (last && last.role === role) last.parts[0].text += '\n\n' + message.content;
    else turns.push({ role, parts: [{ text: message.content }] });
  }
  if (!turns.length) {
    const error = new Error('보낼 메시지가 없어.');
    error.code = 'MESSAGES_REQUIRED';
    throw error;
  }
  const url =
    'https://generativelanguage.googleapis.com/v1beta/models/' +
    encodeURIComponent(model) +
    ':generateContent?key=' +
    encodeURIComponent(provider.key);
  const payload = { contents: turns };
  if (system) payload.systemInstruction = { parts: [{ text: system }] };
  const maxTokens = Number(env('AI_MAX_TOKENS'));
  if (Number.isFinite(maxTokens) && maxTokens > 0) payload.generationConfig = { maxOutputTokens: Math.floor(maxTokens) };

  const response = await fetchWithTimeout(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload)
  });
  const text = await response.text();
  const data = parseJson(text);
  if (!response.ok) throw upstreamError(response.status, detailOf(data, text));
  const candidate = data && data.candidates && data.candidates[0];
  const parts = (candidate && candidate.content && candidate.content.parts) || [];
  const reply = parts
    .map((part) => part.text || '')
    .join('')
    .trim();
  if (!reply) throw emptyReply();
  return { reply, model: (data && data.modelVersion) || model, usage: (data && data.usageMetadata) || null };
}

async function callBackend(provider, messages, model, mode) {
  const headers = { 'Content-Type': 'application/json' };
  if (provider.key) headers.Authorization = 'Bearer ' + provider.key;
  const response = await fetchWithTimeout(provider.base + '/chat', {
    method: 'POST',
    headers,
    body: JSON.stringify({ model, messages, mode, stream: false })
  });
  const text = await response.text();
  const data = parseJson(text);
  if (!response.ok) throw upstreamError(response.status, detailOf(data, text));
  const reply = String((data && (data.reply || (data.message && data.message.content) || data.content)) || '').trim();
  if (!reply) throw emptyReply();
  return { reply, model: (data && data.model) || model, usage: (data && data.usage) || null };
}

/** 실제 호출. 실패는 code 가 붙은 Error 로 던진다 (chat.js 가 상태코드로 바꾼다). */
export async function complete(provider, { messages, model, mode }) {
  const chosen = model || provider.model;
  if (!chosen) {
    const error = new Error('모델 이름이 없어.');
    error.code = 'MODEL_REQUIRED';
    throw error;
  }
  if (provider.kind === 'backend') return callBackend(provider, messages, chosen, mode);
  if (provider.kind === 'gemini') return callGemini(provider, messages, chosen);
  return callOpenAICompatible(provider, messages, chosen);
}

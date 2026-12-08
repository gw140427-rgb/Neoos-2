import { router, json, error, ai, secrets } from '@appdeploy/sdk';

type ChatMessage = { role: 'user' | 'assistant'; content: string };
type Provider = 'appdeploy' | 'gemini' | 'openrouter' | 'groq' | 'huggingface';

const providerSecrets: Record<Exclude<Provider, 'appdeploy'>, string> = {
  gemini: 'GEMINI_API_KEY',
  openrouter: 'OPENROUTER_API_KEY',
  groq: 'GROQ_API_KEY',
  huggingface: 'HUGGINGFACE_API_KEY',
};

const providerModels: Record<Exclude<Provider, 'appdeploy'>, string> = {
  gemini: 'gemini-2.5-flash',
  openrouter: 'openrouter/free',
  groq: 'llama-3.3-70b-versatile',
  huggingface: 'Qwen/Qwen2.5-7B-Instruct',
};

const systemPrompt = '너는 친절하고 정확한 한국어 AI 채팅 도우미 양양 AI다. 사용자의 언어에 맞춰 답하고, 모르는 내용은 모른다고 말하며, 어린 사용자에게도 안전하고 이해하기 쉽게 설명한다. API 키나 비밀 설정값을 출력하거나 요청하지 않는다.';

async function generateExternal(provider: Exclude<Provider, 'appdeploy'>, apiKey: string, messages: ChatMessage[]) {
  const model = providerModels[provider];
  if (provider === 'gemini') {
    const response = await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent?key=${encodeURIComponent(apiKey)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        systemInstruction: { parts: [{ text: systemPrompt }] },
        contents: messages.map(message => ({
          role: message.role === 'assistant' ? 'model' : 'user',
          parts: [{ text: message.content }],
        })),
        generationConfig: { maxOutputTokens: 1200, temperature: 0.7 },
      }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data?.error?.message || `Gemini 요청 실패 (HTTP ${response.status})`);
    const answer = Array.isArray(data?.candidates?.[0]?.content?.parts)
      ? data.candidates[0].content.parts.map((part: { text?: string }) => part.text || '').join('').trim()
      : '';
    if (!answer) throw new Error('Gemini가 빈 답변을 반환했어요.');
    return { text: answer, model };
  }

  const endpoint = provider === 'openrouter'
    ? 'https://openrouter.ai/api/v1/chat/completions'
    : provider === 'groq'
      ? 'https://api.groq.com/openai/v1/chat/completions'
      : 'https://router.huggingface.co/v1/chat/completions';
  const headers: Record<string, string> = {
    'Authorization': `Bearer ${apiKey}`,
    'Content-Type': 'application/json',
  };
  if (provider === 'openrouter') {
    headers['HTTP-Referer'] = 'https://ai-pfiogw.v2.appdeploy.ai/';
    headers['X-Title'] = 'YangYang AI';
  }
  const response = await fetch(endpoint, {
    method: 'POST',
    headers,
    body: JSON.stringify({
      model,
      messages: [{ role: 'system', content: systemPrompt }, ...messages],
      max_tokens: 1200,
      temperature: 0.7,
    }),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const providerMessage = typeof data?.error?.message === 'string' ? data.error.message : '';
    throw new Error(providerMessage || `${provider} 요청 실패 (HTTP ${response.status})`);
  }
  const answer = typeof data?.choices?.[0]?.message?.content === 'string'
    ? data.choices[0].message.content.trim()
    : '';
  if (!answer) throw new Error(`${provider}가 빈 답변을 반환했어요.`);
  return { text: answer, model: data?.model || model };
}

export const handler = router({
  'GET /api/_healthcheck': [async () => json({ message: 'Success' })],
  'GET /api/providers': [
    async () => {
      try {
        const names = await secrets.listSecretNames();
        return json({
          configured: {
            gemini: names.includes('GEMINI_API_KEY'),
            openrouter: names.includes('OPENROUTER_API_KEY'),
            groq: names.includes('GROQ_API_KEY'),
            huggingface: names.includes('HUGGINGFACE_API_KEY'),
          },
          models: providerModels,
        });
      } catch (err) {
        console.error('Provider status check failed', err);
        return json({ configured: { gemini: false, openrouter: false, groq: false, huggingface: false }, models: providerModels });
      }
    },
  ],
  'POST /api/chat': [
    async ({ body }) => {
      const payload = body as { messages?: ChatMessage[]; provider?: Provider };
      const provider = payload?.provider ?? 'appdeploy';
      if (!['appdeploy', 'gemini', 'openrouter', 'groq', 'huggingface'].includes(provider)) {
        return error('지원하지 않는 AI 제공자예요.', 400);
      }
      const messages = Array.isArray(payload?.messages) ? payload.messages : [];
      const safeMessages = messages
        .filter(item => item && (item.role === 'user' || item.role === 'assistant') && typeof item.content === 'string')
        .slice(-20)
        .map(item => ({ role: item.role, content: item.content.slice(0, 8000) }));
      if (!safeMessages.length || safeMessages[safeMessages.length - 1].role !== 'user') {
        return error('메시지를 입력해 주세요.', 400);
      }
      try {
        if (provider === 'appdeploy') {
          const result = await ai.generate({
            system: systemPrompt,
            messages: safeMessages,
            maxTokens: 1200,
            thinkingMode: 'FAST',
          });
          const answer = typeof result?.text === 'string' ? result.text.trim() : '';
          if (!answer) return error('AI가 답변을 만들지 못했습니다. 다시 시도해 주세요.', 502);
          return json({ text: answer, provider, model: 'AppDeploy AI' });
        }
        const secretName = providerSecrets[provider];
        const names = await secrets.listSecretNames();
        if (!names.includes(secretName)) {
          return error(`${provider} API 키가 아직 설정되지 않았어요. 제공자 API 키를 안전한 설정 링크에서 등록해 주세요.`, 424);
        }
        const apiKey = await secrets.readSecret(secretName);
        const result = await generateExternal(provider, apiKey, safeMessages);
        return json({ ...result, provider });
      } catch (err) {
        const message = err instanceof Error ? err.message : '알 수 없는 오류';
        console.error('AI chat generation failed', { provider, message });
        return error(`AI 응답 실패: ${message.slice(0, 240)}`, 502);
      }
    },
  ],
});

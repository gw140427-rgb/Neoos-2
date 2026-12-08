import React, { useEffect, useState } from "react";
import "./yangyang-ai.css";

const PROVIDERS = {
  gemini: {
    label: "Google Gemini",
    placeholder: "Google AI Studio API key",
    model: "gemini-2.5-flash",
    models: ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"],
    help: "Google AI Studio에서 키를 발급할 수 있어요. 모델 제공 여부와 무료 한도는 계정에 따라 달라요.",
  },
  openrouter: {
    label: "OpenRouter (여러 회사)",
    placeholder: "OpenRouter API key",
    model: "openrouter/free",
    models: ["openrouter/free"],
    help: "openrouter/free는 사용 가능한 무료 모델을 라우팅해요. 다른 모델 ID도 직접 입력할 수 있어요.",
  },
  groq: {
    label: "Groq",
    placeholder: "Groq API key",
    model: "llama-3.3-70b-versatile",
    models: ["llama-3.3-70b-versatile", "openai/gpt-oss-120b", "openai/gpt-oss-20b"],
    help: "Groq에서 계정에 제공되는 모델과 무료 한도를 확인하세요.",
  },
  huggingface: {
    label: "Hugging Face",
    placeholder: "Hugging Face token",
    model: "Qwen/Qwen2.5-Coder-32B-Instruct",
    models: ["Qwen/Qwen2.5-Coder-32B-Instruct", "meta-llama/Llama-3.3-70B-Instruct", "deepseek-ai/DeepSeek-R1"],
    help: "Inference Providers에서 토큰 권한, 모델 지원 여부와 무료 한도를 확인하세요.",
  },
  deepseek: {
    label: "DeepSeek",
    placeholder: "DeepSeek API key",
    model: "deepseek-chat",
    models: ["deepseek-chat", "deepseek-reasoner"],
    help: "DeepSeek API 키와 계정의 모델 이용 가능 여부가 필요해요.",
  },
  qwen: {
    label: "Qwen / Alibaba Cloud",
    placeholder: "Alibaba Cloud Model Studio API key",
    model: "qwen-plus",
    models: ["qwen-plus", "qwen-turbo", "qwen-max", "qwen-long"],
    help: "국제 엔드포인트를 사용해요. 계정 지역과 Model Studio에서 지원되는 모델을 확인하세요.",
  },
  zai: {
    label: "Z.ai / GLM",
    placeholder: "Z.ai API key",
    model: "glm-4.5",
    models: ["glm-4.5", "glm-4.5-air", "glm-4.5-flash"],
    help: "Z.ai 계정에서 모델 ID와 API 이용 가능 여부를 확인하세요.",
  },
  mistral: {
    label: "Mistral AI",
    placeholder: "Mistral API key",
    model: "mistral-small-latest",
    models: ["mistral-small-latest", "mistral-large-latest", "codestral-latest"],
    help: "Mistral API 키가 필요해요. 모델 별칭과 사용 가능 여부는 제공자에서 확인하세요.",
  },
};

const initialMessages = [{
  role: "assistant",
  content: "안녕! 나는 양양 AI야. 제공자를 선택하고 API 키를 입력하면 실제 AI 모델과 대화할 수 있어. API 키는 이 컴포넌트 메모리에만 보관하고 자동 저장하지 않아.",
}];

function loadMessages() {
  try {
    const saved = JSON.parse(localStorage.getItem("yangyang-ai-chat") || "null");
    if (!Array.isArray(saved)) return initialMessages;

    const valid = saved
      .filter(message =>
        message &&
        typeof message === "object" &&
        (message.role === "user" || message.role === "assistant") &&
        typeof message.content === "string"
      )
      .map(message => ({ role: message.role, content: message.content }))
      .slice(-80);

    return valid.length ? valid : initialMessages;
  } catch {
    return initialMessages;
  }
}

export default function YangYangAI() {
  const [provider, setProvider] = useState("openrouter");
  const [model, setModel] = useState(PROVIDERS.openrouter.model);
  const [apiKey, setApiKey] = useState("");
  const [messages, setMessages] = useState(loadMessages);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    try { localStorage.setItem("yangyang-ai-chat", JSON.stringify(messages.slice(-80))); } catch {}
  }, [messages]);

  function changeProvider(next) {
    setProvider(next);
    setModel(PROVIDERS[next].model);
    setError("");
  }

  async function requestAI(history) {
    const clean = history
      .filter(m => m && (m.role === "user" || m.role === "assistant") && typeof m.content === "string")
      .slice(-20)
      .map(m => ({ role: m.role, content: m.content }));

    if (provider === "gemini") {
      const contents = clean.map(m => ({
        role: m.role === "assistant" ? "model" : "user",
        parts: [{ text: m.content }],
      }));
      const response = await fetch(
        "https://generativelanguage.googleapis.com/v1beta/models/" +
          encodeURIComponent(model.trim()) + ":generateContent",
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "x-goog-api-key": apiKey.trim(),
          },
          body: JSON.stringify({
            contents,
            generationConfig: { temperature: 0.7, maxOutputTokens: 2048 },
          }),
        }
      );
      const data = await response.json();
      if (!response.ok) throw new Error(data?.error?.message || "Gemini 요청 실패");
      return (data.candidates?.[0]?.content?.parts || []).map(p => p.text || "").join("").trim();
    }

    const endpoints = {
      openrouter: "https://openrouter.ai/api/v1/chat/completions",
      groq: "https://api.groq.com/openai/v1/chat/completions",
      huggingface: "https://router.huggingface.co/v1/chat/completions",
      deepseek: "https://api.deepseek.com/chat/completions",
      qwen: "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions",
      zai: "https://api.z.ai/api/paas/v4/chat/completions",
      mistral: "https://api.mistral.ai/v1/chat/completions",
    };
    const response = await fetch(endpoints[provider], {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: "Bearer " + apiKey.trim(),
      },
      body: JSON.stringify({
        model: model.trim(),
        messages: clean,
        temperature: 0.7,
        max_tokens: 2048,
        stream: false,
      }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data?.error?.message || data?.message || ("HTTP " + response.status));
    return data.choices?.[0]?.message?.content?.trim() || "";
  }

  async function send(event) {
    event?.preventDefault();
    const text = input.trim();
    if (!text || busy) return;
    if (!apiKey.trim()) { setError("먼저 선택한 제공자의 API 키를 입력해 줘."); return; }
    if (!model.trim()) { setError("모델 이름을 입력해 줘."); return; }
    const next = [...messages, { role: "user", content: text }];
    setMessages(next);
    setInput("");
    setBusy(true);
    setError("");
    try {
      const answer = await requestAI(next);
      if (!answer) throw new Error("모델이 빈 응답을 반환했어. 모델 이름이나 제공자 상태를 확인해 줘.");
      setMessages(current => [...current, { role: "assistant", content: answer }]);
    } catch (err) {
      setError((err?.message || "요청 실패") + " · API 키, 모델 이름, 무료 한도 및 네트워크를 확인해 줘.");
    } finally {
      setBusy(false);
    }
  }

  return <div className="yyai">
    <header className="yyai-header">
      <div><div className="yyai-kicker">YANGYANG AI</div><h2>양양 AI 채팅</h2><p>무료 제공자 API · 실제 모델 연결</p></div>
      <button className="yyai-clear" onClick={() => { setMessages(initialMessages); setError(""); }}>대화 초기화</button>
    </header>
    <div className="yyai-config">
      <label>AI 제공자
        <select value={provider} onChange={e => changeProvider(e.target.value)}>
          {Object.entries(PROVIDERS).map(([key, p]) => <option key={key} value={key}>{p.label}</option>)}
        </select>
      </label>
      <label>모델 선택
        <select
          value={PROVIDERS[provider].models.includes(model) ? model : "__custom__"}
          onChange={e => setModel(e.target.value === "__custom__" ? "" : e.target.value)}
        >
          {PROVIDERS[provider].models.map(id => <option key={id} value={id}>{id}</option>)}
          <option value="__custom__">직접 모델 ID 입력…</option>
        </select>
      </label>
      {!PROVIDERS[provider].models.includes(model) && <label>사용자 지정 모델 ID
        <input value={model} onChange={e => setModel(e.target.value)} spellCheck="false" placeholder="예: 제공자가 안내한 모델 ID" />
      </label>}
      <label className="yyai-key">API 키 (화면에서만 입력)
        <input value={apiKey} onChange={e => setApiKey(e.target.value)} type="password" placeholder={PROVIDERS[provider].placeholder} autoComplete="off" />
      </label>
      <p className="yyai-help">{PROVIDERS[provider].help} API 키는 대화 기록에 저장하지 않아. 공용 기기라면 사용 후 키를 지워 줘.</p>
    </div>
    <div className="yyai-messages" aria-live="polite">
      {messages.map((m, i) => <div className={"yyai-message " + m.role} key={i}>
        <b>{m.role === "assistant" ? "양양 AI" : "나"}</b>
        <div className="yyai-message-text">{m.content}</div>
      </div>)}
      {busy && <div className="yyai-message assistant"><b>양양 AI</b><div className="yyai-message-text">모델에 요청 중…</div></div>}
    </div>
    {error && <div className="yyai-error" role="alert">{error}</div>}
    <form className="yyai-compose" onSubmit={send}>
      <textarea value={input} onChange={e => setInput(e.target.value)} placeholder="양양 AI에게 메시지 보내기…" rows={2} disabled={busy} />
      <button type="submit" disabled={busy || !input.trim()}>{busy ? "대기 중…" : "보내기"}</button>
    </form>
    <p className="yyai-footnote">API 제공자의 무료 한도·약관이 적용돼. 이 화면은 API 키를 서버로 보내지 않고 브라우저에서 제공자에게 직접 요청해.</p>
  </div>;
}

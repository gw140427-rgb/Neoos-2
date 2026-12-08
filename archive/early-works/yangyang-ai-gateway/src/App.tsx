import { useEffect, useMemo, useRef, useState } from 'react';
import { api } from '@appdeploy/client';
import {
  Bot,
  Plus,
  Send,
  Menu,
  MessageSquare,
  Sparkles,
  Trash2,
  PanelLeftClose,
  PanelLeftOpen,
} from 'lucide-react';

type Message = { role: 'user' | 'assistant'; content: string };
type Conversation = {
  id: string;
  title: string;
  messages: Message[];
  updatedAt: number;
};

const STORAGE_KEY = 'yangyang-ai-conversations-v1';
const PROVIDER_KEY = 'yangyang-ai-provider-v1';
type Provider = 'appdeploy' | 'gemini' | 'openrouter' | 'groq' | 'huggingface';
const providerOptions: { value: Provider; label: string; model: string }[] = [
  { value: 'appdeploy', label: '양양 AI 기본 모델', model: 'AppDeploy AI' },
  { value: 'gemini', label: 'Gemini · 2.5 Flash', model: 'gemini-2.5-flash' },
  { value: 'openrouter', label: 'OpenRouter · 무료 모델 라우터', model: 'openrouter/free' },
  { value: 'groq', label: 'Groq · Llama 3.3 70B', model: 'llama-3.3-70b-versatile' },
  { value: 'huggingface', label: 'Hugging Face · Qwen 2.5 7B', model: 'Qwen/Qwen2.5-7B-Instruct' },
];
const starter: Conversation = {
  id: 'welcome',
  title: '새 대화',
  messages: [],
  updatedAt: Date.now(),
};

function loadConversations(): Conversation[] {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    const parsed = saved ? (JSON.parse(saved) as Conversation[]) : [];
    return Array.isArray(parsed) && parsed.length ? parsed : [starter];
  } catch {
    return [starter];
  }
}

function App() {
  const [conversations, setConversations] =
    useState<Conversation[]>(loadConversations);
  const [activeId, setActiveId] = useState(
    () => loadConversations()[0]?.id ?? starter.id
  );
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [errorText, setErrorText] = useState('');
  const [provider, setProvider] = useState<Provider>(() => {
    try {
      const saved = localStorage.getItem(PROVIDER_KEY);
      return providerOptions.some(item => item.value === saved) ? (saved as Provider) : 'appdeploy';
    } catch { return 'appdeploy'; }
  });
  const [providerStatus, setProviderStatus] = useState<Record<string, boolean>>({ appdeploy: true });
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const bottomRef = useRef<HTMLDivElement>(null);
  const active = useMemo(
    () =>
      conversations.find(c => c.id === activeId) ?? conversations[0] ?? starter,
    [conversations, activeId]
  );

  useEffect(() => {
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(conversations)); } catch {
      setErrorText('기기의 저장 공간이 부족해 대화 기록을 저장하지 못했어요. 오래된 대화를 삭제해 주세요.');
    }
  }, [conversations]);

  useEffect(() => {
    try { localStorage.setItem(PROVIDER_KEY, provider); } catch { /* provider remains selected for this session */ }
  }, [provider]);

  useEffect(() => {
    let mounted = true;
    api.get('/api/providers').then(result => {
      if (mounted && result.data?.configured && typeof result.data.configured === 'object') {
        setProviderStatus({ appdeploy: true, ...result.data.configured });
      }
    }).catch(() => { /* provider status is best-effort; send endpoint reports actionable errors */ });
    return () => { mounted = false; };
  }, []);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [active.messages, busy]);

  function updateActive(messages: Message[], title?: string) {
    setConversations(items =>
      items.map(c =>
        c.id === active.id
          ? {
              ...c,
              messages,
              title: title ?? c.title,
              updatedAt: Date.now(),
            }
          : c
      )
    );
  }

  function newChat() {
    const next: Conversation = {
      id: crypto.randomUUID(),
      title: '새 대화',
      messages: [],
      updatedAt: Date.now(),
    };
    setConversations(items => [next, ...items]);
    setActiveId(next.id);
    setInput('');
    setErrorText('');
  }

  async function sendMessage() {
    const text = input.trim();
    if (!text || busy) return;
    const history = [
      ...active.messages,
      { role: 'user' as const, content: text },
    ];
    updateActive(
      history,
      active.messages.length ? active.title : text.slice(0, 28)
    );
    setInput('');
    setBusy(true);
    setErrorText('');
    try {
      const result = await api.post('/api/chat', {
        provider,
        messages: history.slice(-20),
      });
      const answer =
        typeof result.data?.text === 'string' ? result.data.text.trim() : '';
      if (!answer)
        throw new Error('AI가 빈 답변을 보냈어요. 다시 시도해 주세요.');
      updateActive([...history, { role: 'assistant', content: answer }]);
    } catch (err) {
      const message =
        err instanceof Error ? err.message : '답변을 가져오지 못했어요.';
      setErrorText(message + ' 잠시 후 다시 시도해 주세요.');
    } finally {
      setBusy(false);
    }
  }

  function removeConversation(id: string) {
    const remaining = conversations.filter(c => c.id !== id);
    const safe = remaining.length
      ? remaining
      : [{ ...starter, id: crypto.randomUUID() }];
    setConversations(safe);
    if (id === activeId) setActiveId(safe[0].id);
  }

  return (
    <div className="app-shell">
      {sidebarOpen && (
        <aside className="sidebar">
          <div className="brand">
            <div className="brand-mark">
              <Sparkles size={20} />
            </div>
            <span>양양 AI</span>
          </div>
          <button className="new-chat" onClick={newChat}>
            <Plus size={18} /> 새 채팅
          </button>
          <div className="history-label">최근 대화</div>
          <div className="history-list">
            {conversations
              .slice()
              .sort((a, b) => b.updatedAt - a.updatedAt)
              .map(c => (
                <div
                  className={
                    'history-item ' + (c.id === activeId ? 'selected' : '')
                  }
                  key={c.id}
                >
                  <button
                    className="history-open"
                    onClick={() => {
                      setActiveId(c.id);
                      setErrorText('');
                    }}
                  >
                    <MessageSquare size={16} />
                    <span>{c.title}</span>
                  </button>
                  <button
                    className="icon-button delete-chat"
                    aria-label="대화 삭제"
                    onClick={() => removeConversation(c.id)}
                  >
                    <Trash2 size={14} />
                  </button>
                </div>
              ))}
          </div>
          <div className="sidebar-bottom">
            <div className="status-dot" />
            <span>AI 채팅 준비됨</span>
          </div>
        </aside>
      )}
      <main className="main-panel">
        <header className="topbar">
          <button
            className="icon-button"
            aria-label="사이드바 열기/닫기"
            onClick={() => setSidebarOpen(!sidebarOpen)}
          >
            {sidebarOpen ? (
              <PanelLeftClose size={19} />
            ) : (
              <PanelLeftOpen size={19} />
            )}
          </button>
          <div className="top-title">대화</div>
          <label className="provider-wrap">
            <span className="provider-caption">AI 모델</span>
            <select className="provider-select" aria-label="AI 모델 선택" value={provider} onChange={event => setProvider(event.target.value as Provider)}>
              {providerOptions.map(item => <option key={item.value} value={item.value}>{item.label}</option>)}
            </select>
            <span className={'provider-indicator ' + (providerStatus[provider] ? 'ready' : 'missing')} title={providerStatus[provider] ? 'API 연결 설정됨' : 'API 키 설정 필요'} />
          </label>
          <button
            className="mobile-new icon-button"
            aria-label="새 채팅"
            onClick={newChat}
          >
            <Plus size={20} />
          </button>
        </header>
        <section className="chat-area">
          {active.messages.length === 0 ? (
            <div className="welcome">
              <div className="welcome-orb">
                <Bot size={31} />
              </div>
              <p className="eyebrow">YOUR AI COMPANION</p>
              <h1>
                무엇이든 물어보세요<span>.</span>
              </h1>
              <p className="welcome-sub">
                궁금한 것부터 새로운 아이디어까지,
                <br className="desktop-break" /> 양양 AI와 함께 탐색해 봐요.
              </p>
              <div className="suggestions">
                {[
                  '인공지능을 쉽게 설명해 줘',
                  '재미있는 웹사이트 아이디어 알려 줘',
                  '오늘 배울 만한 신기한 과학 지식',
                ].map(suggestion => (
                  <button key={suggestion} onClick={() => setInput(suggestion)}>
                    {suggestion}
                    <span>↗</span>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="messages">
              {active.messages.map((message, index) => (
                <div className={'message-row ' + message.role} key={index}>
                  <div className="message-avatar">
                    {message.role === 'assistant' ? (
                      <Sparkles size={17} />
                    ) : (
                      '나'
                    )}
                  </div>
                  <div className="message-content">
                    <div className="message-author">
                      {message.role === 'assistant' ? '양양 AI' : '나'}
                    </div>
                    <div className="message-text">{message.content}</div>
                  </div>
                </div>
              ))}
              {busy && (
                <div className="message-row assistant">
                  <div className="message-avatar">
                    <Sparkles size={17} />
                  </div>
                  <div className="message-content">
                    <div className="message-author">양양 AI</div>
                    <div className="typing">
                      <i />
                      <i />
                      <i />
                    </div>
                  </div>
                </div>
              )}
              {errorText && (
                <div className="error-box">
                  {errorText}
                  <button
                    onClick={() => {
                      const last = active.messages[active.messages.length - 1];
                      if (last?.role === 'user') {
                        setInput(last.content);
                        setErrorText('');
                      }
                    }}
                  >
                    다시 입력하기
                  </button>
                </div>
              )}
              <div ref={bottomRef} />
            </div>
          )}
        </section>
        <div className="composer-wrap">
          <form
            className="composer"
            onSubmit={event => {
              event.preventDefault();
              void sendMessage();
            }}
          >
            <textarea
              value={input}
              onChange={event => setInput(event.target.value)}
              onKeyDown={event => {
                if (event.key === 'Enter' && !event.shiftKey) {
                  event.preventDefault();
                  void sendMessage();
                }
              }}
              placeholder="양양 AI에게 메시지 보내기..."
              rows={1}
              aria-label="메시지 입력"
            />
            <button
              className="send-button"
              type="submit"
              disabled={!input.trim() || busy}
              aria-label="메시지 보내기"
            >
              <Send size={18} />
            </button>
          </form>
          <p className="disclaimer">
            {provider === 'appdeploy' ? '기본 AI 서비스 사용 중' : providerStatus[provider] ? '선택한 제공자의 API 키가 설정되어 있어요.' : '선택한 제공자는 API 키 설정이 필요해요.'} · AI 답변은 틀릴 수 있어요. 중요한 정보는 한 번 더 확인해 주세요.
          </p>
        </div>
      </main>
    </div>
  );
}

export default App;

"""Native Tk desktop chat for NeoOS PC Edition.

API keys stay in this process's memory and are never written to disk.
Cloud requests require an explicit per-session opt-in because provider pricing
and free quotas can change. The app only uses OpenAI-compatible chat endpoints.
"""
from __future__ import annotations

import threading
import tkinter as tk
from tkinter import messagebox, ttk
from urllib.parse import urlparse

from providers import OpenAICompatibleProvider, ProviderError

PROVIDERS = {
    "Local Ollama": {
        "base_url": "http://127.0.0.1:11434",
        "models": ["llama3.2", "qwen2.5", "gemma3"],
        "key_required": False,
        "note": "로컬 Ollama 서버가 실행 중이어야 해요. 모델 이름은 설치된 모델과 일치해야 해요.",
    },
    "OpenRouter (여러 회사)": {
        "base_url": "https://openrouter.ai/api/v1",
        "models": ["openrouter/free", "deepseek/deepseek-chat-v3-0324:free", "qwen/qwen3-4b:free"],
        "key_required": True,
        "note": "여러 회사의 모델을 연결해요. 무료 모델 가용성은 바뀔 수 있어요.",
    },
    "Google Gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "models": ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"],
        "key_required": True,
        "note": "Google OpenAI-compatible endpoint. API 키와 모델 이용 가능 여부가 필요해요.",
        "chat_path": "/chat/completions",
    },
    "Groq": {
        "base_url": "https://api.groq.com/openai",
        "models": ["llama-3.3-70b-versatile", "openai/gpt-oss-120b", "openai/gpt-oss-20b"],
        "key_required": True,
        "note": "모델 제공 여부와 무료 한도는 Groq 계정에서 확인해 주세요.",
    },
    "DeepSeek": {
        "base_url": "https://api.deepseek.com",
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "key_required": True,
        "note": "DeepSeek API 키와 계정의 모델 이용 가능 여부가 필요해요.",
    },
    "Qwen / Alibaba Cloud": {
        "base_url": "https://dashscope-intl.aliyuncs.com/compatible-mode",
        "models": ["qwen-plus", "qwen-turbo", "qwen-max", "qwen-long"],
        "key_required": True,
        "note": "국제 Model Studio endpoint. 지역/계정에 따라 모델이 다를 수 있어요.",
    },
    "Z.ai / GLM": {
        "base_url": "https://api.z.ai/api/paas/v4",
        "chat_path": "/chat/completions",
        "models": ["glm-4.5", "glm-4.5-air", "glm-4.5-flash"],
        "key_required": True,
        "note": "Z.ai API 키와 계정에서 지원하는 모델 ID가 필요해요.",
    },
    "Mistral AI": {
        "base_url": "https://api.mistral.ai",
        "models": ["mistral-small-latest", "mistral-large-latest", "codestral-latest"],
        "key_required": True,
        "note": "Mistral API 키와 모델 이용 가능 여부가 필요해요.",
    },
    "Hugging Face": {
        "base_url": "https://router.huggingface.co",
        "models": ["Qwen/Qwen2.5-Coder-32B-Instruct", "deepseek-ai/DeepSeek-R1"],
        "key_required": True,
        "note": "Inference Providers 토큰 권한과 모델 라우팅 지원을 확인해 주세요.",
    },
}

class YangYangDesktop:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("NeoOS PC Edition · YangYang AI")
        self.root.geometry("900x700")
        self.root.minsize(680, 520)
        self.messages: list[dict[str, str]] = [
            {"role": "system", "content": "너는 NeoOS PC Edition의 양양 AI야. 정확하고 친절하게 한국어로 답해."}
        ]
        self.busy = False
        self._build()

    def _build(self) -> None:
        outer = ttk.Frame(self.root, padding=12)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="양양 AI", font=("", 18, "bold")).pack(anchor="w")
        ttk.Label(outer, text="모델 제공자를 선택하세요. API 키는 저장하지 않고 앱을 닫으면 메모리에서 사라져요.").pack(anchor="w", pady=(2, 10))

        settings = ttk.LabelFrame(outer, text="모델 설정", padding=10)
        settings.pack(fill="x")
        settings.columnconfigure(1, weight=1)
        settings.columnconfigure(3, weight=2)

        ttk.Label(settings, text="제공자").grid(row=0, column=0, sticky="w", padx=(0, 6), pady=4)
        self.provider = tk.StringVar(value="Local Ollama")
        self.provider_box = ttk.Combobox(settings, textvariable=self.provider, values=list(PROVIDERS), state="readonly", width=24)
        self.provider_box.grid(row=0, column=1, sticky="ew", padx=(0, 12), pady=4)
        self.provider_box.bind("<<ComboboxSelected>>", self._provider_changed)

        ttk.Label(settings, text="모델 ID").grid(row=0, column=2, sticky="w", padx=(0, 6), pady=4)
        self.model = tk.StringVar(value=PROVIDERS["Local Ollama"]["models"][0])
        self.model_box = ttk.Combobox(settings, textvariable=self.model, values=PROVIDERS["Local Ollama"]["models"], state="normal")
        self.model_box.grid(row=0, column=3, sticky="ew", pady=4)

        ttk.Label(settings, text="API 기본 주소").grid(row=1, column=0, sticky="w", padx=(0, 6), pady=4)
        self.endpoint = tk.StringVar(value=PROVIDERS["Local Ollama"]["base_url"])
        ttk.Entry(settings, textvariable=self.endpoint).grid(row=1, column=1, columnspan=3, sticky="ew", pady=4)

        ttk.Label(settings, text="API 키").grid(row=2, column=0, sticky="w", padx=(0, 6), pady=4)
        self.api_key = tk.StringVar()
        ttk.Entry(settings, textvariable=self.api_key, show="•").grid(row=2, column=1, columnspan=3, sticky="ew", pady=4)

        self.cloud_consent = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            settings,
            text="클라우드 API 요청 허용 (요금·무료 한도는 제공자 정책 확인)",
            variable=self.cloud_consent,
        ).grid(row=3, column=0, columnspan=4, sticky="w", pady=(5, 2))
        self.note = tk.StringVar(value=PROVIDERS["Local Ollama"]["note"])
        ttk.Label(settings, textvariable=self.note, wraplength=800).grid(row=4, column=0, columnspan=4, sticky="w", pady=(3, 0))

        chat_frame = ttk.LabelFrame(outer, text="대화", padding=8)
        chat_frame.pack(fill="both", expand=True, pady=(10, 8))
        self.chat = tk.Text(chat_frame, wrap="word", state="disabled", height=16)
        self.chat.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(chat_frame, command=self.chat.yview)
        scroll.pack(side="right", fill="y")
        self.chat.configure(yscrollcommand=scroll.set)

        send_frame = ttk.Frame(outer)
        send_frame.pack(fill="x")
        self.input = tk.Text(send_frame, height=3, wrap="word")
        self.input.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.input.bind("<Control-Return>", self._send_shortcut)
        self.send_button = ttk.Button(send_frame, text="보내기 (Ctrl+Enter)", command=self.send)
        self.send_button.pack(side="right", anchor="s")
        self.status = tk.StringVar(value="준비됨 · API 키는 디스크에 저장되지 않아요.")
        ttk.Label(outer, textvariable=self.status).pack(anchor="w", pady=(6, 0))

    def _provider_changed(self, _event=None) -> None:
        config = PROVIDERS[self.provider.get()]
        self.endpoint.set(config["base_url"])
        self.model_box.configure(values=config["models"])
        self.model.set(config["models"][0])
        self.api_key.set("")
        self.note.set(config["note"])
        if self.provider.get() == "Local Ollama":
            self.cloud_consent.set(False)

    def _append(self, who: str, content: str) -> None:
        self.chat.configure(state="normal")
        self.chat.insert("end", f"{who}\n{content}\n\n")
        self.chat.see("end")
        self.chat.configure(state="disabled")

    def _send_shortcut(self, _event=None):
        self.send()
        return "break"

    def send(self) -> None:
        if self.busy:
            return
        prompt = self.input.get("1.0", "end").strip()
        if not prompt:
            return
        name = self.provider.get()
        config = PROVIDERS[name]
        endpoint = self.endpoint.get().strip().rstrip("/")
        model = self.model.get().strip()
        key = self.api_key.get()
        if not endpoint.startswith(("https://", "http://")) or not model:
            messagebox.showerror("설정 확인", "API 기본 주소와 모델 ID를 확인해 주세요.")
            return
        host = (urlparse(endpoint).hostname or "").lower()
        local = host in {"127.0.0.1", "localhost", "::1"}
        if not local and not self.cloud_consent.get():
            messagebox.showwarning("클라우드 요청 확인", "클라우드 요청을 보내려면 요금과 한도를 확인한 뒤 동의 항목을 체크해 주세요.")
            return
        if config["key_required"] and not key.strip():
            messagebox.showwarning("API 키 필요", f"{name} 제공자의 API 키를 입력해 주세요.")
            return

        self.input.delete("1.0", "end")
        self.messages.append({"role": "user", "content": prompt})
        self._append("나", prompt)
        self.busy = True
        self.send_button.configure(state="disabled")
        self.status.set(f"{name} · {model} 응답 대기 중…")
        threading.Thread(
            target=self._request,
            args=(name, endpoint, model, key, local),
            daemon=True,
        ).start()

    def _request(self, name: str, endpoint: str, model: str, key: str, local: bool) -> None:
        try:
            config = PROVIDERS[name]
            provider = OpenAICompatibleProvider(
                endpoint,
                api_key=key or None,
                timeout_seconds=90,
                chat_path=config.get("chat_path", "/v1/chat/completions"),
            )
            result = provider.chat(model=model, messages=list(self.messages), max_tokens=1024)
            self.root.after(0, self._success, name, model, result.text)
        except (ProviderError, ValueError) as exc:
            self.root.after(0, self._failure, str(exc))
        except Exception as exc:
            self.root.after(0, self._failure, f"요청 처리 실패: {type(exc).__name__}")

    def _success(self, name: str, model: str, answer: str) -> None:
        self.messages.append({"role": "assistant", "content": answer})
        self._append(f"양양 AI · {name} / {model}", answer)
        self._finish("응답 완료")

    def _failure(self, error: str) -> None:
        self._append("오류", error)
        self._finish("요청 실패 · 제공자 주소, 모델 ID, 네트워크, API 키를 확인해 주세요.")

    def _finish(self, status: str) -> None:
        self.busy = False
        self.send_button.configure(state="normal")
        self.status.set(status)


def main() -> None:
    root = tk.Tk()
    YangYangDesktop(root)
    root.mainloop()


if __name__ == "__main__":
    main()

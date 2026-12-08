import React, { useEffect, useMemo, useState } from "react";
import { createRoot } from "react-dom/client";
import "./style.css";
import YangYangAI from "./yangyang-ai.jsx";

const APPS = [
  { id: "linux", name: "Linux", icon: "🐧", title: "실제 Linux 프로젝트" },
  { id: "files", name: "Files Demo", icon: "📁", title: "데모 파일 관리자" },
  { id: "notes", name: "Notes", icon: "📝", title: "메모" },
  { id: "terminal", name: "Terminal Demo", icon: "⌨️", title: "데모 터미널" },
  { id: "settings", name: "Settings", icon: "⚙️", title: "설정" },
  { id: "about", name: "NeoOS Lab", icon: "◈", title: "프로젝트 정보" },
  { id: "yangyang-ai", name: "YangYang AI", icon: "🤖", title: "양양 AI 채팅" },
];

const DEFAULT_FILES = {
  "README.txt": "Welcome to NeoOS Lab. This is a browser demo.",
};

function readStoredFiles() {
  try {
    const raw = localStorage.getItem("neoos-files");
    if (!raw) return DEFAULT_FILES;

    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return DEFAULT_FILES;
    }

    return Object.fromEntries(
      Object.entries(parsed).filter(
        ([name, content]) => typeof name === "string" && typeof content === "string",
      ),
    );
  } catch {
    return DEFAULT_FILES;
  }
}

function readStoredString(key, fallback) {
  try {
    return localStorage.getItem(key) ?? fallback;
  } catch {
    return fallback;
  }
}

function App() {
  const [windows, setWindows] = useState([]);
  const [active, setActive] = useState(null);
  const [boot, setBoot] = useState(true);
  const [dark, setDark] = useState(() => readStoredString("neoos-dark", "true") !== "false");
  const [wall, setWall] = useState(() => readStoredString("neoos-wall", "aurora"));
  const [files, setFiles] = useState(readStoredFiles);
  const [note, setNote] = useState(() =>
    readStoredString("neoos-note", "NeoOS Lab에 오신 것을 환영합니다."),
  );
  const [query, setQuery] = useState("");
  const [searchOpen, setSearchOpen] = useState(false);

  useEffect(() => {
    const timer = setTimeout(() => setBoot(false), 500);
    return () => clearTimeout(timer);
  }, []);

  useEffect(() => {
    try {
      localStorage.setItem("neoos-files", JSON.stringify(files));
    } catch {
      // Browser storage may be unavailable or full; the demo remains usable in memory.
    }
  }, [files]);

  useEffect(() => {
    try {
      localStorage.setItem("neoos-note", note);
    } catch {
      // Keep the note in component state if browser storage is unavailable.
    }
  }, [note]);

  useEffect(() => {
    try {
      localStorage.setItem("neoos-dark", String(dark));
    } catch {}
  }, [dark]);

  useEffect(() => {
    try {
      localStorage.setItem("neoos-wall", wall);
    } catch {}
  }, [wall]);

  const openWindow = (id) => {
    setWindows((current) => (current.includes(id) ? current : [...current, id]));
    setActive(id);
  };

  const closeWindow = (id) => {
    setWindows((current) => current.filter((item) => item !== id));
    setActive((current) => (current === id ? null : current));
  };

  const toggleWindow = (id) => {
    if (windows.includes(id)) {
      setActive((current) => (current === id ? null : id));
    } else {
      openWindow(id);
    }
  };

  const fileNames = useMemo(() => Object.keys(files).sort(), [files]);
  const filteredApps = useMemo(
    () => APPS.filter((app) => app.name.toLowerCase().includes(query.toLowerCase())),
    [query],
  );

  if (boot) {
    return (
      <div className="boot">
        <div className="boot-logo">◈</div>
        <h1>
          NEO<span>OS</span>
        </h1>
        <p>Starting NeoOS Lab demo…</p>
        <div className="loader" />
      </div>
    );
  }

  const now = new Date();

  return (
    <main className={`os ${dark ? "dark" : "light"} wall-${wall}`}>
      <div className="topbar">
        <div className="top-brand">
          ◈ <b>NeoOS Lab</b>
        </div>
        <div className="top-center">
          {now.toLocaleDateString("ko-KR", {
            weekday: "short",
            month: "long",
            day: "numeric",
          })}
        </div>
        <div className="top-right">
          <span>● DEMO</span>
          <span>
            {now.toLocaleTimeString("ko-KR", {
              hour: "2-digit",
              minute: "2-digit",
            })}
          </span>
        </div>
      </div>

      <section className="desktop">
        <div className="welcome">
          <div>
            <p className="eyebrow">NEOOS LAB · EXPERIMENTAL</p>
            <h1>Linux, Web, AI.</h1>
            <p>실제 Linux와 브라우저 데모를 구분해 확인하세요.</p>
          </div>
          <button onClick={() => openWindow("about")}>프로젝트 정보 →</button>
        </div>

        <div className="icons">
          {filteredApps.map((app) => (
            <button
              className="app-icon"
              key={app.id}
              onClick={() => toggleWindow(app.id)}
              onDoubleClick={() => openWindow(app.id)}
              aria-label={app.title}
            >
              <span>{app.icon}</span>
              <small>{app.name}</small>
            </button>
          ))}
        </div>

        {windows.map((id, index) => (
          <Window
            key={id}
            app={APPS.find((app) => app.id === id)}
            index={index}
            active={active === id}
            onFocus={() => setActive(id)}
            onClose={() => closeWindow(id)}
          >
            <AppContent
              id={id}
              files={files}
              setFiles={setFiles}
              note={note}
              setNote={setNote}
              dark={dark}
              setDark={setDark}
              wall={wall}
              setWall={setWall}
              fileNames={fileNames}
            />
          </Window>
        ))}
      </section>

      <div className="dock">
        {APPS.map((app) => (
          <button
            key={app.id}
            className={active === app.id ? "selected" : ""}
            onClick={() => toggleWindow(app.id)}
            title={app.title}
            aria-label={app.title}
          >
            {app.icon}
          </button>
        ))}
        <i />
        <button
          onClick={() => setSearchOpen((current) => !current)}
          title="앱 검색"
          aria-label="앱 검색"
        >
          🔎
        </button>
      </div>

      {searchOpen && (
        <div className="search">
          <input
            autoFocus
            placeholder="NeoOS Lab에서 앱 검색…"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Escape") {
                setSearchOpen(false);
                setQuery("");
              }
            }}
          />
          <div>
            {filteredApps.map((app) => (
              <button
                key={app.id}
                onClick={() => {
                  openWindow(app.id);
                  setSearchOpen(false);
                  setQuery("");
                }}
              >
                {app.icon} {app.name}
              </button>
            ))}
          </div>
        </div>
      )}
    </main>
  );
}

function Window({ app, index, active, onFocus, onClose, children }) {
  if (!app) return null;

  return (
    <div
      className={`window ${active ? "active" : ""}`}
      style={{ zIndex: active ? 100 : 10 + index }}
      onMouseDown={onFocus}
    >
      <div className="titlebar">
        <div>
          <span>{app.icon}</span>
          <b>{app.title}</b>
        </div>
        <button onClick={onClose} aria-label="창 닫기">
          ×
        </button>
      </div>
      <div className="window-body">{children}</div>
    </div>
  );
}

function AppContent({
  id,
  files,
  setFiles,
  note,
  setNote,
  dark,
  setDark,
  wall,
  setWall,
  fileNames,
}) {
  if (id === "yangyang-ai") return <YangYangAI />;

  if (id === "linux") {
    return (
      <div className="linux-hub">
        <div className="linux-hub-hero">
          <span className="linux-penguin">🐧</span>
          <div>
            <h2>NeoOS Linux</h2>
            <p>실제 Linux 기반 프로젝트입니다. 브라우저 시뮬레이터와 별도로 관리합니다.</p>
          </div>
        </div>

        <div className="linux-edition">
          <h3>PC Edition · x86_64</h3>
          <p>
            Archiso 기반 KDE Plasma 라이브 ISO 프로토타입입니다. 아직 정식 설치 배포판이
            아니며, 실제 PC 또는 가상 머신에서 검증해야 합니다.
          </p>
          <a
            href="https://github.com/gw140427-rgb/neoos/blob/main/os/README.md"
            target="_blank"
            rel="noreferrer"
          >
            PC Edition 문서 ↗
          </a>
          <a
            href="https://github.com/gw140427-rgb/neoos/actions/workflows/neoos-pc-iso.yml"
            target="_blank"
            rel="noreferrer"
          >
            ISO 빌드 결과 ↗
          </a>
        </div>

        <div className="linux-edition">
          <h3>Podroid · Debian 컨테이너</h3>
          <p>
            Podroid의 Alpine Linux에서 Docker로 제한된 Debian 컨테이너를 실행합니다.
            호스트 OS를 교체하지 않습니다.
          </p>
          <a
            href="https://github.com/gw140427-rgb/neoos/blob/main/README.md"
            target="_blank"
            rel="noreferrer"
          >
            실행 안내 ↗
          </a>
          <a
            href="https://github.com/gw140427-rgb/neoos/tree/main/linux"
            target="_blank"
            rel="noreferrer"
          >
            컨테이너 코드 ↗
          </a>
        </div>

        <div className="linux-warning">
          Linux 커널을 새로 만든 OS는 아닙니다. PC Edition은 Linux 커널을 사용하는 라이브 ISO
          실험판이고, Podroid 경로는 컨테이너입니다.
        </div>
      </div>
    );
  }

  if (id === "files") {
    return (
      <div className="files">
        <div className="file-head">
          <b>데모 파일 (브라우저 저장소)</b>
          <button
            onClick={() =>
              setFiles((current) => ({
                ...current,
                [`new-file-${Date.now()}.txt`]: "",
              }))
            }
          >
            ＋ 새 파일
          </button>
        </div>
        {fileNames.map((name) => (
          <div className="file-row" key={name}>
            <span>📄</span>
            <b>{name}</b>
            <small>{files[name]?.length || 0} bytes</small>
          </div>
        ))}
      </div>
    );
  }

  if (id === "notes") {
    return (
      <div className="notes">
        <textarea
          value={note}
          onChange={(event) => setNote(event.target.value)}
          placeholder="메모를 입력하세요…"
        />
        <small>자동 저장 · 브라우저 localStorage</small>
      </div>
    );
  }

  if (id === "settings") {
    return (
      <div className="settings">
        <h2>Settings</h2>
        <label>
          테마
          <button onClick={() => setDark((current) => !current)}>
            {dark ? "🌙 Dark" : "☀️ Light"}
          </button>
        </label>
        <label>
          배경
          <select value={wall} onChange={(event) => setWall(event.target.value)}>
            <option value="aurora">Aurora</option>
            <option value="midnight">Midnight</option>
            <option value="sky">Sky</option>
          </select>
        </label>
        <div className="setting-card">
          <b>NeoOS Lab</b>
          <span>브라우저 데모와 실제 Linux 실험판을 구분합니다.</span>
        </div>
      </div>
    );
  }

  if (id === "terminal") return <Terminal files={files} setFiles={setFiles} />;

  return (
    <div className="about">
      <div className="neo-mark">◈</div>
      <h2>NeoOS Lab</h2>
      <p>Experimental project hub</p>
      <p className="muted">
        브라우저 화면은 데모입니다. 실제 Linux 컨테이너와 PC Edition은 별도 프로젝트 경로에서
        관리하며, 검증되지 않은 기능은 완성 기능으로 표시하지 않습니다.
      </p>
      <div className="chips">
        <span>React + Vite</span>
        <span>Linux x86_64 prototype</span>
        <span>Podroid / Docker</span>
        <span>AI provider APIs</span>
      </div>
      <p className="muted">브라우저 파일·터미널은 실제 Linux 시스템에 접근하지 않습니다.</p>
    </div>
  );
}

function Terminal({ files, setFiles }) {
  const [output, setOutput] = useState([
    "NeoOS Lab Terminal Demo",
    "Browser simulation only. Type help to begin.",
  ]);
  const [input, setInput] = useState("");

  const runCommand = (command) => {
    const [program, ...args] = command.trim().split(/\s+/);
    if (!program) return;

    let result = "";
    switch (program) {
      case "help":
        result = "help  ls  cat  touch  rm  clear  neofetch  status  date";
        break;
      case "ls":
        result = Object.keys(files).sort().join("  ");
        break;
      case "cat":
        result = files[args[0]] ?? "파일 없음";
        break;
      case "touch":
        if (args[0]) {
          setFiles((current) => ({ ...current, [args[0]]: current[args[0]] ?? "" }));
          result = `${args[0]} created in browser demo`;
        } else {
          result = "usage: touch FILE";
        }
        break;
      case "rm":
        if (args[0]) {
          setFiles((current) => {
            const next = { ...current };
            delete next[args[0]];
            return next;
          });
          result = `${args[0]} removed from browser demo`;
        } else {
          result = "usage: rm FILE";
        }
        break;
      case "neofetch":
        result = "NeoOS Lab\nRuntime: Browser\nStorage: localStorage\nShell: simulated";
        break;
      case "status":
        result = "BROWSER DEMO ONLINE\nLOCAL STORAGE: best effort\nREAL LINUX: not connected";
        break;
      case "date":
        result = new Date().toLocaleString("ko-KR");
        break;
      case "clear":
        setOutput([]);
        return;
      default:
        result = `neo-shell: command not found: ${program}`;
    }

    setOutput((current) => [...current, `neo@demo:~$ ${command}`, result]);
  };

  return (
    <div className="terminal">
      <div className="term-notice">
        데모 터미널: 명령은 브라우저 안에서만 시뮬레이션되며 실제 Linux 셸에서 실행되지 않습니다.
      </div>
      <div className="term-out">
        {output.map((line, index) => (
          <div key={index}>{line}</div>
        ))}
      </div>
      <div className="term-input">
        <span>neo@demo:~$</span>
        <input
          autoFocus
          value={input}
          onChange={(event) => setInput(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              runCommand(input);
              setInput("");
            }
          }}
          aria-label="데모 터미널 명령"
        />
      </div>
    </div>
  );
}

createRoot(document.getElementById("root")).render(<App />);

"""Static checks for the NeoOS web apps: portal, cloud console, editor, game routes."""
import json
import re
import shutil
import subprocess
import tempfile
import os
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"


def read(relative):
    return (DOCS / relative).read_text(encoding="utf-8")


def node_binary():
    for name in ("node", "nodejs"):
        found = shutil.which(name)
        if found:
            return found
    local = Path.home() / ".local" / "bin" / "node"
    if local.exists():
        return str(local)
    return None


# Vercel Web Analytics is the only external script the pages may load: the
# bootstrap queue snippet plus the deferred insights script it feeds.
VERCEL_ANALYTICS_SRC = "/_vercel/insights/script.js"
VERCEL_ANALYTICS_BOOTSTRAP = (
    "window.va = window.va || function () { (window.vaq = window.vaq || []).push(arguments); };"
)


def inline_scripts(html):
    pattern = re.compile(r"<script(?P<attrs>[^>]*)>(?P<body>.*?)</script>", re.S)
    return [m.group("body") for m in pattern.finditer(html) if "src=" not in m.group("attrs")]


def is_vercel_analytics_bootstrap(body):
    """True only for that exact bootstrap snippet, never for extra code smuggled around it."""
    return " ".join(body.split()) == VERCEL_ANALYTICS_BOOTSTRAP


def remote_script_sources(html):
    pattern = re.compile(r"<script(?P<attrs>[^>]*)>", re.S)
    sources = []
    for match in pattern.finditer(html):
        src = re.search(r'src="(?P<src>[^"]*)"', match.group("attrs"))
        if src:
            sources.append(src.group("src"))
    return sources


class PortalTests(unittest.TestCase):
    def setUp(self):
        self.html = read("index.html")

    def test_portal_links_the_three_apps(self):
        for path in ("/cloud", "/editor", "/game", "/ai"):
            self.assertIn('href="%s"' % path, self.html)

    def test_portal_is_a_hub_of_what_actually_works(self):
        # 첫 화면은 "지금 바로 쓸 수 있는 것"부터: APK 3종 + 브라우저 앱 2종, 그리고 실험실 2종.
        for name in ("NeoEmu", "NeoVM", "ask-cli", "CapCut Studio", "콩밥 먹기", "NeoOS Cloud", "Neo AI 채팅"):
            self.assertIn(name, self.html)
        self.assertIn("지금 바로 써볼 수 있는 프로젝트", self.html)
        self.assertEqual(self.html.count('class="app '), 7)
        self.assertEqual(
            self.html.count('class="app cloud lab"') + self.html.count('class="app ai lab"'), 2,
            "서버 연동 프로젝트는 실험실 카드 2개로만 남는다",
        )

    def test_portal_never_advertises_an_outage_on_the_first_screen(self):
        # 서버가 꺼져 있어도 첫 방문자가 "고장 난 사이트"라고 읽지 않게 한다.
        self.assertNotIn("일부 장애", self.html)
        self.assertNotIn("/api/status", self.html)
        self.assertIn("실험실", self.html)

    def test_portal_offers_direct_downloads_and_the_ask_cli_one_liner(self):
        self.assertIn("curl -fsSL https://raw.githubusercontent.com/gw140427-rgb/ask-cli/main/install.sh | bash", self.html)
        self.assertIn('data-copy="curl -fsSL', self.html)
        # NeoEmu v1.0.5-neo (2026-12-15): the card links the release asset by its exact name
        self.assertIn("https://github.com/gw140427-rgb/NeoEmu/releases/download/v1.0.5-neo/NeoEmu-1.0.5-neo-app.aemu.plus.apk", self.html)
        self.assertIn("v1.0.5-neo", self.html)
        # the previous releases must not be advertised any more
        self.assertNotIn("v1.0.4-neo", self.html)
        self.assertNotIn("v1.0.3-neo", self.html)
        for url in (
            "https://github.com/gw140427-rgb/NeoEmu/releases/download/",
            "https://github.com/gw140427-rgb/Vectras-VM-Android/releases/download/",
            "https://github.com/gw140427-rgb/ask-cli",
        ):
            self.assertIn(url, self.html, url)

    def test_removed_legacy_sections(self):
        lowered = self.html.lower()
        self.assertNotIn("mcaddon", lowered)
        self.assertNotIn("마인크래프트", self.html)
        self.assertNotIn("jszip", lowered)
        self.assertNotIn("aws ec2", lowered)

    def test_hidden_panels_stay_hidden(self):
        editor = read("editor/index.html")
        cloud = read("cloud/index.html")
        self.assertIn(".stage-empty[hidden]{display:none}", editor)
        self.assertIn(".media-item[hidden]{display:none}", editor)
        self.assertIn(".banner[hidden]{display:none}", cloud)
        self.assertIn(".modal[hidden]{display:none}", cloud)

    def test_dark_theme_is_declared(self):
        self.assertIn('name="viewport"', self.html)
        self.assertIn("color-scheme:dark", self.html)


class CloudConsoleTests(unittest.TestCase):
    def setUp(self):
        self.html = read("cloud/index.html")

    def test_identity_and_navigation(self):
        # 일반 방문자용 화면: 기술 상품명 대신 "내 가상 서버"로 말한다.
        self.assertIn("<title>NeoOS Cloud", self.html)
        self.assertIn("내 가상 서버", self.html)
        for path in ('"/cloud"', '"/editor"', '"/game"'):
            self.assertIn(path, self.html)
        self.assertNotIn("AWS EC2", self.html)
        # 운영자용 백엔드 이름은 일반 화면에 노출하지 않는다.
        self.assertNotIn("Podroid", self.html)

    def test_admin_gate_has_no_embedded_ssh_password(self):
        self.assertNotIn("DEFAULT_PASSWORD", self.html)
        self.assertNotIn("neoos2026!", self.html)
        self.assertIn("sessionStorage.setItem(KEYS.admin", self.html)
        self.assertIn("function unlockAdmin()", self.html)
        self.assertIn("logoTaps>=5", self.html)

    def test_no_maintenance_overlay_blocks_the_console(self):
        self.assertNotIn('id="maintenanceOverlay"', self.html)
        self.assertNotIn("서버 운영이 일시 종료되었습니다", self.html)
        self.assertIn('id="engineBanner"', self.html)
        self.assertIn("setEngineMode('api')", self.html)
        self.assertIn("setEngineMode('local')", self.html)

    def test_credit_guardrails_and_expiry(self):
        self.assertIn("MAX_INSTANCES=8", self.html)
        self.assertIn("30분 뒤 자동 정리", self.html)
        self.assertIn("만료", self.html)
        self.assertIn("podroid-guest", self.html)

    def test_ask_cli_and_railway_quickstart(self):
        self.assertIn("https://raw.githubusercontent.com/gw140427-rgb/ask-cli/main/install.sh", self.html)
        self.assertIn("ssh railway.new", self.html)
        self.assertIn("2 vCPU", self.html)
        self.assertIn("Claude Code", self.html)
        self.assertIn("data-qs=", self.html)

    def test_instances_are_viewable_and_actions_are_reachable(self):
        self.assertIn("requireAdmin(", self.html)  # advanced endpoint settings only
        for action in ("rebootInstance", "stopInstance", "startInstance", "terminateInstance"):
            self.assertIn("async function %s(" % action, self.html)
        self.assertIn("function openWebTerminal(inst)", self.html)
        self.assertIn("function localShell(cmd,inst)", self.html)

    def test_cloud_console_works_without_a_backend(self):
        self.assertNotIn("CONTROL_ACTIONS_ENABLED", self.html)
        self.assertNotIn("제어 기능은 임시 비활성화", self.html)
        self.assertNotIn("현재 콘솔은 읽기 전용이야", self.html)
        self.assertIn("engine.mode==='local'", self.html)
        self.assertNotIn("neoos2026!", self.html)

    def test_no_remote_script_tags(self):
        # Only Vercel Analytics and the first-party Supabase auth module
        # (/auth.js, shared with the portal and /ai pages) may be loaded.
        allowed = {VERCEL_ANALYTICS_SRC, "/auth.js?v=20261213"}
        unexpected = [src for src in remote_script_sources(self.html) if src not in allowed]
        self.assertEqual(unexpected, [], "unexpected remote script tags: %s" % unexpected)


class EditorTests(unittest.TestCase):
    def setUp(self):
        self.html = read("editor/index.html")

    def test_capcut_studio_identity(self):
        self.assertIn("<title>NeoOS 캡컷 스튜디오", self.html)
        self.assertIn("NeoOS CapCut Studio", self.html)
        self.assertIn("color-scheme:dark", self.html)

    def test_preview_timeline_and_upload(self):
        for element_id in ("preview", "playBtn", "timeline", "fileInput", "dropZone"):
            self.assertIn('id="%s"' % element_id, self.html)
        self.assertIn("<canvas", self.html)
        self.assertIn("accept=\"video/*,image/*\"", self.html)

    def test_text_overlay_controls(self):
        self.assertIn('id="addText"', self.html)
        self.assertIn('id="textValue"', self.html)
        self.assertIn('id="textSize"', self.html)
        self.assertIn("drawTexts", self.html)

    def test_filters_and_speeds(self):
        for name in ("normal", "bw", "cyber", "vintage", "sepia"):
            self.assertIn('data-filter="%s"' % name, self.html)
        for speed in ("0.5", "1", "1.5", "2"):
            self.assertIn('data-speed="%s"' % speed, self.html)
        self.assertIn("Cyberpunk Blue", self.html)
        self.assertIn("Vintage Warm", self.html)

    def test_media_recorder_export(self):
        self.assertIn("MediaRecorder", self.html)
        self.assertIn("captureStream(30)", self.html)
        self.assertIn("video/mp4", self.html)
        self.assertIn("video/webm", self.html)
        self.assertIn("a.download", self.html)


class AiChatTests(unittest.TestCase):
    def setUp(self):
        self.html = read("ai/index.html")

    def test_model_picker_offers_only_the_registered_neo_1_series(self):
        # The live VPS has only the Neo-1 models pulled (3cbe7e8 removed the
        # Neo-2 buttons); a picker entry without a backend fails at send time.
        for model in ("neo-1-plus", "neo-1"):
            self.assertIn('data-model="%s"' % model, self.html)
        for absent in ("neo-2", "neo-2-plus", "neo-2-mini"):
            self.assertNotIn('data-model="%s"' % absent, self.html)
        for label in ("'neo-1-plus': 'Neo-1 Plus'", "'neo-1': 'Neo-1'"):
            self.assertIn(label, self.html)

    def test_selected_model_is_persisted_and_validated(self):
        self.assertIn("localStorage.getItem('neo-chat-model')", self.html)
        self.assertIn("if (!MODELS[selectedModel]) selectedModel = DEFAULT_MODEL;", self.html)
        self.assertIn("body: JSON.stringify({mode: 'chat', model: selectedModel, messages: chatHistory.slice(-12)})", self.html)

    def test_4o_era_knowledge_note(self):
        self.assertIn("4o 시절(2024년 중반)까지의 지식", self.html)

    def test_backend_endpoints_match_the_vercel_proxies(self):
        # The page talks only to its own origin now; the dead tunnel host is gone
        # (it answered 404, and every fallback to it wasted a request).
        self.assertIn("var API = {health: '/api/health', chat: '/api/chat'};", self.html)
        self.assertNotIn("instabox", self.html.lower())
        # 프록시는 환경변수만 보고 주소를 정한다 (소스에 박힌 호스트 없음).
        for path in ("api/health.js", "api/_lib/ai.js"):
            proxy = read(path)
            self.assertIn("AI_BACKEND_URL", proxy)
            self.assertNotIn("instabox", proxy.lower())
        self.assertIn("process.env[name]", read("api/_lib/http.js"))

    def test_no_hardcoded_client_key(self):
        self.assertNotIn("var KEY =", self.html)
        self.assertNotIn("X-Neo-Key", self.html)
        self.assertNotIn("neo-key", read("api/chat.js"))

    def test_client_timeout_fits_the_proxy_budget(self):
        self.assertIn("var TIMEOUT_MS = 55000;", self.html)
        self.assertIn("export const config = { maxDuration: 60 };", read("api/chat.js"))

    def test_ime_enter_is_not_submitted(self):
        self.assertIn("if (e.key === 'Enter' || e.keyCode === 13) e.preventDefault();", self.html)

    def test_no_dead_gateway_fallback(self):
        # One request per send: no silent retry to a second hardcoded endpoint.
        self.assertNotIn("ENDPOINTS", self.html)
        self.assertEqual(self.html.count("r.status === 502 || r.status === 504"), 0)


class RouteRedirectTests(unittest.TestCase):
    def test_vps_route_redirects_to_cloud(self):
        html = read("vps/index.html")
        self.assertIn("../cloud/", html)
        self.assertIn('http-equiv="refresh"', html)

    def test_game_short_route_is_rewritten(self):
        config = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
        rewrites = {item["source"]: item["destination"] for item in config["rewrites"]}
        self.assertEqual(rewrites["/game"], "/bean-jail/index.html")
        self.assertFalse((DOCS / "game" / "index.html").exists(),
                         "a real /game page would shadow the rewrite")

    def test_vercel_configs_match(self):
        root = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
        docs = json.loads((DOCS / "vercel.json").read_text(encoding="utf-8"))
        self.assertEqual(root, docs)
        rewrites = {item["source"]: item["destination"] for item in root["rewrites"]}
        self.assertEqual(rewrites["/cloud"], "/cloud/index.html")
        self.assertEqual(rewrites["/editor"], "/editor/index.html")
        self.assertEqual(rewrites["/game"], "/bean-jail/index.html")
        self.assertEqual(rewrites["/ai"], "/ai/index.html")
        redirects = {item["source"]: item["destination"] for item in root["redirects"]}
        self.assertEqual(redirects["/vps"], "/cloud")
        self.assertEqual(redirects["/vps/(.*)"], "/cloud")
        self.assertNotIn("/vps/aws.html", redirects)


class BeanJailV11Tests(unittest.TestCase):
    def setUp(self):
        self.html = read("bean-jail/index.html")

    def test_v11_badge_and_changelog(self):
        self.assertIn("v1.1 양양이 에디션", self.html)
        self.assertIn("v1.1 양양이 에디션 변경점", self.html)

    def test_new_events(self):
        self.assertIn("ai_tip:{title:", self.html)
        self.assertIn("black_market:{title:", self.html)
        self.assertIn("숨겨진 폰", self.html)
        self.assertIn("특가 매점", self.html)

    def test_hidden_hacker_ending(self):
        self.assertIn("천재 해커 조기 출소", self.html)
        self.assertIn("hackerEligible", self.html)
        self.assertIn("state.flags.aiTip", self.html)

    def test_web_audio_sounds(self):
        self.assertIn("AudioContext", self.html)
        self.assertIn("createOscillator", self.html)
        self.assertIn("Sound.coin", self.html)
        self.assertIn("Sound.alert", self.html)
        self.assertIn("soundToggle", self.html)

    def test_double_tap_and_event_guards(self):
        self.assertIn("inputLockedUntil", self.html)
        self.assertIn("lockInput(", self.html)
        self.assertIn("eventReadyAt", self.html)
        self.assertIn("modal-open", self.html)
        # purchases are refused while an event modal is open
        self.assertIn("state.pendingEvent)return;", self.html)

    def test_single_inline_script(self):
        scripts = [s for s in inline_scripts(self.html) if not is_vercel_analytics_bootstrap(s)]
        self.assertEqual(len(scripts), 1)


class JavaScriptSyntaxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.node = node_binary()

    def check(self, relative):
        if not self.node:
            self.skipTest("node is not installed")
        html = read(relative)
        for index, script in enumerate(inline_scripts(html)):
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".js", delete=False) as handle:
                handle.write(script)
                path = handle.name
            try:
                result = subprocess.run([self.node, "--check", path], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, "%s script %d: %s" % (relative, index, result.stderr))
            finally:
                os.unlink(path)

    def test_portal_script(self):
        self.check("index.html")

    def test_cloud_script(self):
        self.check("cloud/index.html")

    def test_editor_script(self):
        self.check("editor/index.html")

    def test_game_script(self):
        self.check("bean-jail/index.html")

    def test_ai_script(self):
        self.check("ai/index.html")

    def test_ask_script(self):
        self.check("ask/index.html")


if __name__ == "__main__":
    unittest.main()

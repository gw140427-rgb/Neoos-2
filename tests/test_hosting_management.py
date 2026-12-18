"""Hosting-management checks: /cloud 종료 안내, /admin 호스팅 패널·연결 진단, 게이트웨이 extend/cleanup.

The hosting surface is the only thing these tests care about:
  * /cloud: 2026-12-15 NeoVPS 종료 뒤 옛 콘솔 UI 대신 종료 안내 정적 페이지다(백엔드·게이트웨이는 보관).
  * /admin: 기본은 404, 관리자로 확인된 세션에만 호스팅/연결 진단이 보인다.
  * 게이트웨이: extend/cleanup 중계와 로그인·정지 계정 검사를 유지한다.
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"


def read(relative):
    return (DOCS / relative).read_text(encoding="utf-8")


def inline_scripts(html):
    pattern = re.compile(r"<script(?P<attrs>[^>]*)>(?P<body>.*?)</script>", re.S)
    return [m.group("body") for m in pattern.finditer(html) if "src=" not in m.group("attrs")]


def remote_script_sources(html):
    sources = []
    for match in re.finditer(r"<script(?P<attrs>[^>]*)>", html, re.S):
        src = re.search(r'src="(?P<src>[^"]*)"', match.group("attrs"))
        if src:
            sources.append(src.group("src"))
    return sources


def node_binary():
    for name in ("node", "nodejs"):
        found = shutil.which(name)
        if found:
            return found
    local = Path.home() / ".local" / "bin" / "node"
    if local.exists():
        return str(local)
    return None


class NeoVpsEndedPageTests(unittest.TestCase):
    """/cloud는 2026-12-15 NeoVPS 종료 뒤 옛 콘솔 UI 대신 종료 안내 정적 페이지다."""

    def setUp(self):
        self.html = read("cloud/index.html")

    def test_cloud_is_the_shutdown_notice(self):
        self.assertIn("<title>NeoVPS 서비스 종료 안내 · NeoOS</title>", self.html)
        self.assertIn("2026년 12월 15일부로 종료됐습니다", self.html)
        self.assertIn("더 이상 새 서버를 만들 수 없습니다", self.html)
        self.assertIn('<a class="home" href="/">홈으로 돌아가기</a>', self.html)

    def test_old_console_controls_are_gone(self):
        for gone in ("cleanupBtn", "extendInstance", "cleanupExpiredInstances", "MAX_INSTANCES",
                     "NEOOS_BACKEND_URL", "NEOOS_API_TOKEN", "sessionStorage.setItem(KEYS.admin",
                     "function unlockAdmin()", "<script"):
            self.assertNotIn(gone, self.html, gone)

    def test_vps_shows_the_same_notice_without_a_redirect(self):
        vps = read("vps/index.html")
        self.assertEqual(vps, self.html)
        self.assertNotIn('http-equiv="refresh"', vps)


class AdminHostingTests(unittest.TestCase):
    def setUp(self):
        self.html = read("admin/index.html")

    def test_default_view_is_a_plain_not_found_page(self):
        self.assertIn('id="notFound"', self.html)
        self.assertIn("페이지를 찾을 수 없어요", self.html)
        self.assertIn('<main id="adminMain" hidden>', self.html)
        # 기본 화면·제목에는 관리자라는 말이 드러나지 않는다.
        self.assertIn("<title>NeoOS</title>", self.html)
        head = self.html[: self.html.index('<body>')]
        self.assertNotIn("관리자", head)
        self.assertNotIn("운영자 전용", self.html.split('id="notFound"')[1].split("</section>")[0])

    def test_login_only_through_a_hidden_trigger(self):
        self.assertIn('id="unlockLogin" hidden', self.html)
        self.assertIn("(?:^|[?&])unlock=1(?:&|$)", self.html)
        self.assertIn("if (brandTaps >= 5)", self.html)
        # 로그인 안내 문구는 잠금 해제 뒤에만 보이는 영역 안에 있다.
        login_block = self.html.split('id="unlockLogin"')[1].split('id="adminMain"')[0]
        self.assertIn("data-neo-auth", login_block)

    def test_hosting_panel_needs_admin_and_uses_the_site_apis(self):
        self.assertIn("client.from('admins').select('user_id')", self.html)
        self.assertIn("if (!res || !res.data) { show(notFound); return; }", self.html)
        for element_id in ("hostRefresh", "hostCleanup", "hostHealth", "hostTable", "hostBody", "hostBadge"):
            self.assertIn('id="%s"' % element_id, self.html)
        self.assertIn("health: '/api/health'", self.html)
        self.assertIn("instances: '/api/instances'", self.html)
        self.assertIn("NeoAuth.getAccessToken()", self.html)
        self.assertIn("headers.Authorization = 'Bearer ' + token", self.html)
        self.assertIn("'/extend'", self.html)
        self.assertIn("'/cleanup'", self.html)

    def test_connection_diagnostics_are_admin_only(self):
        main_block = self.html.split('id="adminMain"')[1]
        self.assertIn("NEOOS_BACKEND_URL", main_block)
        self.assertIn("NEOOS_API_TOKEN", main_block)
        self.assertIn("docker run -d --name neoos-api", main_block)
        self.assertIn("백엔드 연결 진단", main_block)

    def test_backend_offline_is_explained(self):
        self.assertIn("backend_not_configured", self.html)
        self.assertIn("서버 주소가 아직 연결되지 않았어요", self.html)
        self.assertIn("result.status === 401", self.html)

    def test_reports_and_user_bans_are_preserved(self):
        for snippet in (
            "client.from('reports')",
            "client.from('profiles')",
            "function loadReports(",
            "function loadUsers(",
            "banned_forever: true",
            "data-report=",
            "data-ban=",
            "data-forever=",
            "data-unban=",
        ):
            self.assertIn(snippet, self.html)

    def test_protected_instances_are_not_actionable(self):
        self.assertIn("inst.protected ? ' disabled' : ''", self.html)
        self.assertIn("if (!i || i.protected) return false;", self.html)

    def test_only_first_party_scripts(self):
        allowed = {"/auth.js?v=20261213", "/_vercel/insights/script.js"}
        sources = remote_script_sources(self.html)
        self.assertEqual([s for s in sources if s not in allowed], [])


class GatewayTests(unittest.TestCase):
    def test_both_gateway_copies_forward_extend_and_cleanup(self):
        for relative in ("api/instances.js", "docs/api/instances.js"):
            source = (ROOT / relative).read_text(encoding="utf-8")
            self.assertIn("(start|stop|reboot|exec|extend)", source, relative)
            self.assertIn("/^\\/api\\/instances\\/cleanup$/", source, relative)
        self.assertEqual(
            (ROOT / "api/instances.js").read_text(encoding="utf-8"),
            (DOCS / "api/instances.js").read_text(encoding="utf-8"),
        )

    def test_session_is_verified_before_anything_else(self):
        source = (DOCS / "api/instances.js").read_text(encoding="utf-8")
        verify = source.index("const caller = await verifyCaller(req);")
        backend = source.index("const BACKEND_URL = (process.env.NEOOS_BACKEND_URL")
        self.assertLess(verify, backend)
        self.assertIn("ALLOWED_ORIGINS", source)
        self.assertNotIn("Access-Control-Allow-Origin', '*'", source)

    def test_banned_accounts_are_refused_by_the_api(self):
        source = (DOCS / "api/instances.js").read_text(encoding="utf-8")
        self.assertIn("async function callerBanned(", source)
        self.assertIn("error: 'account_banned'", source)
        self.assertIn("rest/v1/profiles", source)


class ClientLogicTests(unittest.TestCase):
    """Parse-check the /admin inline script with node."""

    def run_node(self, source):
        node = node_binary()
        if not node:
            self.skipTest("node is not installed")
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".js", delete=False) as handle:
            handle.write(source)
            path = handle.name
        try:
            result = subprocess.run([node, path], capture_output=True, text=True)
        finally:
            os.unlink(path)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_admin_inline_script_parses(self):
        node = node_binary()
        if not node:
            self.skipTest("node is not installed")
        for index, script in enumerate(inline_scripts(read("admin/index.html"))):
            if " ".join(script.split()).startswith("window.va = window.va || function"):
                continue
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".js", delete=False) as handle:
                handle.write(script)
                path = handle.name
            try:
                result = subprocess.run([node, "--check", path], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, "admin script %d: %s" % (index, result.stderr))
            finally:
                os.unlink(path)


if __name__ == "__main__":
    unittest.main()

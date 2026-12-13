"""Hosting-management checks: /cloud 만료 정리·연장·사양 선택, /admin 호스팅 패널·연결 진단, 게이트웨이 extend/cleanup.

The hosting surface is the only thing these tests care about:
  * /cloud: 사양 프리셋 선택, 만료 정리, TTL 연장, 쉬운 말투, 운영자용 정보 비노출.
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


class CloudHostingTests(unittest.TestCase):
    def setUp(self):
        self.html = read("cloud/index.html")

    def test_bulk_cleanup_and_extend_are_wired(self):
        self.assertIn('id="cleanupBtn"', self.html)
        self.assertIn("$('cleanupBtn').addEventListener('click',cleanupExpiredInstances);", self.html)
        self.assertIn("async function cleanupExpiredInstances(){", self.html)
        self.assertIn("async function extendInstance(inst){", self.html)
        self.assertIn("addBtn('⏱️ 30분 연장','',function(){extendInstance(inst);},!locked&&deadline>0", self.html)

    def test_extend_and_cleanup_use_the_real_endpoints(self):
        self.assertIn("'/api/instances/'+encodeURIComponent(inst.id)+'/extend'", self.html)
        self.assertIn("body:JSON.stringify({ttl_seconds:1800})", self.html)
        self.assertIn("'/api/instances/cleanup'", self.html)
        # 연습 모드에서는 즉시 반영한다(가짜 성공이 아니라 로컬 상태 변경).
        self.assertIn("if(!apiMode()){", self.html)
        self.assertIn("inst.expires_at=Math.floor((base+1800000)/1000);", self.html)
        # 연장을 지원하지 않는 서버는 안내만 하고 성공한 척하지 않는다.
        self.assertIn("result.status===404||result.status===405||result.status===501", self.html)
        self.assertIn("시간 연장을 지원하지 않아요", self.html)

    def test_spec_presets_are_selectable_and_sent(self):
        for plan in ("podroid-guest", "starter", "standard"):
            self.assertIn('data-type="%s"' % plan, self.html)
        self.assertIn("1 vCPU · 1GB", self.html)
        self.assertIn("2 vCPU · 2GB", self.html)
        self.assertIn('id="server-disk"', self.html)
        for size in ("8", "16", "32", "64"):
            self.assertIn('<option value="%s"' % size, self.html)
        self.assertIn("instance_type:selectedType", self.html)
        self.assertIn("volume_gb:parseInt(disk,10)||8", self.html)
        # 서버가 상한으로 조정하면 사용자에게 그대로 알려 준다.
        self.assertIn("result.data.clamped", self.html)

    def test_local_engine_reflects_the_chosen_spec(self):
        for snippet in ("const plan=PLANS[payload.instance_type]", "spec:cpu+' vCPU · '",
                        "storage:disk+'GB 저장공간'", "const NODE_MAX={cpu:2,memMb:2048}"):
            self.assertIn(snippet, self.html)

    def test_expiry_helpers_and_guards(self):
        for helper in ("function formatStamp(", "function expiryDeadline(", "function ttlLeft(", "function isExpired("):
            self.assertIn(helper, self.html)
        block = re.search(r"function isExpired\(inst\)\{.*?\n\}", self.html, re.S).group(0)
        self.assertIn("inst.protected", block)
        self.assertIn("이 서버는 시간을 연장할 수 없어요", self.html)

    def test_cleanup_is_confirmed_and_reloads_state(self):
        block = re.search(r"async function cleanupExpiredInstances\(\)\{.*?\n\}", self.html, re.S).group(0)
        self.assertIn("window.confirm(", block)
        self.assertIn("sendAction(inst,'delete',{method:'DELETE'})", block)
        self.assertIn("syncInstances(true)", block)

    def test_hosting_info_shows_expiry_and_creation(self):
        self.assertIn("chips.push(['만든 때',formatStamp(new Date(inst.created_at).getTime())])", self.html)
        self.assertIn("card.className='instance'+(isExpired(inst)?' expired':'')", self.html)
        self.assertIn("'⏱️ 정리될 시간이 지났어요 · '", self.html)
        self.assertIn("badge.className='badge-protected'", self.html)

    def test_ordinary_users_see_no_operator_surface(self):
        # 화면에 그려지는 마크업(스크립트 제외)에는 운영자용 안내가 없다.
        visible = re.sub(r"<script(?P<attrs>[^>]*)>.*?</script>", "", self.html, flags=re.S)
        visible = re.sub(r"<!--.*?-->", "", visible, flags=re.S)
        for leak in ("로고 5회", "관리자", "운영자", "/admin", "NEOOS_BACKEND_URL", "NEOOS_API_TOKEN", "엔드포인트", "컨트롤 플레인"):
            self.assertNotIn(leak, visible, leak)
        # 숨겨진 설정은 dev 모드에서만 display 된다.
        self.assertIn('id="advancedBox" style="display:none', self.html)
        self.assertIn("if(adv)adv.style.display=adminUnlocked?'block':'none';", self.html)

    def test_custom_endpoint_is_scheme_checked(self):
        self.assertIn("function safeEndpoint(raw){", self.html)
        self.assertIn("if(url.protocol==='https:')return url.origin;", self.html)
        self.assertIn("if(url.protocol==='http:'&&isLocal)return url.origin;", self.html)
        self.assertIn("sessionStorage.setItem(KEYS.token", self.html)
        self.assertNotIn("localStorage.setItem(KEYS.token", self.html)

    def test_connection_test_button_exists_for_the_operator_panel(self):
        self.assertIn('id="testEndpoint"', self.html)
        self.assertIn("async function testEndpoint(){", self.html)
        self.assertIn("endpointLine('✅ '", self.html)

    def test_errors_are_explained_in_plain_korean(self):
        self.assertIn("function describeError(result){", self.html)
        for phrase in ("로그인이 풀렸어요", "무료 서버를 모두 쓰고 있어요", "지울 수 없는 서버예요"):
            self.assertIn(phrase, self.html)

    def test_buttons_guard_against_double_taps(self):
        self.assertIn("if(b.disabled)return;\n        b.disabled=true;", self.html)
        self.assertIn("if(document.body.contains(b))b.disabled=false;", self.html)

    def test_existing_controls_are_untouched(self):
        for snippet in (
            "async function rebootInstance(",
            "async function stopInstance(",
            "async function startInstance(",
            "async function terminateInstance(",
            "function openWebTerminal(inst)",
            "function unlockAdmin()",
            "logoTaps>=5",
        ):
            self.assertIn(snippet, self.html)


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
    """Run the console's pure expiry helpers straight out of the page."""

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

    def test_expiry_helpers(self):
        html = read("cloud/index.html")
        start = html.index("function formatStamp(")
        end = html.index("function copyText(")
        helpers = html[start:end]
        self.assertIn("function isExpired(", helpers)
        script = helpers + """
function assert(ok, msg) { if (!ok) { throw new Error(msg); } }
const nowSec = Math.floor(Date.now() / 1000);
assert(formatStamp(0) === '—', 'zero stamp');
assert(formatStamp('nope') === '—', 'garbage stamp');
const fixed = 1780000000;
assert(formatStamp(fixed) === formatStamp(fixed * 1000), 'seconds vs ms');
assert(/^\\d{1,2}\\/\\d{2} \\d{2}:\\d{2}$/.test(formatStamp(fixed)), 'stamp shape');
assert(expiryDeadline({ expires_at: fixed }) === fixed * 1000, 'deadline seconds');
assert(expiryDeadline({}) === 0, 'deadline missing');
const left = ttlLeft({ expires_at: nowSec + 600 });
assert(left >= 590 && left <= 605, 'ttl left ' + left);
assert(ttlLeft({}) === null, 'ttl missing');
assert(isExpired({ expires_at: nowSec - 5 }) === true, 'expired true');
assert(isExpired({ expires_at: nowSec + 60 }) === false, 'expired false');
assert(isExpired({ expires_at: nowSec - 5, protected: true }) === false, 'protected never expired');
"""
        self.run_node(script)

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

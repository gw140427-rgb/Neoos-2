"""Regression checks for the restored, always-working NeoOS site."""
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


def inline_scripts(html):
    pattern = re.compile(r"<script(?P<attrs>[^>]*)>(?P<body>.*?)</script>", re.S)
    return [m.group("body") for m in pattern.finditer(html) if "src=" not in m.group("attrs")]


class NoMaintenanceLockTests(unittest.TestCase):
    def test_no_page_can_be_blocked_by_a_local_maintenance_flag(self):
        for page in ("index.html", "cloud/index.html", "editor/index.html", "bean-jail/index.html"):
            html = read(page)
            self.assertNotIn("neoos_cloud_service", html, page)
            self.assertNotIn("서버 운영이 일시 종료되었습니다", html, page)
            self.assertNotIn("portalMaintenanceOverlay", html, page)
            self.assertNotIn("maintenanceOverlay", html, page)

    def test_cloud_console_has_no_fake_read_only_gate(self):
        html = read("cloud/index.html")
        self.assertNotIn("CONTROL_ACTIONS_ENABLED", html)
        self.assertNotIn("보안 점검 중 · 배포 일시 중지", html)
        self.assertNotIn("제어 기능은 임시 비활성화", html)
        self.assertIn("const MAX_INSTANCES=8;", html)
        self.assertIn("btn.disabled=full;", html)
        self.assertIn("$('server-name').disabled=false;", html)


class WorkingCloudEngineTests(unittest.TestCase):
    def setUp(self):
        self.html = read("cloud/index.html")

    def test_every_instance_action_is_enabled(self):
        # 버튼 이름은 쉽게 바뀌었지만, 여섯 동작은 그대로 항상 눌릴 수 있어야 한다.
        for snippet in (
            "addBtn('💻 터미널 열기','',function(){openWebTerminal(inst);},runable",
            "addBtn('🔑 접속 정보','ghost',function(){openTerminal(inst);},!locked",
            "addBtn('⏱️ 30분 연장','',function(){extendInstance(inst);},!locked&&deadline>0",
            "addBtn('🔄 다시 시작','',function(){rebootInstance(inst);},!locked",
            "addBtn('▶️ 켜기','',function(){startInstance(inst);},!locked",
            "addBtn('⏹️ 끄기','',function(){stopInstance(inst,false);},!locked",
            "addBtn('🗑️ 삭제','danger',function(){terminateInstance(inst);},!locked",
        ):
            self.assertIn(snippet, self.html)

    def test_actions_do_not_require_a_fake_password_gate(self):
        for action in ("rebootInstance", "stopInstance", "startInstance", "terminateInstance", "openWebTerminal"):
            block = re.search(r"function %s\(.*?\n\}" % action, self.html, re.S)
            self.assertIsNotNone(block, action)
            self.assertNotIn("requireAdmin(", block.group(0), action)

    def test_local_engine_implements_real_state_transitions(self):
        for snippet in (
            "async function apiFetch(path,options)",
            "function backendAvailable(result)",
            "function newLocalInstance(payload)",
            "function localStateChange(inst,action)",
            "async function sendAction(inst,action,extra)",
            "function localShell(cmd,inst)",
            "saveInstances(instances)",
            "window.addEventListener('storage'",
        ):
            self.assertIn(snippet, self.html)

    def test_local_terminal_has_a_useful_command_set(self):
        for command in ("help", "whoami", "uname", "ls", "cat", "echo", "df", "free", "ask"):
            self.assertIn("head==='%s'" % command, self.html)

    def test_token_is_never_sent_to_a_foreign_endpoint(self):
        # 저장한 서버 토큰은 설정한 서버(또는 같은 출처)로만 간다.
        self.assertIn("if(token)result.Authorization='Bearer '+token;", self.html)
        # Supabase 로그인 토큰(JWT)은 커스텀 서버로 절대 나가지 않는다.
        self.assertIn("if(!endpointBase()&&window.NeoAuth&&NeoAuth.getAccessToken)", self.html)
        # 커스텀 주소는 https(또는 로컬 테스트용 localhost http)만 허용한다.
        self.assertIn("function safeEndpoint(raw){", self.html)
        self.assertIn("if(url.protocol==='https:')return url.origin;", self.html)
        self.assertIn("if(url.protocol==='http:'&&isLocal)return url.origin;", self.html)
        # 세션 토큰은 기본 게이트웨이(동일 출처)에만 붙는다.
        self.assertIn("if(!endpointBase()&&window.NeoAuth&&NeoAuth.getAccessToken)", self.html)
        # 접속 토큰은 localStorage가 아니라 sessionStorage에만 둔다.
        self.assertIn("sessionStorage.setItem(KEYS.token", self.html)
        self.assertNotIn("localStorage.setItem(KEYS.token", self.html)

    def test_stats_are_not_hardcoded_fake_numbers(self):
        self.assertNotIn("$119.03", self.html)
        self.assertIn('id="credits-value"', self.html)


class GatewayHardeningTests(unittest.TestCase):
    def test_gateway_handles_cors_options_validation_and_content_type(self):
        for path in ("api/instances.js", "docs/api/instances.js"):
            source = (ROOT / path).read_text(encoding="utf-8")
            self.assertIn("function cors(res)", source, path)
            self.assertIn("function validCreateBody(text)", source, path)
            self.assertIn("if (method === 'OPTIONS')", source, path)
            self.assertIn("unsupported_media_type", source, path)
            self.assertNotIn("headers['Content-Type'] = (req.headers", source, path)

    def test_root_and_deployed_gateway_match(self):
        self.assertEqual(
            (ROOT / "api/instances.js").read_text(encoding="utf-8"),
            (DOCS / "api/instances.js").read_text(encoding="utf-8"),
        )


class PodroidOnlyTests(unittest.TestCase):
    def test_no_aws_backend_docs_or_tests_remain(self):
        for relative in (
            'aws_vps_server.py',
            'tests/test_aws_vps_server.py',
            'tests/test_aws_vps_guardrails.py',
            'docs/vps/AWS.md',
            'docs/vps/aws-ec2.md',
            'docs/vps/aws.html',
        ):
            self.assertFalse((ROOT / relative).exists(), relative)

    def test_no_aws_terms_in_source_or_ui(self):
        banned = ('AWS', 'EC2', 'boto3', 'gp3', 't3.micro', 'ap-southeast-2', 'IAM role')
        for relative in ('README.md', 'requirements.txt', 'docs/cloud/index.html', 'docs/index.html',
                         'api/instances.js', 'docs/api/instances.js', 'neoos_store.py'):
            source = (ROOT / relative).read_text(encoding='utf-8')
            for term in banned:
                self.assertNotIn(term, source, '%s contains %s' % (relative, term))

    def test_podroid_is_the_declared_backend(self):
        cloud = read('cloud/index.html')
        # 기본 사양 프리셋은 여전히 podroid 백엔드의 무료 슬롯이고,
        # 노드 이름은 운영자 화면(/admin)에만 나온다.
        self.assertIn('podroid-guest', cloud)
        self.assertIn('value="podroid"', cloud)
        self.assertNotIn('Podroid 노드', cloud)
        self.assertIn('NEOOS_BACKEND_URL', read('admin/index.html'))
        podroid = (ROOT / 'podroid_vps_server.py').read_text(encoding='utf-8')
        self.assertIn('Podroid', podroid)
        self.assertIn('MAX_CONTAINERS', podroid)
        self.assertFalse((DOCS / 'api' / 'instances' / '[...path].js').exists())

    def test_no_self_rewriting_api_route(self):
        for relative in ('vercel.json', 'docs/vercel.json'):
            config = json.loads((ROOT / relative).read_text(encoding='utf-8'))
            for rewrite in config['rewrites']:
                self.assertNotEqual(rewrite['source'], rewrite['destination'])


class NodeStatusUiTests(unittest.TestCase):
    """8대 상한과 노드 상태 표시가 실제 서버 응답을 쓰는지 검사한다."""

    def setUp(self):
        self.cloud = read("cloud/index.html")
        self.home = read("index.html")

    def test_limit_is_eight_everywhere(self):
        self.assertIn("const MAX_INSTANCES=8;", self.cloud)
        self.assertIn("무료로 8대까지", self.cloud)
        self.assertIn("최대 8대", self.home)
        self.assertIn("512MB RAM · up to 8", self.home)
        self.assertIn(
            'MAX_CONTAINERS", "8"',
            (ROOT / "podroid_vps_server.py").read_text(encoding="utf-8"),
        )
        self.assertIn(
            "MAX_CONTAINERS:-8",
            (ROOT / "docker-compose.yml").read_text(encoding="utf-8"),
        )

    def test_node_card_renders_from_api_response(self):
        self.assertIn('id="nodeCard"', self.cloud)
        self.assertIn('id="node-list"', self.cloud)
        self.assertIn("nodeState.status='online'", self.cloud)
        self.assertIn("result.data.node", self.cloud)
        self.assertIn("result.data.capacity.used", self.cloud)
        # 응답을 못 받았을 때도 상태가 정확해야 한다(가짜 '온라인' 금지).
        self.assertIn("nodeState.status='offline'", self.cloud)
        self.assertIn("nodeState.status='unset'", self.cloud)
        self.assertIn("nodeState.status='login'", self.cloud)

    def test_home_cloud_card_shows_node_state(self):
        self.assertIn('id="nodeLine"', self.home)
        self.assertIn('t.id === "phone"', self.home)


class ScriptSyntaxTests(unittest.TestCase):
    def setUp(self):
        self.node = shutil.which("node") or shutil.which("nodejs")

    def test_inline_scripts_parse(self):
        if not self.node:
            self.skipTest("node is not installed")
        for page in ("index.html", "cloud/index.html", "editor/index.html", "bean-jail/index.html"):
            for index, script in enumerate(inline_scripts(read(page))):
                with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".js", delete=False) as handle:
                    handle.write(script)
                    path = handle.name
                try:
                    result = subprocess.run([self.node, "--check", path], capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, "%s script %d: %s" % (page, index, result.stderr))
                finally:
                    os.unlink(path)


if __name__ == "__main__":
    unittest.main()

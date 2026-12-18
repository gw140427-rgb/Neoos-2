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

    def test_cloud_page_is_the_shutdown_notice_not_a_gated_console(self):
        # 2026-12-15 NeoVPS 종료: /cloud는 옛 콘솔 대신 스크립트 없는 종료 안내 페이지다.
        html = read("cloud/index.html")
        self.assertNotIn("CONTROL_ACTIONS_ENABLED", html)
        self.assertNotIn("보안 점검 중 · 배포 일시 중지", html)
        self.assertNotIn("제어 기능은 임시 비활성화", html)
        self.assertIn("NeoVPS 서비스가<br>종료됐습니다", html)
        self.assertIn("2026년 12월 15일부로 종료됐습니다", html)
        self.assertNotIn("<script", html)


class NeoVpsShutdownSiteTests(unittest.TestCase):
    def test_cloud_and_vps_are_the_shutdown_notice(self):
        for page in ("cloud/index.html", "vps/index.html"):
            html = read(page)
            self.assertIn("NeoVPS 서비스가<br>종료됐습니다", html, page)
            self.assertIn("2026년 12월 15일부로", html, page)
            self.assertNotIn("<script", html, page)
            self.assertNotIn("/api/instances", html, page)

    def test_landing_page_no_longer_advertises_the_cloud_console(self):
        html = read("index.html")
        self.assertNotIn('href="/cloud"', html)
        self.assertNotIn("NeoOS Cloud", html)
        for working in ("NeoEmu", "NeoVM", "ask-cli"):
            self.assertIn(working, html)

    def test_shutdown_record_keeps_the_backend_code_and_restore_steps(self):
        record = (ROOT / "archive" / "neovps" / "README.md").read_text(encoding="utf-8")
        self.assertIn("2026-12-15", record)
        self.assertIn("docs/cloud/index.html", record)
        for kept in ("podroid_vps_server.py", "lxc_backend.py"):
            self.assertTrue((ROOT / kept).exists(), kept)
            self.assertIn(kept, record)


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
        # /cloud 콘솔 UI는 2026-12-15 NeoVPS 종료로 종료 안내가 됐지만,
        # 백엔드 코드와 운영자 화면(/admin)의 연결 진단은 그대로 보관한다.
        admin = read('admin/index.html')
        self.assertIn('NEOOS_BACKEND_URL', admin)
        self.assertIn('NEOOS_API_TOKEN', admin)
        podroid = (ROOT / 'podroid_vps_server.py').read_text(encoding='utf-8')
        self.assertIn('Podroid', podroid)
        self.assertIn('MAX_CONTAINERS', podroid)
        self.assertFalse((DOCS / 'api' / 'instances' / '[...path].js').exists())
        # 종료 안내 첫 화면에는 운영자용 백엔드 이름이 나오지 않는다.
        self.assertNotIn('Podroid', read('cloud/index.html'))

    def test_no_self_rewriting_api_route(self):
        for relative in ('vercel.json', 'docs/vercel.json'):
            config = json.loads((ROOT / relative).read_text(encoding='utf-8'))
            for rewrite in config['rewrites']:
                self.assertNotEqual(rewrite['source'], rewrite['destination'])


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

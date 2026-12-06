"""게이트웨이 하위 경로 라우팅 검사: /api/instances/cleanup·{id}/{action} 404 회귀 방지.

Vercel 의 서버리스 함수는 자기 경로 하나만 소유하므로, 하위 경로는 vercel.json 의
rewrite 로 /api/instances 에 __path 힌트를 달아 넘긴다. 이 파일은 그 두 가지를 함께 본다.

  * vercel.json · docs/vercel.json 에 rewrite 가 있고 소스와 목적지가 같지 않은지
  * api/instances.js 가 (1) 원래 경로가 남은 req.url 과 (2) rewrite 가 붙인
    ?__path=... 두 모양 모두에서 올바른 백엔드 경로로 넘기는지
  * 알 수 없는 힌트가 백엔드로 새어 나가지 않는지(404), 토큰 거부·용량 초과 같은
    백엔드 오류가 '연결 안 됨'으로 둔갑하지 않는지
"""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API = ROOT / "api"
DOCS = ROOT / "docs"
HARNESS = ROOT / "tests" / "js" / "api_harness.mjs"
BACKEND = "backend.example.com"
BACKEND_ROOT = "https://backend.example.com"


def node_binary():
    for name in ("node", "nodejs"):
        found = shutil.which(name)
        if found:
            return found
    local = Path.home() / ".local" / "bin" / "node"
    return str(local) if local.exists() else None


class RewriteConfigTests(unittest.TestCase):
    def test_both_vercel_roots_rewrite_instance_subpaths(self):
        for relative in ("vercel.json", "docs/vercel.json"):
            config = json.loads((ROOT / relative).read_text(encoding="utf-8"))
            rewrites = config["rewrites"]
            rule = next((r for r in rewrites if r["source"] == "/api/instances/(.*)"), None)
            self.assertIsNotNone(rule, relative)
            self.assertEqual(rule["destination"], "/api/instances?__path=$1", relative)
            # 함수 파일(/api/instances)을 가리는 정확 일치 rewrite 가 앞에 있으면 안 된다.
            self.assertIs(rewrites[0], rule, relative)
            for entry in rewrites:
                self.assertNotEqual(entry["source"], entry["destination"], relative)

    def test_root_and_docs_rewrite_configs_match(self):
        self.assertEqual(
            (ROOT / "vercel.json").read_text(encoding="utf-8"),
            (DOCS / "vercel.json").read_text(encoding="utf-8"),
        )


class GatewayRoutingTests(unittest.TestCase):
    """api/instances.js 를 node 로 실행하고, 나가는 백엔드 요청을 들여다본다."""

    @classmethod
    def setUpClass(cls):
        cls.node = node_binary()
        if not cls.node:
            raise unittest.SkipTest("node is not installed")
        cls.tmp = Path(tempfile.mkdtemp(prefix="neoos-gateway-"))
        shutil.copy(API / "instances.js", cls.tmp / "instances.js")
        shutil.copy(HARNESS, cls.tmp / "api_harness.mjs")
        (cls.tmp / "package.json").write_text('{"type":"module"}', encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def call(self, url, method="POST", body=None, backend=None, auth_status=None):
        responses = [
            {"match": "auth/v1/user", "status": 200, "json": {"id": "user-1"}},
            {"match": "rest/v1/profiles", "status": 200, "json": []},
            backend or {"match": BACKEND, "status": 200, "json": {"instances": []}}
        ]
        if auth_status is not None:
            responses[0]["status"] = auth_status
            responses[0]["json"] = {"error": "bad"}
        scenario = {
            "fn": "instances",
            "method": method,
            "url": url,
            "headers": {
                "authorization": "Bearer site-session-jwt",
                "content-type": "application/json",
                "origin": "https://neoos-2.vercel.app"
            },
            "body": {} if body is None else body,
            "env": {
                "NEOOS_BACKEND_URL": BACKEND_ROOT + "/",
                "NEOOS_API_TOKEN": "backend-token"
            },
            "responses": responses
        }
        result = subprocess.run(
            [self.node, str(self.tmp / "api_harness.mjs"), json.dumps(scenario)],
            capture_output=True, text=True, cwd=str(self.tmp), timeout=60
        )
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        out = json.loads(result.stdout)
        # 성공·백엔드 오류 응답은 본문을 문자열 그대로 넘긴다(콘솔이 response.json() 으로 읽는다).
        if isinstance(out.get("body"), str) and out["body"].strip().startswith("{"):
            out["body"] = json.loads(out["body"])
        out["backend_calls"] = [c for c in out.get("calls", []) if BACKEND in c["url"]]
        return out

    def only_backend_call(self, out):
        self.assertEqual(len(out["backend_calls"]), 1, out)
        return out["backend_calls"][0]

    # -- 하위 경로 ---------------------------------------------------------
    def test_collection_list_and_create_stay_on_the_collection(self):
        listed = self.call("/api/instances", method="GET")
        self.assertEqual(listed["status"], 200)
        self.assertEqual(self.only_backend_call(listed)["url"], BACKEND_ROOT + "/api/instances")

        created = self.call("/api/instances", body={"name": "guest-one", "os": "ubuntu"})
        self.assertEqual(created["status"], 200)
        call = self.only_backend_call(created)
        self.assertEqual(call["url"], BACKEND_ROOT + "/api/instances")
        self.assertEqual(call["method"], "POST")

    def test_cleanup_reaches_the_backend_by_its_real_path(self):
        out = self.call("/api/instances/cleanup")
        self.assertEqual(out["status"], 200)
        call = self.only_backend_call(out)
        self.assertEqual(call["url"], BACKEND_ROOT + "/api/instances/cleanup")
        self.assertEqual(call["method"], "POST")

    def test_cleanup_reaches_the_backend_through_the_rewrite_hint(self):
        # Vercel 이 req.url 을 목적지로 바꾼 경우: /api/instances?__path=cleanup
        out = self.call("/api/instances?__path=cleanup")
        self.assertEqual(out["status"], 200)
        self.assertEqual(self.only_backend_call(out)["url"], BACKEND_ROOT + "/api/instances/cleanup")

    def test_actions_and_delete_reach_the_backend_through_the_hint(self):
        for path, method, expected in (
            ("guest-one/start", "POST", "/api/instances/guest-one/start"),
            ("guest-one/stop", "POST", "/api/instances/guest-one/stop"),
            ("guest-one/reboot", "POST", "/api/instances/guest-one/reboot"),
            ("guest-one/exec", "POST", "/api/instances/guest-one/exec"),
            ("guest-one/extend", "POST", "/api/instances/guest-one/extend"),
            ("guest-one", "DELETE", "/api/instances/guest-one"),
        ):
            out = self.call("/api/instances?__path=" + path.replace("/", "%2F"), method=method)
            self.assertEqual(out["status"], 200, (path, out))
            call = self.only_backend_call(out)
            self.assertEqual(call["url"], BACKEND_ROOT + expected, path)
            self.assertEqual(call["method"], method, path)

    def test_trailing_slash_is_ignored(self):
        for url in ("/api/instances/cleanup/", "/api/instances?__path=cleanup%2F"):
            out = self.call(url)
            self.assertEqual(out["status"], 200, url)
            self.assertEqual(self.only_backend_call(out)["url"], BACKEND_ROOT + "/api/instances/cleanup", url)

    def test_url_path_wins_over_a_conflicting_hint(self):
        # 원래 경로가 남아 있으면 그 경로가 진실이다(힌트로 cleanup→start 로 바꿀 수 없다).
        out = self.call("/api/instances/cleanup?__path=guest-one%2Fstart")
        self.assertEqual(out["status"], 200)
        self.assertEqual(self.only_backend_call(out)["url"], BACKEND_ROOT + "/api/instances/cleanup")

    def test_unknown_or_traversal_hints_never_reach_the_backend(self):
        for url in (
            "/api/instances?__path=../../health",
            "/api/instances?__path=..%2F..%2Fhealth",
            "/api/instances?__path=guest-one%2Fdelete",
            "/api/instances?__path=%2E%2E%2Fcleanup",
            "/api/instances/what/ever/here",
        ):
            out = self.call(url)
            self.assertEqual(out["status"], 404, (url, out))
            self.assertEqual(out["body"].get("error"), "not_found", url)
            self.assertEqual(out["backend_calls"], [], url)

    def test_backend_receives_the_backend_token_not_the_site_session(self):
        out = self.call("/api/instances?__path=cleanup")
        call = self.only_backend_call(out)
        self.assertEqual(call["headers"].get("Authorization"), "Bearer backend-token")

    # -- 오류 전달 ---------------------------------------------------------
    def test_capacity_full_is_forwarded_instead_of_faking_a_local_engine(self):
        out = self.call(
            "/api/instances",
            body={"name": "guest-one", "os": "ubuntu"},
            backend={"match": BACKEND, "status": 429, "json": {"error": "capacity_full", "message": "full"}}
        )
        self.assertEqual(out["status"], 429)
        self.assertEqual(out["body"]["error"], "capacity_full")

    def test_backend_token_rejection_is_reported_and_is_not_a_site_401(self):
        out = self.call(
            "/api/instances?__path=cleanup",
            backend={"match": BACKEND, "status": 401, "json": {"error": "unauthorized"}}
        )
        self.assertEqual(out["status"], 502)
        self.assertEqual(out["body"]["error"], "backend_auth_failed")

    def test_backend_answers_that_are_not_json_fall_back_to_the_local_engine(self):
        out = self.call(
            "/api/instances",
            method="GET",
            backend={"match": BACKEND, "status": 200, "text": "<html>proxy error</html>"}
        )
        self.assertEqual(out["status"], 200)
        self.assertEqual(out["body"]["error"], "backend_not_configured")

    def test_anonymous_callers_are_refused_before_the_backend(self):
        out = self.call("/api/instances?__path=cleanup", auth_status=401)
        self.assertEqual(out["status"], 401)
        self.assertEqual(out["backend_calls"], [])


if __name__ == "__main__":
    unittest.main()

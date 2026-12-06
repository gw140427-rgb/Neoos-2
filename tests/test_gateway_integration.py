"""게이트웨이 ↔ 백엔드 실물 통합 검사.

리라이트가 만든 주소 모양(/api/instances?__path=...)으로 실제 Vercel 게이트웨이
(api/instances.js)를 node 로 돌리고, 그 요청을 임시 포트에 띄운 진짜
podroid_vps_server.py 가 받아서 처리하는지 처음부터 끝까지 확인한다.

Supabase 로그인 확인만 로컬 스텁 서버로 대신한다(네트워크·계정 불필요).
node 가 없으면 건너뛴다.
"""
import http.client
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import podroid_vps_server

ROOT = Path(__file__).resolve().parents[1]
GATEWAY = ROOT / "api" / "instances.js"


def node_binary():
    return shutil.which("node") or shutil.which("nodejs")


class SupabaseStub(BaseHTTPRequestHandler):
    """auth/v1/user 는 로그인된 사용자, rest/v1/profiles 는 빈 목록으로 답한다."""

    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        if self.path.startswith("/auth/v1/user"):
            body = {"id": "user-1", "email": "user@example.com"}
        elif self.path.startswith("/rest/v1/profiles"):
            body = []
        else:
            self.send_response(404)
            self.end_headers()
            return
        raw = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class FakeDocker:
    def __init__(self):
        self.rows = []
        self.calls = []

    def __call__(self, cmd, **kwargs):
        self.calls.append(list(cmd))
        verb = cmd[1]
        done = lambda out="": subprocess.CompletedProcess(cmd, 0, out, "")
        if verb == "ps":
            return done("\n".join("|".join(row) for row in self.rows))
        if verb == "stats":
            return done("")
        if verb == "run":
            name = cmd[cmd.index("--name") + 1]
            mapping = cmd[cmd.index("-p") + 1]
            labels = ",".join(cmd[i + 1] for i, item in enumerate(cmd) if item == "--label")
            self.rows.append(
                ["abc123def456", name, "running", cmd[-3], "1 second ago", "Up 1 second",
                 "0.0.0.0:%s->80/tcp" % mapping.split(":")[0], labels]
            )
            return done("abc123def4567890\n")
        if verb in {"start", "stop", "restart"}:
            for row in self.rows:
                if row[1] == cmd[2]:
                    row[2] = "exited" if verb == "stop" else "running"
            return done()
        if verb == "rm":
            self.rows = [row for row in self.rows if row[1] != cmd[-1]]
            return done()
        if verb == "exec":
            return done("Linux guest-one 6.8.0 #1 SMP aarch64\n")
        raise AssertionError("unexpected docker verb: %s" % verb)


NODE_SCRIPT = r"""
import handler from %(gateway)s;

const base = process.env.NEOOS_BACKEND_URL;
const results = [];
function res() {
  const r = { statusCode: 200, headers: {}, payload: undefined };
  r.setHeader = (k, v) => { r.headers[String(k).toLowerCase()] = v; };
  r.status = (code) => { r.statusCode = code; return r; };
  r.json = (value) => { r.payload = value; return r; };
  r.send = (value) => { r.payload = value; return r; };
  r.end = () => r;
  return r;
}
async function call(method, url, body) {
  const out = res();
  const req = {
    method,
    url,
    headers: {
      authorization: 'Bearer site-jwt',
      'content-type': 'application/json',
      origin: 'https://neoos-2.vercel.app'
    },
    body: body === undefined ? '' : JSON.stringify(body)
  };
  await handler(req, out);
  let payload = out.payload;
  if (typeof payload === 'string') { try { payload = JSON.parse(payload); } catch (e) {} }
  results.push({ step: url, method, status: out.statusCode, body: payload });
  return payload;
}

await call('GET', '/api/instances');
const created = await call('POST', '/api/instances', { name: 'guest-one', os: 'ubuntu', instance_type: 'starter' });
const id = created && created.instance && created.instance.id;
await call('POST', '/api/instances?__path=cleanup', {});
await call('POST', '/api/instances?__path=' + encodeURIComponent(id + '/stop'), {});
await call('POST', '/api/instances?__path=' + encodeURIComponent(id + '/start'), {});
await call('POST', '/api/instances?__path=' + encodeURIComponent(id + '/extend'), { ttl_seconds: 1800 });
await call('POST', '/api/instances?__path=' + encodeURIComponent(id + '/exec'), { cmd: 'uname -a' });
await call('DELETE', '/api/instances?__path=' + encodeURIComponent(id));
await call('GET', '/api/instances');
process.stdout.write(JSON.stringify({ backend: base, results }));
"""


class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not node_binary():
            raise unittest.SkipTest("node is not installed")
        if not GATEWAY.exists():
            raise unittest.SkipTest("api/instances.js is missing")
        cls.backend = ThreadingHTTPServer(("127.0.0.1", 0), podroid_vps_server.Handler)
        cls.backend_thread = threading.Thread(target=cls.backend.serve_forever, daemon=True)
        cls.backend_thread.start()
        cls.backend_host, cls.backend_port = cls.backend.server_address

        cls.stub = ThreadingHTTPServer(("127.0.0.1", 0), SupabaseStub)
        cls.stub_thread = threading.Thread(target=cls.stub.serve_forever, daemon=True)
        cls.stub_thread.start()
        cls.stub_host, cls.stub_port = cls.stub.server_address

    @classmethod
    def tearDownClass(cls):
        for server, thread in ((cls.backend, cls.backend_thread), (cls.stub, cls.stub_thread)):
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def patch_panel(self, fake):
        patcher = mock.patch.multiple(
            podroid_vps_server,
            TOKEN="backend-token",
            subprocess=mock.Mock(
                run=fake,
                SubprocessError=subprocess.SubprocessError,
                CompletedProcess=subprocess.CompletedProcess,
                CalledProcessError=subprocess.CalledProcessError,
                TimeoutExpired=subprocess.TimeoutExpired,
            ),
        )
        self.addCleanup(patcher.stop)
        patcher.start()

    def test_the_console_calls_reach_the_real_backend_through_the_gateway(self):
        fake = FakeDocker()
        self.patch_panel(fake)

        script = tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False, encoding="utf-8")
        script.write(NODE_SCRIPT % {"gateway": json.dumps(GATEWAY.as_uri())})
        script.close()
        self.addCleanup(os.unlink, script.name)

        env = dict(os.environ)
        env.update({
            "NEOOS_BACKEND_URL": "http://127.0.0.1:%d" % self.backend_port,
            "NEOOS_API_TOKEN": "backend-token",
            "SUPABASE_URL": "http://127.0.0.1:%d" % self.stub_port,
        })
        result = subprocess.run(
            [node_binary(), script.name], capture_output=True, text=True, env=env, timeout=90
        )
        self.assertEqual(result.returncode, 0, result.stderr[-3000:])
        out = json.loads(result.stdout)
        steps = out["results"]
        self.assertEqual(len(steps), 9, steps)
        by_step = {}
        for item in steps:
            by_step.setdefault(item["step"], []).append(item)

        listing = by_step["/api/instances"][0]
        self.assertEqual(listing["status"], 200, listing)
        self.assertEqual(listing["body"]["instances"], [])

        created = by_step["/api/instances"][1]
        self.assertEqual(created["status"], 202, created)
        self.assertEqual(created["body"]["instance"]["spec"], "1 vCPU / 1GB RAM")

        cleanup = by_step["/api/instances?__path=cleanup"][0]
        self.assertEqual(cleanup["status"], 200, cleanup)
        self.assertEqual(cleanup["body"]["count"], 0)

        statuses = [item["status"] for item in steps]
        self.assertEqual(statuses, [200, 202, 200, 202, 202, 200, 200, 202, 200], steps)

        extend = steps[5]
        self.assertGreater(extend["body"]["ttl_seconds"], 0, extend)
        terminal = steps[6]
        self.assertIn("Linux guest-one", terminal["body"]["stdout"], terminal)

        final = steps[-1]
        self.assertEqual(final["body"]["instances"], [], final)

    def test_a_wrong_backend_token_is_reported_and_touches_no_container(self):
        fake = FakeDocker()
        self.patch_panel(fake)
        script = tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False, encoding="utf-8")
        script.write(NODE_SCRIPT % {"gateway": json.dumps(GATEWAY.as_uri())})
        script.close()
        self.addCleanup(os.unlink, script.name)
        env = dict(os.environ)
        env.update({
            "NEOOS_BACKEND_URL": "http://127.0.0.1:%d" % self.backend_port,
            "NEOOS_API_TOKEN": "wrong-token",
            "SUPABASE_URL": "http://127.0.0.1:%d" % self.stub_port,
        })
        # 잘못된 토큰: 백엔드가 401 로 거절하고 게이트웨이는 502 backend_auth_failed 로 알린다.
        result = subprocess.run(
            [node_binary(), script.name], capture_output=True, text=True, env=env, timeout=90
        )
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        steps = json.loads(result.stdout)["results"]
        self.assertEqual(steps[0]["status"], 502, steps[0])
        self.assertEqual(steps[0]["body"]["error"], "backend_auth_failed")
        self.assertEqual(fake.calls, [], "토큰이 틀렸으면 도커를 건드리지 않는다")


if __name__ == "__main__":
    unittest.main()

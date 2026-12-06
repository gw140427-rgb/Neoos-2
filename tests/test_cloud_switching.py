"""체험 모드 ↔ 실제 서버 전환이 꼬이지 않는지 검사한다.

두 층으로 본다.

  * 콘솔(/cloud) 쪽: 설정을 저장하면 '확인 중'으로 즉시 바뀌고, 동기화가 진행
    중이어도 요청을 버리지 않으며, 진짜 서버 목록이 이 기기(연습 모드) 저장소에
    섞이지 않고, 백엔드가 끊겼을 때 가짜 성공을 만들지 않는지.
  * 백엔드(podroid_vps_server.py) 쪽: 실제 HTTP 서버를 임시 포트에 띄우고
    목록·생성·재부팅·중지·시작·연장·터미널·정리·삭제를 콘솔과 같은 요청으로
    처음부터 끝까지 돌려 본다(도커는 가짜로 대신한다).
"""
import http.client
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import podroid_vps_server

ROOT = Path(__file__).resolve().parents[1]
CLOUD = ROOT / "docs" / "cloud" / "index.html"
AUTH = {"Authorization": "Bearer " + "t" * 40}


def cloud_html():
    return CLOUD.read_text(encoding="utf-8")


class ConsoleSwitchTests(unittest.TestCase):
    """연습 모드 ↔ 실제 서버 전환 코드가 상태를 섞지 않는지 소스로 확인한다."""

    def setUp(self):
        self.html = cloud_html()

    def test_saving_an_endpoint_shows_connecting_immediately(self):
        self.assertIn("function markConnecting(){", self.html)
        self.assertIn("engine.checked=false;", self.html)
        for block in ("saveCustomEndpoint", "resetCustomEndpoint"):
            body = re.search(r"function %s\(\)\{.*?\n\}" % block, self.html, re.S).group(0)
            self.assertIn("markConnecting();", body, block)
            self.assertIn("syncInstances(true);", body, block)

    def test_a_sync_requested_during_a_sync_is_not_dropped(self):
        self.assertIn("let syncQueued=false;", self.html)
        self.assertIn("if(syncInFlight){syncQueued=true;return;}", self.html)
        self.assertIn("if(syncQueued){syncQueued=false;", self.html)

    def test_backend_list_is_never_saved_as_trial_state(self):
        body = re.search(r"function saveInstances\(list\)\{.*?\n\}", self.html, re.S).group(0)
        self.assertIn("list.filter(function(i){return i&&i.local;})", body)
        # 성공한 동기화는 모드를 api 로 바꾸고, 실패하면 이 기기 서버만 다시 읽는다.
        sync = re.search(r"async function syncInstances\(silent\)\{.*?\n\}", self.html, re.S).group(0)
        self.assertIn("setEngineMode('api');", sync)
        self.assertIn("instances=loadInstances();", sync)
        self.assertIn("setEngineMode('local');", sync)

    def test_a_vanished_backend_is_not_faked_as_a_local_success(self):
        send = re.search(r"async function sendAction\(inst,action,extra\)\{.*?\n\}", self.html, re.S).group(0)
        fallback = send.split("backend_not_configured", 1)[1]
        self.assertNotIn("return {ok:true,local:true};", fallback)
        self.assertIn("return result;", fallback)
        self.assertIn("연결된 서버가 끊겨서 연습 모드로 돌아왔어요", send)

    def test_terminal_only_falls_back_when_the_backend_is_gone(self):
        run = re.search(r"async function runWebTermCommand\(event\)\{.*?\n\}", self.html, re.S).group(0)
        self.assertNotIn("result.status>=500", run)
        self.assertIn("data.error==='backend_not_configured'", run)
        self.assertIn("이 명령은 실제 서버에서 실행되지 않았어요", run)

    def test_logging_out_never_deletes_the_trial_servers(self):
        body = re.search(r"function clearAccountCache\(\)\{.*?\n\}", self.html, re.S).group(0)
        self.assertNotIn("removeItem(INSTANCE_KEY)", body)
        self.assertIn("instances=loadInstances();", body)

    def test_logged_out_visitors_do_not_see_a_stuck_checking_state(self):
        gate = re.search(r"function renderAuthGate\(\)\{.*?\n\}", self.html, re.S).group(0)
        self.assertIn("로그인 필요", gate)
        self.assertIn("!loggedIn&&!endpointBase()", gate)

    def test_connection_modal_does_not_promise_ssh_on_free_slots(self):
        self.assertNotIn("SSH 키 기반 접속 정보", self.html)
        self.assertIn("무료 슬롯은 공개 SSH 대신", self.html)
        self.assertIn("웹 터미널", self.html)

    def test_the_six_console_actions_use_the_same_paths_the_backend_serves(self):
        for snippet in (
            "apiFetch('/api/instances',{",
            "'/api/instances/'+encodeURIComponent(inst.id)+(action&&action!=='delete'?('/'+action):'')",
            "'/api/instances/'+encodeURIComponent(inst.id)+'/extend'",
            "'/api/instances/'+encodeURIComponent(inst.id)+'/exec'",
            "'/api/instances/cleanup'",
        ):
            self.assertIn(snippet, self.html)


class SaveInstancesLogicTests(unittest.TestCase):
    """페이지의 saveInstances 를 node 로 그대로 실행해, 실제 서버 목록이 저장되지 않는지 본다."""

    def test_only_trial_servers_are_persisted(self):
        node = shutil.which("node") or shutil.which("nodejs")
        if not node:
            self.skipTest("node is not installed")
        html = cloud_html()
        start = html.index("function saveInstances(list){")
        end = html.index("function renderInstances(){")
        script = "\n".join([
            "const INSTANCE_KEY='neoos-instances-test';",
            "const store={};",
            "const localStorage={setItem:(k,v)=>{store[k]=v;},removeItem:(k)=>{delete store[k];}};",
            html[start:end],
            "function assert(ok,msg){if(!ok)throw new Error(msg);}",
            "saveInstances([{id:'real-1',name:'backend'},{id:'local-1',local:true}]);",
            "const saved=JSON.parse(store[INSTANCE_KEY]||'[]');",
            "assert(saved.length===1,'only trial server must persist');",
            "assert(saved[0].id==='local-1','trial server kept');",
            "saveInstances([{id:'real-2'}]);",
            "assert(JSON.parse(store[INSTANCE_KEY]).length===0,'no backend servers saved');",
            "saveInstances(null);",
            "assert(JSON.parse(store[INSTANCE_KEY]).length===0,'null is safe');",
        ])
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".mjs", delete=False) as handle:
            handle.write(script)
            path = handle.name
        try:
            result = subprocess.run([node, path], capture_output=True, text=True)
        finally:
            os.unlink(path)
        self.assertEqual(result.returncode, 0, result.stderr)


class BackendFlowTests(unittest.TestCase):
    """콘솔이 부르는 실제 API 흐름을 임시 포트의 진짜 HTTP 서버로 돌려 본다."""

    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), podroid_vps_server.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.host, cls.port = cls.server.server_address
        time.sleep(0.05)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection(self.host, self.port, timeout=5)
        payload = json.dumps(body).encode() if body is not None else None
        merged = dict(headers or {})
        if payload is not None:
            merged.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=payload, headers=merged)
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response.status, json.loads(data or b"{}")

    def panel(self, fake, token="t" * 40, ttl_store=""):
        env = {"NEOOS_TTL_STORE": ttl_store} if ttl_store else {}
        patcher = mock.patch.multiple(
            podroid_vps_server,
            TOKEN=token,
            subprocess=mock.Mock(
                run=fake,
                SubprocessError=subprocess.SubprocessError,
                CompletedProcess=subprocess.CompletedProcess,
                CalledProcessError=subprocess.CalledProcessError,
                TimeoutExpired=subprocess.TimeoutExpired,
            ),
        )
        stack = patcher
        self.addCleanup(stack.stop)
        stack.start()
        env_patch = mock.patch.dict(os.environ, env, clear=False)
        self.addCleanup(env_patch.stop)
        env_patch.start()

    def test_trial_to_real_switching_flow(self):
        """목록 → 생성 → 재부팅 → 끄기 → 켜기 → 연장 → 터미널 → 정리 → 삭제."""
        store = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        store.write("{}")
        store.close()
        self.addCleanup(os.unlink, store.name)
        now = int(time.time())
        expired = [
            "ee1122334455",
            "guest-old",
            "running",
            "alpine:latest",
            "40 minutes ago",
            "Up 40 minutes",
            "",
            "neoos.managed=guest,neoos.expires_at=%d" % (now - 60),
        ]
        fake = FakeDocker(rows=[expired])
        self.panel(fake, ttl_store=store.name)

        status, listing = self.request("GET", "/api/instances", headers=AUTH)
        self.assertEqual(status, 200)
        self.assertEqual(listing["capacity"], {"used": 1, "max": 4})
        self.assertEqual([i["id"] for i in listing["instances"]], ["ee1122334455"])
        self.assertEqual(listing["instances"][0]["ttl_seconds"], 0)

        status, created = self.request(
            "POST",
            "/api/instances",
            {"name": "guest-one", "os": "ubuntu", "instance_type": "starter", "volume_gb": 16},
            headers=AUTH,
        )
        self.assertEqual(status, 202, created)
        inst = created["instance"]
        self.assertEqual(inst["name"], "guest-one")
        self.assertEqual(inst["spec"], "1 vCPU / 1GB RAM")
        self.assertEqual(inst["storage"], "16GB 저장공간")
        self.assertEqual(created["capacity"], {"used": 2, "max": 4})
        instance_id = inst["id"]

        status, _ = self.request("POST", "/api/instances/%s/reboot" % instance_id, {}, headers=AUTH)
        self.assertEqual(status, 202)
        status, _ = self.request("POST", "/api/instances/%s/stop" % instance_id, {}, headers=AUTH)
        self.assertEqual(status, 202)
        status, listing = self.request("GET", "/api/instances", headers=AUTH)
        self.assertEqual([i["state"] for i in listing["instances"] if i["id"] == instance_id], ["stopped"])
        status, _ = self.request("POST", "/api/instances/%s/start" % instance_id, {}, headers=AUTH)
        self.assertEqual(status, 202)
        status, listing = self.request("GET", "/api/instances", headers=AUTH)
        self.assertEqual([i["state"] for i in listing["instances"] if i["id"] == instance_id], ["running"])

        before = [i for i in listing["instances"] if i["id"] == instance_id][0]["expires_at"]
        status, extended = self.request(
            "POST", "/api/instances/%s/extend" % instance_id, {"ttl_seconds": 1800}, headers=AUTH
        )
        self.assertEqual(status, 200, extended)
        self.assertGreater(extended["instance"]["expires_at"], before)

        status, terminal = self.request(
            "POST", "/api/instances/%s/exec" % instance_id, {"cmd": "uname -a"}, headers=AUTH
        )
        self.assertEqual(status, 200, terminal)
        self.assertEqual(terminal["stdout"].strip(), "ok")
        self.assertIn("exit_code", terminal)

        status, cleaned = self.request("POST", "/api/instances/cleanup", {}, headers=AUTH)
        self.assertEqual(status, 200, cleaned)
        self.assertEqual(cleaned["removed"], ["guest-old"])

        status, _ = self.request("DELETE", "/api/instances/%s" % instance_id, headers=AUTH)
        self.assertEqual(status, 202)
        status, listing = self.request("GET", "/api/instances", headers=AUTH)
        self.assertEqual(listing["instances"], [])
        self.assertEqual(listing["capacity"]["used"], 0)

    def test_every_call_needs_the_bearer_token(self):
        fake = FakeDocker()
        self.panel(fake)
        for method, path in (
            ("GET", "/api/instances"),
            ("POST", "/api/instances/cleanup"),
            ("POST", "/api/instances/guest-one/start"),
            ("DELETE", "/api/instances/guest-one"),
            ("POST", "/api/instances/guest-one/exec"),
        ):
            status, payload = self.request(method, path, {} if method == "POST" else None)
            self.assertEqual(status, 401, path)
            self.assertEqual(payload["error"], "unauthorized", path)
        self.assertEqual(fake.calls, [])


class FakeDocker:
    """`subprocess.run` 자리에 들어가는 가짜 도커 (tests/test_podroid_vps_server.py 와 같은 규칙)."""

    def __init__(self, rows=None, stats=None, exec_code=0, exec_out="ok\n", exec_err=""):
        self.rows = [list(item) for item in (rows or [])]
        self.stats = stats or {}
        self.exec_code = exec_code
        self.exec_out = exec_out
        self.exec_err = exec_err
        self.calls = []

    @staticmethod
    def done(cmd, stdout="", stderr="", code=0):
        return subprocess.CompletedProcess(cmd, code, stdout, stderr)

    def __call__(self, cmd, **kwargs):
        if kwargs.get("shell"):
            raise AssertionError("docker must never run through a shell")
        if cmd[0] != "docker":
            raise AssertionError("unexpected binary: %s" % cmd[0])
        self.calls.append(list(cmd))
        verb = cmd[1]
        if verb == "ps":
            return self.done(cmd, "\n".join("|".join(item) for item in self.rows))
        if verb == "stats":
            return self.done(
                cmd, "\n".join("%s|%s|%s" % (cid, v["cpu"], v["mem"]) for cid, v in self.stats.items())
            )
        if verb == "run":
            name = cmd[cmd.index("--name") + 1]
            mapping = cmd[cmd.index("-p") + 1]
            labels = ",".join(cmd[index + 1] for index, item in enumerate(cmd) if item == "--label")
            self.rows.append(
                [
                    "c0ffee123456",
                    name,
                    "running",
                    cmd[-3],
                    "1 second ago",
                    "Up 1 second",
                    "0.0.0.0:%s->80/tcp" % mapping.split(":")[0],
                    labels,
                ]
            )
            return self.done(cmd, "c0ffee1234567890\n")
        if verb in {"start", "stop", "restart"}:
            target = cmd[2]
            for item in self.rows:
                if item[1] == target:
                    item[2] = "running" if verb in {"start", "restart"} else "exited"
            return self.done(cmd)
        if verb == "rm":
            self.rows = [item for item in self.rows if item[1] != cmd[-1]]
            return self.done(cmd)
        if verb == "exec":
            return self.done(cmd, self.exec_out, self.exec_err, self.exec_code)
        raise AssertionError("unexpected docker verb: %s" % verb)


if __name__ == "__main__":
    unittest.main()

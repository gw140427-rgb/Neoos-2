"""Tests for the Podroid VPS panel: slots, isolation flags, TTL and the terminal."""
import contextlib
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

TOKEN = "t" * 40
AUTH = {"Authorization": "Bearer " + TOKEN}


def done(cmd, stdout="", stderr="", code=0):
    return subprocess.CompletedProcess(cmd, code, stdout, stderr)


def row(
    cid="aaaabbbbcccc",
    name="guest-one",
    state="running",
    image="alpine:latest",
    ports="0.0.0.0:8101->80/tcp",
    labels="neoos.managed=guest,neoos.expires_at=2000000000",
):
    return [cid, name, state, image, "2 minutes ago", "Up 2 minutes", ports, labels]


class FakeTermProc:
    """Stands in for the persistent `docker exec -i <guest> sh` process.

    TermSession writes the command plus a sentinel printf to stdin and
    reads merged stdout/stderr from a pipe, so the fake answers each
    write with the canned output followed by the sentinel and exit code.
    """

    def __init__(self, fake):
        self.fake = fake
        self._read_fd, self._write_fd = os.pipe()
        self.stdout = os.fdopen(self._read_fd, "rb", buffering=0)
        self.stdin = self
        self._dead = False

    def write(self, data):
        text = data.decode("utf-8", "replace")
        match = re.search(r"(__NEOOS_END_\d+__:)", text)
        marker = match.group(1) if match else "__NEOOS_END_1__:"
        error = self.fake.exec_error
        if isinstance(error, subprocess.TimeoutExpired):
            os.write(self._write_fd, (error.output or "").encode())
            return len(data)
        if isinstance(error, subprocess.CalledProcessError):
            out = (error.output or "") + (error.stderr or "")
            code = error.returncode
        else:
            out = self.fake.exec_out + self.fake.exec_err
            code = self.fake.exec_code
        os.write(self._write_fd, (out + "\n" + marker + str(code) + "\n").encode())
        return len(data)

    def flush(self):
        pass

    def poll(self):
        return 0 if self._dead else None

    def kill(self):
        if not self._dead:
            self._dead = True
            try:
                os.close(self._write_fd)
            except OSError:
                pass


class FakeDocker:
    """Stands in for `subprocess.run`, so no Docker is needed to test."""

    def __init__(self, rows=None, stats=None, ips=None, exec_code=0, exec_out="ok\n", exec_err="", exec_error=None):
        self.rows = [list(item) for item in (rows or [])]
        self.stats = stats or {}
        self.ips = ips or {}
        self.exec_code = exec_code
        self.exec_out = exec_out
        self.exec_err = exec_err
        self.exec_error = exec_error
        self.calls = []
        self.fail_on = set()
        self.fail_next_run = False

    def __call__(self, cmd, **kwargs):
        if kwargs.get("shell"):
            raise AssertionError("docker must never run through a shell")
        if cmd[0] != "docker":
            raise AssertionError("unexpected binary: %s" % cmd[0])
        self.calls.append(list(cmd))
        verb = cmd[1]
        if verb in self.fail_on:
            raise subprocess.CalledProcessError(1, cmd, output="", stderr="boom")
        if verb == "ps":
            return done(cmd, "\n".join("|".join(item) for item in self.rows))
        if verb == "stats":
            lines = ["%s|%s|%s" % (cid, value["cpu"], value["mem"]) for cid, value in self.stats.items()]
            return done(cmd, "\n".join(lines))
        if verb == "run":
            if self.fail_next_run:
                self.fail_next_run = False
                raise subprocess.CalledProcessError(1, cmd, output="", stderr="operation not permitted")
            name = cmd[cmd.index("--name") + 1]
            mapping = cmd[cmd.index("-p") + 1]
            labels = ",".join(cmd[index + 1] for index, item in enumerate(cmd) if item == "--label")
            image = cmd[-3]
            host_port, container_port = mapping.split(":")[:2]
            self.rows.append(
                [
                    "c0ffee123456",
                    name,
                    "running",
                    image,
                    "1 second ago",
                    "Up 1 second",
                    "0.0.0.0:%s->%s/tcp" % (host_port, container_port),
                    labels,
                ]
            )
            return done(cmd, "c0ffee1234567890\n")
        if verb == "image":
            return done(cmd)
        if verb == "build":
            return done(cmd, "built\n")
        if verb == "inspect":
            lines = ["%s|%s" % (part, self.ips[part]) for part in cmd if part in self.ips]
            return done(cmd, "\n".join(lines))
        if verb in {"start", "stop", "restart"}:
            target = cmd[2]
            for item in self.rows:
                if item[1] == target:
                    item[2] = "running" if verb in {"start", "restart"} else "exited"
            return done(cmd)
        if verb == "rm":
            target = cmd[-1]
            self.rows = [item for item in self.rows if item[1] != target]
            return done(cmd)
        if verb == "exec":
            if self.exec_error:
                raise self.exec_error
            return done(cmd, self.exec_out, self.exec_err, self.exec_code)
        raise AssertionError("unexpected docker verb: %s" % verb)

    def popen(self, cmd, **kwargs):
        if cmd[:2] != ["docker", "exec"]:
            raise AssertionError("unexpected Popen: %s" % (cmd,))
        self.calls.append(list(cmd))
        return FakeTermProc(self)


class PodroidPanelTests(unittest.TestCase):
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

    def request(self, method="GET", path="/api/instances", body=None, headers=None):
        conn = http.client.HTTPConnection(self.host, self.port, timeout=5)
        payload = json.dumps(body).encode() if body is not None else None
        merged = dict(headers or {})
        if payload is not None:
            merged.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=payload, headers=merged)
        response = conn.getresponse()
        data = response.read()
        result = response.status, dict(response.getheaders()), data
        conn.close()
        return result

    @contextlib.contextmanager
    def panel(self, fake, token=TOKEN, max_containers=4):
        # Persistent terminal sessions are keyed by guest name; clear them
        # so one test's fake shell never answers another test's command.
        with podroid_vps_server._term_sessions_lock:
            sessions = list(podroid_vps_server._term_sessions.values())
            podroid_vps_server._term_sessions.clear()
        for session in sessions:
            session.close()
        with mock.patch.multiple(
            podroid_vps_server,
            TOKEN=token,
            MAX_CONTAINERS=max_containers,
            TERM_TIMEOUT=0.5,
            subprocess=mock.Mock(run=fake, Popen=fake.popen,
                                 PIPE=subprocess.PIPE, STDOUT=subprocess.STDOUT,
                                 SubprocessError=subprocess.SubprocessError,
                                 CompletedProcess=subprocess.CompletedProcess,
                                 CalledProcessError=subprocess.CalledProcessError,
                                 TimeoutExpired=subprocess.TimeoutExpired),
        ):
            yield

    def authed(self, method="GET", path="/api/instances", body=None, headers=None):
        merged = dict(headers or {})
        merged.update(AUTH)
        return merged

    # -- health & auth ------------------------------------------------------
    def test_health_is_public_and_minimal(self):
        status, _, body = self.request(path="/health")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"status": "ok", "provider": "podroid"})

    def test_listing_requires_the_bearer_token(self):
        fake = FakeDocker([row()])
        with self.panel(fake):
            for token in (None, "wrong-token"):
                headers = {"Authorization": "Bearer " + token} if token else {}
                status, _, body = self.request(headers=headers)
                self.assertEqual(status, 401, token)
                self.assertEqual(json.loads(body)["error"], "unauthorized")
            self.assertEqual(fake.calls, [])
            status, _, _ = self.request(headers=AUTH)
        self.assertEqual(status, 200)

    def test_token_can_be_left_unset_for_a_private_network(self):
        fake = FakeDocker([row()])
        with self.panel(fake, token=""):
            status, _, _ = self.request()
        self.assertEqual(status, 200)

    # -- listing ------------------------------------------------------------
    def _reset_metrics_cache(self):
        with podroid_vps_server._metrics_lock:
            podroid_vps_server._metrics_cache.update({"stats": {}, "ips": {}, "at": 0.0})
            podroid_vps_server._metrics_refreshing = False

    def _list_until(self, predicate):
        """Poll the list until the background metrics refresh lands."""
        deadline = time.time() + 5
        payload = None
        while time.time() < deadline:
            status, _, body = self.request(headers=AUTH)
            self.assertEqual(status, 200)
            payload = json.loads(body)
            if predicate(payload):
                return payload
            time.sleep(0.05)
        return payload

    def test_listing_merges_stats_ports_and_capacity(self):
        # Stats/IPs are served from a background-refreshed cache (docker
        # stats costs ~10s on the phone), so the first list may show "—"
        # and the numbers land on a following list.
        self._reset_metrics_cache()
        fake = FakeDocker(
            rows=[row(), row(cid="ddddeeeeffff", name="box", ports="", labels="com.docker.compose.project=neoos-2,com.docker.compose.service=box")],
            stats={"aaaabbbbcccc": {"cpu": "2.34%", "mem": "12MiB / 512MiB"}},
        )
        with self.panel(fake):
            payload = self._list_until(lambda p: p["instances"][0]["cpu"] == "2.34%")
        self.assertEqual(payload["capacity"], {"used": 1, "max": 4})
        self.assertEqual(payload["containers"], 2)
        first, second = payload["instances"]
        self.assertEqual(first["cpu"], "2.34%")
        self.assertEqual(first["mem"], "12MiB / 512MiB")
        self.assertEqual(first["ports"], "8101->80/tcp")
        self.assertFalse(first["protected"])
        self.assertTrue(first["isReal"])
        self.assertEqual(second["cpu"], "—")
        self.assertTrue(second["protected"])
        self.assertIn("stats", " ".join(call[1] for call in fake.calls))

    def test_listing_shows_the_internal_ip(self):
        self._reset_metrics_cache()
        fake = FakeDocker([row()], ips={"aaaabbbbcccc": "172.17.0.5"})
        with self.panel(fake):
            payload = self._list_until(lambda p: p["instances"][0]["ip"] == "172.17.0.5")
        self.assertEqual(payload["instances"][0]["ip"], "172.17.0.5")

    def test_listing_hides_unlabelled_transient_containers(self):
        # Image builds run their steps in short-lived, auto-named
        # containers with no labels at all. They used to leak into the
        # console list and vanish on the next refresh, looking like
        # servers appearing and disappearing.
        self._reset_metrics_cache()
        fake = FakeDocker(
            rows=[
                row(),
                row(cid="eeeeffff0000", name="peaceful_fermi", labels=""),
            ]
        )
        with self.panel(fake):
            status, _, body = self.request(headers=AUTH)
        payload = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual(payload["containers"], 1)
        self.assertEqual([item["name"] for item in payload["instances"]], ["guest-one"])

    def test_listing_diagnostics_reveal_hidden_containers(self):
        # The panel list hides transient containers on purpose, but the
        # admin page needs to see them: "my server is not in the list"
        # is only diagnosable if the hidden rows are visible somewhere.
        self._reset_metrics_cache()
        fake = FakeDocker(
            rows=[
                row(),
                row(cid="eeeeffff0000", name="peaceful_fermi", labels=""),
            ]
        )
        with self.panel(fake):
            status, _, body = self.request(headers=AUTH)
        payload = json.loads(body)
        self.assertEqual(status, 200)
        diag = payload["diagnostics"]
        self.assertEqual(diag["containers_total"], 2)
        by_name = {item["name"]: item for item in diag["containers"]}
        self.assertTrue(by_name["guest-one"]["visible"])
        self.assertFalse(by_name["peaceful_fermi"]["visible"])
        self.assertEqual(by_name["peaceful_fermi"]["managed"], "")

    def test_listing_survives_a_stats_failure(self):
        self._reset_metrics_cache()
        fake = FakeDocker([row()], stats={"aaaabbbbcccc": {"cpu": "1%", "mem": "8MiB / 512MiB"}})
        fake.fail_on = {"stats"}
        with self.panel(fake):
            status, _, body = self.request(headers=AUTH)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["instances"][0]["cpu"], "—")

    def test_docker_unavailable_is_a_clean_503_or_500(self):
        fake = FakeDocker([row()])
        fake.fail_on = {"ps"}
        with self.panel(fake):
            status, _, body = self.request(headers=AUTH)
        self.assertEqual(status, 500)
        self.assertEqual(json.loads(body)["error"], "docker_error")

    # -- creation -----------------------------------------------------------
    def test_create_applies_isolation_limits_labels_and_a_port(self):
        fake = FakeDocker()
        with self.panel(fake):
            status, _, body = self.request(
                "POST",
                "/api/instances",
                {"name": "guest-two", "os": "alpine", "instance_type": "podroid-guest", "volume_gb": 8},
                headers=self.authed(),
            )
        payload = json.loads(body)
        self.assertEqual(status, 202, body)
        self.assertEqual(payload["instance"]["name"], "guest-two")
        self.assertEqual(payload["instance"]["ports"], "8101->2222/tcp")
        self.assertEqual(payload["capacity"], {"used": 1, "max": 4})
        run = [call for call in fake.calls if call[1] == "run"][0]
        for flag in (
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--memory=512m",
            "--cpus=1",
            "--pids-limit=64",
        ):
            self.assertIn(flag, run, flag)
        self.assertEqual(payload["instance"]["spec"], "1 vCPU / 512MB RAM")
        self.assertEqual(payload["instance_type"], "podroid-guest")
        self.assertEqual(run[run.index("-p") + 1], "8101:2222")
        self.assertIn("neoos.managed=guest", run)
        expires = [item for item in run if item.startswith("neoos.expires_at=")][0]
        self.assertAlmostEqual(int(expires.split("=", 1)[1]), int(time.time()) + 1800, delta=5)

    def test_create_retries_without_cap_add_when_dockerd_rejects_it(self):
        # Podroid's dockerd may reject --cap-add (98a83cd hardening) even
        # though the flags work on a normal host: creation worked until
        # that commit and has failed with docker_error since. Create must
        # retry once without the cap-add instead of failing outright.
        fake = FakeDocker()
        fake.fail_next_run = True
        with self.panel(fake):
            status, _, body = self.request(
                "POST",
                "/api/instances",
                {"name": "guest-retry", "os": "alpine", "instance_type": "podroid-guest", "volume_gb": 8},
                headers=self.authed(),
            )
        payload = json.loads(body)
        self.assertEqual(status, 202, body)
        runs = [call for call in fake.calls if call[1] == "run"]
        self.assertEqual(len(runs), 2)
        self.assertIn("--cap-add=SETUID,SETGID,CHOWN,FOWNER,DAC_OVERRIDE", runs[0])
        self.assertNotIn("--cap-add=SETUID,SETGID,CHOWN,FOWNER,DAC_OVERRIDE", runs[1])
        self.assertIn("--cap-drop=ALL", runs[1])

    def test_create_reports_docker_error_when_both_run_attempts_fail(self):
        fake = FakeDocker()
        fake.fail_on = {"run"}
        with self.panel(fake):
            status, _, body = self.request(
                "POST",
                "/api/instances",
                {"name": "guest-fail", "os": "alpine", "instance_type": "podroid-guest", "volume_gb": 8},
                headers=self.authed(),
            )
        payload = json.loads(body)
        self.assertEqual(status, 500, body)
        self.assertEqual(payload["error"], "docker_error")
        runs = [call for call in fake.calls if call[1] == "run"]
        self.assertEqual(len(runs), 2)

    def test_create_waits_for_the_guest_image_instead_of_building_inline(self):
        # The guest image is a local tag, and building it takes minutes on
        # the phone — far past the console's request timeout. Create must
        # refuse fast with guest_image_building, build in the background,
        # and only run the guest once the image is ready. (The old inline
        # build is how created guests used to vanish: the request timed
        # out long before the container ever ran.)
        fake = FakeDocker()
        fake.fail_on = {"image"}
        podroid_vps_server._guest_image.update({"state": "unknown", "error": None, "at": 0.0})
        with self.panel(fake):
            status, _, body = self.request(
                "POST",
                "/api/instances",
                {"name": "guest-two", "os": "ubuntu"},
                headers=self.authed(),
            )
            self.assertEqual(status, 503, body)
            self.assertEqual(json.loads(body)["error"], "guest_image_building")
            deadline = time.time() + 5
            while podroid_vps_server.guest_image_state() != "ready" and time.time() < deadline:
                time.sleep(0.05)
            self.assertEqual(podroid_vps_server.guest_image_state(), "ready")
            fake.fail_on = set()
            status, _, body = self.request(
                "POST",
                "/api/instances",
                {"name": "guest-two", "os": "ubuntu"},
                headers=self.authed(),
            )
        self.assertEqual(status, 202, body)
        verbs = [call[1] for call in fake.calls]
        self.assertIn("build", verbs)
        self.assertLess(verbs.index("build"), verbs.index("run"))
        run = [call for call in fake.calls if call[1] == "run"][0]
        self.assertEqual(run[-3], podroid_vps_server.GUEST_IMAGE)
        payload = json.loads(body)
        self.assertEqual(payload["instance"]["os"], "Ubuntu 26.04 LTS")
        # Inside the guest you are root; the promise is guests-only.
        self.assertEqual(payload["instance"]["user"], "root")

    # -- guest images -------------------------------------------------------
    def _reset_guest_image_states(self):
        with podroid_vps_server._guest_image_lock:
            for tag in (
                podroid_vps_server.GUEST_IMAGE,
                podroid_vps_server.GUEST_ALPINE_IMAGE,
                podroid_vps_server.GUEST_DEBIAN_IMAGE,
            ):
                podroid_vps_server._guest_image_slot_locked(tag).update(
                    {"state": "unknown", "error": None, "at": 0.0}
                )

    def _wait_for_build(self, tag, timeout=5):
        """Wait for the background build of this tag to stop running."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            with podroid_vps_server._guest_image_lock:
                state = podroid_vps_server._guest_image_slot_locked(tag)["state"]
            if state != "building":
                return state
            time.sleep(0.02)
        return "building"

    def test_created_alpine_guest_runs_the_alpines_own_image(self):
        # The Alpine choice is the ultra-light image, built from its own
        # context on the phone. It must not run (or wait for) the Ubuntu
        # image, and building one must not mark the other ready.
        fake = FakeDocker()
        fake.fail_on = {"image"}
        self._reset_guest_image_states()
        with self.panel(fake):
            status, _, body = self.request(
                "POST", "/api/instances", {"name": "guest-light", "os": "alpine"}, headers=self.authed()
            )
            self.assertEqual(status, 503, body)
            refused = json.loads(body)
            self.assertEqual(refused["error"], "guest_image_building")
            self.assertEqual(refused["image"], podroid_vps_server.GUEST_ALPINE_IMAGE)
            self.assertEqual(self._wait_for_build(podroid_vps_server.GUEST_ALPINE_IMAGE), "ready")
            self.assertEqual(
                podroid_vps_server.guest_image_state(podroid_vps_server.GUEST_IMAGE), "missing"
            )
            fake.fail_on = set()
            status, _, body = self.request(
                "POST", "/api/instances", {"name": "guest-light", "os": "alpine"}, headers=self.authed()
            )
        self.assertEqual(status, 202, body)
        run = [call for call in fake.calls if call[1] == "run"][0]
        self.assertEqual(run[-3], podroid_vps_server.GUEST_ALPINE_IMAGE)
        build = [call for call in fake.calls if call[1] == "build"][0]
        self.assertEqual(build[build.index("-t") + 1], podroid_vps_server.GUEST_ALPINE_IMAGE)
        self.assertTrue(build[-1].endswith("docker/guest-alpine"), build[-1])
        self.assertNotIn(podroid_vps_server.GUEST_IMAGE, [call[-3] for call in fake.calls if call[1] == "run"])
        self.assertEqual(json.loads(body)["instance"]["os"], "Alpine Linux")

    def test_create_without_os_defaults_to_alpine(self):
        # No "os" in the create request means the lightest image: Alpine is
        # the default for new guests, so the phone does not build (or wait
        # for) the Ubuntu image.
        fake = FakeDocker()
        fake.fail_on = {"image"}
        self._reset_guest_image_states()
        with self.panel(fake):
            status, _, body = self.request(
                "POST", "/api/instances", {"name": "guest-default"}, headers=self.authed()
            )
            self.assertEqual(status, 503, body)
            refused = json.loads(body)
            self.assertEqual(refused["error"], "guest_image_building")
            self.assertEqual(refused["image"], podroid_vps_server.GUEST_ALPINE_IMAGE)
            self.assertEqual(self._wait_for_build(podroid_vps_server.GUEST_ALPINE_IMAGE), "ready")
            self.assertEqual(
                podroid_vps_server.guest_image_state(podroid_vps_server.GUEST_IMAGE), "missing"
            )
            fake.fail_on = set()
            status, _, body = self.request(
                "POST", "/api/instances", {"name": "guest-default"}, headers=self.authed()
            )
        self.assertEqual(status, 202, body)
        run = [call for call in fake.calls if call[1] == "run"][0]
        self.assertEqual(run[-3], podroid_vps_server.GUEST_ALPINE_IMAGE)
        self.assertEqual(json.loads(body)["instance"]["os"], "Alpine Linux")

    def test_a_failed_build_is_reported_instead_of_looping_forever(self):
        # A broken Dockerfile used to leave "missing", so every create
        # restarted the same failing build and the console just saw
        # 503-building forever, with no reason anywhere. Now the failure is
        # 
        # remembered with its reason and a create says what broke.
        fake = FakeDocker()
        fake.fail_on = {"image", "build"}
        self._reset_guest_image_states()
        with self.panel(fake):
            status, _, body = self.request(
                "POST", "/api/instances", {"name": "guest-two", "os": "ubuntu"}, headers=self.authed()
            )
            self.assertEqual(status, 503, body)
            self.assertEqual(json.loads(body)["error"], "guest_image_building")
            self.assertEqual(self._wait_for_build(podroid_vps_server.GUEST_IMAGE), "failed")
            status, _, body = self.request(
                "POST", "/api/instances", {"name": "guest-two", "os": "ubuntu"}, headers=self.authed()
            )
            self.assertEqual(status, 503, body)
            failed = json.loads(body)
            self.assertEqual(failed["error"], "guest_image_build_failed")
            self.assertEqual(failed["os"], "ubuntu")
            self.assertEqual(failed["image"], podroid_vps_server.GUEST_IMAGE)
            self.assertIn("boom", failed["detail"])
            self.assertGreater(failed["retry_after"], 0)
            # No second rebuild attempts while the cooldown runs.
            self.assertEqual(len([call for call in fake.calls if call[1] == "build"]), 1)
            status, _, body = self.request(headers=self.authed())
        listing = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual(listing["guest_image"], "failed")
        self.assertIn("boom", listing["guest_image_error"])
        self.assertEqual(listing["guest_images"]["ubuntu"]["state"], "failed")
        self.assertIn("boom", listing["guest_images"]["ubuntu"]["error"])
        self.assertGreater(listing["guest_images"]["ubuntu"]["retry_after"], 0)
        # The other image is not dragged down with it.
        self.assertEqual(listing["guest_images"]["alpine"]["state"], "missing")

    def test_a_failed_build_is_retried_once_the_cooldown_passes(self):
        fake = FakeDocker()
        fake.fail_on = {"image", "build"}
        self._reset_guest_image_states()
        with mock.patch.object(podroid_vps_server, "GUEST_IMAGE_FAILED_COOLDOWN", 0.0), self.panel(fake):
            self.request(
                "POST", "/api/instances", {"name": "guest-two", "os": "ubuntu"}, headers=self.authed()
            )
            self.assertEqual(self._wait_for_build(podroid_vps_server.GUEST_IMAGE), "failed")
            self.assertEqual(len([call for call in fake.calls if call[1] == "build"]), 1)
            status, _, body = self.request(
                "POST", "/api/instances", {"name": "guest-two", "os": "ubuntu"}, headers=self.authed()
            )
            self.assertEqual(status, 503, body)
            self.assertEqual(json.loads(body)["error"], "guest_image_building")
            self.assertEqual(self._wait_for_build(podroid_vps_server.GUEST_IMAGE), "failed")
            self.assertEqual(len([call for call in fake.calls if call[1] == "build"]), 2)

    def test_a_ready_image_needs_no_build_or_inspect(self):
        fake = FakeDocker()
        self._reset_guest_image_states()
        with podroid_vps_server._guest_image_lock:
            podroid_vps_server._guest_image_slot_locked(podroid_vps_server.GUEST_ALPINE_IMAGE).update(
                {"state": "ready", "error": None, "at": time.time()}
            )
        with self.panel(fake):
            status, _, body = self.request(
                "POST", "/api/instances", {"name": "guest-light", "os": "alpine"}, headers=self.authed()
            )
        self.assertEqual(status, 202, body)
        self.assertEqual([call for call in fake.calls if call[1] == "build"], [])

    def test_debian_runs_its_own_image(self):
        # Debian no longer shares the Ubuntu base: it has its own slim
        # image, so the list reports the image that actually runs, not
        # the label the visitor clicked.
        fake = FakeDocker()
        self._reset_guest_image_states()
        with podroid_vps_server._guest_image_lock:
            podroid_vps_server._guest_image_slot_locked(podroid_vps_server.GUEST_DEBIAN_IMAGE).update(
                {"state": "ready", "error": None, "at": time.time()}
            )
        with self.panel(fake):
            status, _, body = self.request(
                "POST", "/api/instances", {"name": "guest-deb", "os": "debian"}, headers=self.authed()
            )
        self.assertEqual(status, 202, body)
        run = [call for call in fake.calls if call[1] == "run"][0]
        self.assertEqual(run[-3], podroid_vps_server.GUEST_DEBIAN_IMAGE)
        self.assertEqual(json.loads(body)["instance"]["os"], "Debian 13 Trixie")

    def test_public_free_slot_spec_matches_the_console(self):
        self.assertEqual(podroid_vps_server.CPU_LIMIT, "1")
        self.assertEqual(podroid_vps_server.MEMORY_LIMIT, "512m")
        self.assertEqual(podroid_vps_server.MEMORY_LABEL, "512MB")
        cloud = (Path(__file__).resolve().parents[1] / "docs/cloud/index.html").read_text(encoding="utf-8")
        self.assertIn("무료 슬롯 (1 vCPU · 512MB RAM)", cloud)
        self.assertNotIn("0.5 vCPU", cloud)
        self.assertNotIn("256MB RAM", cloud)

    def test_create_picks_the_next_free_port(self):
        fake = FakeDocker([row(ports="0.0.0.0:8101->80/tcp")])
        with self.panel(fake):
            status, _, body = self.request(
                "POST", "/api/instances", {"name": "guest-two", "os": "debian"}, headers=self.authed()
            )
        self.assertEqual(status, 202, body)
        run = [call for call in fake.calls if call[1] == "run"][0]
        self.assertEqual(run[run.index("-p") + 1], "8102:2222")

    def test_full_capacity_returns_429(self):
        rows = [row(cid="id000000000%d" % index, name="guest-%d" % index, ports="") for index in range(4)]
        fake = FakeDocker(rows)
        with self.panel(fake):
            status, _, body = self.request(
                "POST", "/api/instances", {"name": "guest-five", "os": "ubuntu"}, headers=self.authed()
            )
        payload = json.loads(body)
        self.assertEqual(status, 429)
        self.assertEqual(payload["error"], "capacity_full")
        self.assertEqual(payload["message"], "현재 서버 슬롯이 가득 찼습니다. 잠시 후 다시 시도해 주세요.")
        self.assertFalse([call for call in fake.calls if call[1] == "run"])

    def test_create_rejects_bad_names_and_images(self):
        fake = FakeDocker()
        cases = [
            ({"name": "-rm-rf", "os": "alpine"}, 400, "invalid_name"),
            ({"name": "x", "os": "alpine"}, 400, "invalid_name"),
            ({"name": "ok_name", "os": "windows"}, 400, "unsupported_os"),
        ]
        with self.panel(fake):
            for body, code, error in cases:
                status, _, payload = self.request(
                    "POST", "/api/instances", body, headers=self.authed()
                )
                self.assertEqual(status, code, body)
                self.assertEqual(json.loads(payload)["error"], error, body)
        self.assertFalse([call for call in fake.calls if call[1] == "run"])

    def test_create_applies_the_chosen_size(self):
        fake = FakeDocker()
        with self.panel(fake):
            status, _, body = self.request(
                "POST",
                "/api/instances",
                {"name": "guest-two", "os": "debian", "instance_type": "starter", "volume_gb": 16},
                headers=self.authed(),
            )
        payload = json.loads(body)
        self.assertEqual(status, 202, body)
        run = [call for call in fake.calls if call[1] == "run"][0]
        self.assertIn("--memory=1024m", run)
        self.assertIn("--cpus=1", run)
        self.assertIn("neoos.mem_mb=1024", run)
        self.assertIn("neoos.volume_gb=16", run)
        self.assertFalse(payload["clamped"])
        self.assertEqual(payload["applied"], {"cpu": 1.0, "memory_mb": 1024})
        self.assertEqual(payload["instance"]["spec"], "1 vCPU / 1GB RAM")
        self.assertEqual(payload["instance"]["storage"], "16GB 저장공간")
        self.assertEqual(payload["instance"]["instance_type"], "starter")

    def test_create_clamps_to_the_node_ceiling(self):
        fake = FakeDocker()
        with self.panel(fake):
            status, _, body = self.request(
                "POST",
                "/api/instances",
                {"name": "guest-big", "os": "alpine", "instance_type": "performance", "volume_gb": 64},
                headers=self.authed(),
            )
        payload = json.loads(body)
        self.assertEqual(status, 202, body)
        run = [call for call in fake.calls if call[1] == "run"][0]
        # 4 vCPU · 4GB 를 요청해도 노드 상한(2 vCPU · 2GB)을 넘지 않는다.
        self.assertIn("--memory=%dm" % int(podroid_vps_server.SAFE_MAX_MEMORY_MB), run)
        self.assertIn("--cpus=%s" % podroid_vps_server.cpu_label(podroid_vps_server.SAFE_MAX_CPU), run)
        self.assertTrue(payload["clamped"])
        self.assertEqual(payload["requested"]["cpu"], 4.0)
        self.assertLessEqual(payload["applied"]["memory_mb"], podroid_vps_server.SAFE_MAX_MEMORY_MB)

    def test_create_rejects_an_unknown_instance_type(self):
        fake = FakeDocker()
        with self.panel(fake):
            status, _, body = self.request(
                "POST",
                "/api/instances",
                {"name": "guest-two", "os": "alpine", "instance_type": "huge"},
                headers=self.authed(),
            )
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["error"], "unsupported_instance_type")
        self.assertFalse([call for call in fake.calls if call[1] == "run"])

    # -- lifecycle ----------------------------------------------------------
    def test_start_stop_reboot_on_a_guest(self):
        fake = FakeDocker([row()])
        with self.panel(fake):
            for action, verb in (("start", "start"), ("stop", "stop"), ("reboot", "restart")):
                status, _, body = self.request(
                    "POST", "/api/instances/aaaabbbbcccc/%s" % action, {}, headers=self.authed()
                )
                self.assertEqual(status, 202, action)
                self.assertEqual(json.loads(body)["action"], action)
        verbs = [call[1] for call in fake.calls]
        self.assertEqual(verbs, ["ps", "start", "ps", "stop", "ps", "restart"])

    def test_unmanaged_and_prefix_containers_cannot_be_stopped(self):
        fake = FakeDocker([row(name="box", labels=""), row(name="user-vps-7", labels="neoos.managed=guest")])
        with self.panel(fake):
            for name in ("box", "user-vps-7"):
                status, _, body = self.request(
                    "POST", "/api/instances/%s/stop" % name, {}, headers=self.authed()
                )
                self.assertEqual(status, 403, name)
                self.assertEqual(json.loads(body)["error"], "protected_container")
        self.assertFalse([call for call in fake.calls if call[1] == "stop"])

    def test_unmanaged_and_prefix_containers_cannot_be_started_or_rebooted(self):
        # Regression: the protection check used to run only for stop, so
        # start/restart could bounce the control plane through the panel.
        fake = FakeDocker([row(name="box", labels=""), row(name="user-vps-7", labels="neoos.managed=guest")])
        with self.panel(fake):
            for name in ("box", "user-vps-7"):
                for action in ("start", "reboot"):
                    status, _, body = self.request(
                        "POST", "/api/instances/%s/%s" % (name, action), {}, headers=self.authed()
                    )
                    self.assertEqual(status, 403, (name, action))
                    self.assertEqual(json.loads(body)["error"], "protected_container")
        self.assertFalse([call for call in fake.calls if call[1] in {"start", "restart"}])

    def test_delete_refuses_protected_and_removes_guests(self):
        fake = FakeDocker(
            [
                row(name="box", labels="neoos.managed=guest"),      # protected by name
                row(cid="111122223333", name="legacy", labels=""),   # not ours
                row(cid="444455556666", name="guest-two"),
            ]
        )
        with self.panel(fake):
            for name in ("box", "legacy"):
                status, _, body = self.request("DELETE", "/api/instances/%s" % name, headers=AUTH)
                self.assertEqual(status, 403, name)
                self.assertEqual(json.loads(body)["error"], "protected_container")
            status, _, _ = self.request("DELETE", "/api/instances/guest-two", headers=AUTH)
            self.assertEqual(status, 202)
        self.assertIn(["docker", "rm", "-f", "guest-two"], fake.calls)

    def test_unknown_actions_and_paths_are_blocked(self):
        fake = FakeDocker([row()])
        with self.panel(fake):
            for path, code in (
                ("/api/instances/aaaabbbbcccc/kill", 404),
                ("/api/instances/aaaabbbbcccc", 405),
                ("/nope", 404),
            ):
                status, _, body = self.request("POST", path, {}, headers=self.authed())
                self.assertEqual(status, code, path)
                if code == 404:
                    self.assertEqual(json.loads(body)["error"], "not_found")
            status, _, _ = self.request("PUT", "/api/instances/aaaabbbbcccc/stop", headers=self.authed())
            self.assertEqual(status, 405)
        self.assertFalse([call for call in fake.calls if call[1] in {"kill", "restart"}])

    # -- web terminal -------------------------------------------------------
    def test_exec_returns_output_and_exit_code(self):
        fake = FakeDocker([row()], exec_code=0, exec_out="Linux podroid\n", exec_err="")
        with self.panel(fake):
            status, _, body = self.request(
                "POST", "/api/instances/aaaabbbbcccc/exec", {"cmd": "uname -a"}, headers=self.authed()
            )
        payload = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual(payload["stdout"], "Linux podroid\n")
        self.assertEqual(payload["exit_code"], 0)
        self.assertEqual(payload["stderr"], "")
        exec_call = [call for call in fake.calls if call[1] == "exec"][0]
        self.assertEqual(exec_call, ["docker", "exec", "-i", "guest-one", "sh"])

    def test_exec_reports_a_non_zero_exit(self):
        error = subprocess.CalledProcessError(127, "docker", output="", stderr="sh: nope: not found\n")
        fake = FakeDocker([row()], exec_error=error)
        with self.panel(fake):
            status, _, body = self.request(
                "POST", "/api/instances/aaaabbbbcccc/exec", {"cmd": "nope"}, headers=self.authed()
            )
        payload = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual(payload["exit_code"], 127)
        self.assertIn("not found", payload["stdout"])  # persistent shell merges stderr
        self.assertEqual(payload["stderr"], "")

    def test_exec_timeout_is_a_504(self):
        error = subprocess.TimeoutExpired("docker", 10, output="partial\n")
        fake = FakeDocker([row()], exec_error=error)
        with self.panel(fake):
            status, _, body = self.request(
                "POST", "/api/instances/aaaabbbbcccc/exec", {"cmd": "sleep 60"}, headers=self.authed()
            )
        payload = json.loads(body)
        self.assertEqual(status, 504)
        self.assertEqual(payload["error"], "exec_timeout")
        self.assertEqual(payload["stdout"], "partial\n")

    def test_exec_output_is_capped(self):
        fake = FakeDocker([row()], exec_out="x" * 20000)
        with self.panel(fake):
            status, _, body = self.request(
                "POST", "/api/instances/aaaabbbbcccc/exec", {"cmd": "cat big"}, headers=self.authed()
            )
        payload = json.loads(body)
        self.assertEqual(status, 200)
        self.assertTrue(payload["truncated"])
        self.assertLessEqual(len(payload["stdout"]), 8192 + 40)

    def test_exec_rejects_empty_or_stopped(self):
        fake = FakeDocker([row(state="exited")])
        with self.panel(fake):
            status, _, body = self.request(
                "POST", "/api/instances/aaaabbbbcccc/exec", {"cmd": "   "}, headers=self.authed()
            )
            self.assertEqual(status, 400)
            self.assertEqual(json.loads(body)["error"], "invalid_command")
            status, _, body = self.request(
                "POST", "/api/instances/aaaabbbbcccc/exec", {"cmd": "ls"}, headers=self.authed()
            )
        self.assertEqual(status, 409)
        self.assertEqual(json.loads(body)["error"], "container_not_running")

    def test_exec_needs_the_token(self):
        fake = FakeDocker([row()])
        with self.panel(fake):
            status, _, _ = self.request("POST", "/api/instances/aaaabbbbcccc/exec", {"cmd": "ls"})
        self.assertEqual(status, 401)
        self.assertFalse([call for call in fake.calls if call[1] == "exec"])

    def test_exec_refuses_a_non_guest_container(self):
        # The terminal is guest-only: the control plane ("box", no guest
        # label) must stay unreachable even with a valid token.
        fake = FakeDocker([row(cid="ddddeeeeffff", name="box", ports="", labels="")])
        with self.panel(fake):
            status, _, body = self.request(
                "POST", "/api/instances/box/exec", {"cmd": "ls"}, headers=self.authed()
            )
        payload = json.loads(body)
        self.assertEqual(status, 403)
        self.assertEqual(payload["error"], "protected_container")
        self.assertFalse([call for call in fake.calls if call[1] == "exec"])

    # -- TTL ----------------------------------------------------------------
    def test_cleanup_removes_only_expired_guests(self):
        now = 1_000_000
        fake = FakeDocker(
            [
                row(cid="expired00001", name="old-guest", labels="neoos.managed=guest,neoos.expires_at=999990"),
                row(cid="fresh0000001", name="new-guest", labels="neoos.managed=guest,neoos.expires_at=1000600"),
                row(cid="legacy000001", name="legacy", labels=""),
                row(cid="box000000001", name="box", labels="neoos.managed=guest,neoos.expires_at=1"),
                row(cid="prefix000001", name="user-vps-2", labels="neoos.managed=guest,neoos.expires_at=1"),
            ]
        )
        with self.panel(fake):
            removed = podroid_vps_server.cleanup_expired_containers(now=now)
        self.assertEqual(removed, ["old-guest"])
        removals = [call for call in fake.calls if call[1] == "rm"]
        self.assertEqual(removals, [["docker", "rm", "-f", "old-guest"]])

    def test_cleanup_survives_a_docker_failure(self):
        fake = FakeDocker()
        fake.fail_on = {"ps"}
        with self.panel(fake):
            self.assertEqual(podroid_vps_server.cleanup_expired_containers(now=time.time()), [])

    def test_listing_reports_ttl_left(self):
        now = int(time.time())
        fake = FakeDocker([row(labels="neoos.managed=guest,neoos.expires_at=%d" % (now + 600))])
        with self.panel(fake):
            status, _, body = self.request(headers=AUTH)
        instance = json.loads(body)["instances"][0]
        self.assertEqual(status, 200)
        self.assertEqual(instance["managed"], "guest")
        self.assertGreater(instance["ttl_seconds"], 500)
        self.assertLessEqual(instance["ttl_seconds"], 600)

    # -- CORS ---------------------------------------------------------------
    def test_cors_echoes_vercel_and_local_origins_only(self):
        fake = FakeDocker([row()])
        with self.panel(fake):
            for origin in ("https://neoos-2.vercel.app", "http://localhost:3000", "http://127.0.0.1:5500"):
                status, headers, _ = self.request(headers=dict(AUTH, Origin=origin))
                self.assertEqual(status, 200, origin)
                self.assertEqual(headers.get("Access-Control-Allow-Origin"), origin)
                self.assertEqual(headers.get("Vary"), "Origin")
            status, headers, _ = self.request(headers=dict(AUTH, Origin="https://evil.example"))
            self.assertEqual(status, 200)
            self.assertNotIn("Access-Control-Allow-Origin", headers)
            status, headers, _ = self.request("OPTIONS", headers={"Origin": "https://evil.example"})
            self.assertEqual(status, 403)
            self.assertNotIn("Access-Control-Allow-Origin", headers)
            status, headers, _ = self.request("OPTIONS", headers={"Origin": "http://localhost:8080"})
            self.assertEqual(status, 204)
            self.assertEqual(headers.get("Access-Control-Allow-Origin"), "http://localhost:8080")

    # -- bulk cleanup -------------------------------------------------------
    def test_cleanup_endpoint_removes_only_expired_guests(self):
        now = int(time.time())
        fake = FakeDocker(
            [
                row(cid="expired00001", name="old-guest", labels="neoos.managed=guest,neoos.expires_at=%d" % (now - 60)),
                row(cid="fresh0000001", name="new-guest", labels="neoos.managed=guest,neoos.expires_at=%d" % (now + 600)),
                row(cid="box000000001", name="box", labels="neoos.managed=guest,neoos.expires_at=%d" % (now - 60)),
                row(cid="legacy000001", name="legacy", labels=""),
            ]
        )
        with self.panel(fake):
            status, _, body = self.request("POST", "/api/instances/cleanup", {}, headers=self.authed())
        payload = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual(payload["removed"], ["old-guest"])
        self.assertEqual(payload["count"], 1)
        self.assertNotIn("box", payload["removed"])
        # 보호된 이름은 지웠다고 보고하지 않는다(정리 목록에서도 빠진다).
        removals = [call for call in fake.calls if call[1] == "rm"]
        self.assertEqual(removals, [["docker", "rm", "-f", "old-guest"]])

    def test_cleanup_needs_the_token(self):
        fake = FakeDocker([row()])
        with self.panel(fake):
            status, _, _ = self.request("POST", "/api/instances/cleanup", {})
        self.assertEqual(status, 401)
        self.assertEqual(fake.calls, [])

    # -- extend (hosting management) ---------------------------------------
    def ttl_store(self):
        """A private override file per test, so extensions never leak."""
        directory = tempfile.mkdtemp(prefix="neoos-ttl-")
        path = os.path.join(directory, "overrides.json")
        self.addCleanup(shutil.rmtree, directory, True)
        patcher = mock.patch.dict(os.environ, {"NEOOS_TTL_STORE": path})
        patcher.start()
        self.addCleanup(patcher.stop)
        return path

    def extend(self, ref="guest-one", body=None):
        return self.request(
            "POST", "/api/instances/%s/extend" % ref, {"ttl_seconds": 1800} if body is None else body, headers=AUTH
        )

    def test_extend_pushes_the_guest_deadline(self):
        self.ttl_store()
        now = int(time.time())
        fake = FakeDocker([row(labels="neoos.managed=guest,neoos.expires_at=%d" % (now + 600))])
        with self.panel(fake):
            status, _, body = self.extend()
            payload = json.loads(body)
            self.assertEqual(status, 200)
            self.assertEqual(payload["action"], "extend")
            self.assertEqual(payload["id"], "guest-one")
            self.assertGreaterEqual(payload["ttl_seconds"], 2390)
            self.assertLessEqual(payload["ttl_seconds"], 2410)
            status, _, listed = self.request(headers=AUTH)
        instance = json.loads(listed)["instances"][0]
        self.assertGreater(instance["ttl_seconds"], 2300)
        self.assertFalse([call for call in fake.calls if call[1] in {"stop", "restart", "rm", "run"}])

    def test_extend_after_expiry_starts_from_now(self):
        self.ttl_store()
        now = int(time.time())
        fake = FakeDocker([row(labels="neoos.managed=guest,neoos.expires_at=%d" % (now - 500))])
        with self.panel(fake):
            status, _, body = self.extend()
        payload = json.loads(body)
        self.assertEqual(status, 200)
        self.assertGreater(payload["ttl_seconds"], 1700)
        self.assertLessEqual(payload["ttl_seconds"], 1800)

    def test_extend_is_capped_by_the_max_ttl(self):
        self.ttl_store()
        fake = FakeDocker([row(labels="neoos.managed=guest,neoos.expires_at=%d" % (int(time.time()) + 7000))])
        with self.panel(fake):
            status, _, body = self.request(
                "POST", "/api/instances/guest-one/extend", {"ttl_seconds": podroid_vps_server.MAX_TTL_SECONDS}, headers=AUTH
            )
        payload = json.loads(body)
        self.assertEqual(status, 200)
        self.assertLessEqual(payload["ttl_seconds"], podroid_vps_server.MAX_TTL_SECONDS)
        self.assertGreater(payload["ttl_seconds"], podroid_vps_server.MAX_TTL_SECONDS - 30)

    def test_extend_refuses_protected_and_unmanaged_containers(self):
        self.ttl_store()
        fake = FakeDocker(
            [
                row(name="box", labels="neoos.managed=guest,neoos.expires_at=2000000000"),
                row(cid="111122223333", name="legacy", labels=""),
                row(cid="444455556666", name="user-vps-2"),
            ]
        )
        with self.panel(fake):
            for name in ("box", "legacy", "user-vps-2"):
                status, _, body = self.extend(name)
                self.assertEqual(status, 403, name)
                self.assertEqual(json.loads(body)["error"], "protected_container")

    def test_extend_rejects_bad_values_and_unknown_containers(self):
        self.ttl_store()
        fake = FakeDocker([row()])
        with self.panel(fake):
            for body in ({"ttl_seconds": 10}, {"ttl_seconds": "abc"}, {"ttl_seconds": 999999}):
                status, _, payload = self.extend(body=body)
                self.assertEqual(status, 400, body)
                self.assertEqual(json.loads(payload)["error"], "invalid_ttl_seconds")
            status, _, payload = self.extend("nosuchcontainer")
            self.assertEqual(status, 404)
            self.assertEqual(json.loads(payload)["error"], "container_not_found")

    def test_extend_needs_the_token(self):
        self.ttl_store()
        fake = FakeDocker([row()])
        with self.panel(fake):
            status, _, _ = self.request(
                "POST", "/api/instances/guest-one/extend", {"ttl_seconds": 1800}, headers={"Content-Type": "application/json"}
            )
        self.assertEqual(status, 401)
        self.assertEqual(fake.calls, [])

    def test_extend_does_not_keep_a_removed_container(self):
        self.ttl_store()
        fake = FakeDocker([row(labels="neoos.managed=guest,neoos.expires_at=2000000000")])
        with self.panel(fake):
            self.extend()
            self.assertEqual(podroid_vps_server.load_ttl_overrides(), {"aaaabbbbcccc": mock.ANY})
            status, _, _ = self.request("DELETE", "/api/instances/guest-one", headers=AUTH)
            self.assertEqual(status, 202)
        self.assertEqual(podroid_vps_server.load_ttl_overrides(), {})

    # -- source guardrails --------------------------------------------------
    def test_source_never_uses_a_shell(self):
        source = Path(podroid_vps_server.__file__).read_text(encoding="utf-8")
        self.assertNotIn("shell=True", source)
        self.assertNotIn("os.system", source)
        self.assertNotIn("eval(", source)
        self.assertIsNone(re.search(r"/api/instances/.*\$\{", source))
        self.assertIn("--cap-drop=ALL", source)
        self.assertIn("no-new-privileges", source)
        self.assertIn("capacity_full", source)
        self.assertIn("neoos.managed=guest", source)


if __name__ == "__main__":
    unittest.main()

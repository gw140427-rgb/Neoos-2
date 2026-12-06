"""자동 연결 검사: 토큰 자동 생성·재사용, cloudflared 터널, 연결 안내, Vercel 동기화.

`python3 podroid_vps_server.py` 하나로 사이트에 붙는 흐름을 외부 의존성 없이 본다.
실제 cloudflared 대신 같은 방식으로 로그를 내는 가짜 실행 파일을 쓴다.
"""
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import podroid_vps_server as panel


def write_script(directory: Path, name: str, body: str) -> Path:
    path = directory / name
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


class TokenTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, ".neoos_api_token")

    def test_a_new_token_is_generated_saved_and_reused(self):
        token, source = panel.load_or_create_token(self.path, environ={})
        self.assertEqual(source, "new")
        self.assertGreaterEqual(len(token), 32)
        self.assertTrue(os.path.exists(self.path))
        mode = stat.S_IMODE(os.stat(self.path).st_mode)
        self.assertEqual(mode, 0o600)
        self.assertEqual(Path(self.path).read_text(encoding="utf-8").strip(), token)

        again, source_again = panel.load_or_create_token(self.path, environ={})
        self.assertEqual(source_again, "file")
        self.assertEqual(again, token)

    def test_the_environment_value_wins_and_creates_no_file(self):
        token, source = panel.load_or_create_token(self.path, environ={"NEOOS_API_TOKEN": "env-token"})
        self.assertEqual((token, source), ("env-token", "env"))
        self.assertFalse(os.path.exists(self.path))

    def test_an_existing_file_is_tightened_to_600(self):
        Path(self.path).write_text("saved-token-value\n", encoding="utf-8")
        os.chmod(self.path, 0o644)
        token, source = panel.load_or_create_token(self.path, environ={})
        self.assertEqual((token, source), ("saved-token-value", "file"))
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_a_read_only_directory_falls_back_to_a_memory_token(self):
        locked = Path(self.tmp.name) / "locked"
        locked.mkdir()
        target = locked / ".neoos_api_token"
        os.chmod(locked, 0o500)
        self.addCleanup(os.chmod, locked, 0o700)
        token, source = panel.load_or_create_token(str(target), environ={})
        self.assertEqual(source, "memory")
        self.assertGreaterEqual(len(token), 32)
        self.assertFalse(target.exists())


class ConnectionInfoTests(unittest.TestCase):
    def test_public_tunnel_block_has_every_value_to_copy(self):
        lines = panel.connection_lines(
            "tok-123", 8000, "https://calm-river-abc.trycloudflare.com", token_source="new"
        )
        text = "\n".join(lines)
        self.assertIn("https://calm-river-abc.trycloudflare.com", text)
        self.assertIn("tok-123", text)
        self.assertIn("NEOOS_BACKEND_URL=https://calm-river-abc.trycloudflare.com", text)
        self.assertIn("NEOOS_API_TOKEN=tok-123", text)
        self.assertIn("내 서버 주소: https://calm-river-abc.trycloudflare.com", text)
        self.assertIn("Redeploy", text)
        self.assertIn(panel.TOKEN_FILE, text)

    def test_without_a_tunnel_it_offers_the_local_address_and_the_install_hint(self):
        lines = panel.connection_lines("tok-123", 8000, "", token_source="file",
                                       tunnel_reason="cloudflared_not_installed")
        text = "\n".join(lines)
        self.assertIn("http://127.0.0.1:8000", text)
        self.assertNotIn("Vercel → Settings", text)
        self.assertIn("pkg install cloudflared", text)
        self.assertIn("cloudflared-linux-arm64", text)

    def test_print_only_shows_the_token_and_saves_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, ".neoos_api_token")
            out = io.StringIO()
            with mock.patch.object(panel, "TOKEN_FILE", target), \
                    mock.patch.dict(os.environ, {"NEOOS_API_TOKEN": ""}, clear=False), \
                    redirect_stdout(out), redirect_stderr(io.StringIO()):
                code = panel.main(["--print-only"])
            self.assertEqual(code, 0)
            text = out.getvalue()
            saved = Path(target).read_text(encoding="utf-8").strip()
            self.assertIn(saved, text)
            self.assertIn("백엔드 URL", text)
            self.assertIn("접속 토큰", text)


class TunnelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def test_the_quick_tunnel_url_is_read_and_the_process_is_stopped(self):
        script = write_script(
            self.dir,
            "cloudflared-ok",
            "#!/bin/sh\n"
            "echo 'INF Requesting new quick Tunnel on trycloudflare.com...' >&2\n"
            "echo 'INF |  https://quiet-lake-1234.trycloudflare.com  |' >&2\n"
            "sleep 30\n",
        )
        process, url, reason = panel.start_quick_tunnel(8123, binary=str(script), timeout=5)
        self.assertEqual(reason, "ok")
        self.assertEqual(url, "https://quiet-lake-1234.trycloudflare.com")
        self.assertIsNotNone(process)
        self.assertIsNone(process.poll())
        panel.stop_process(process)
        self.assertIsNotNone(process.poll())
        panel.stop_process(process)  # 두 번 불러도 조용히 끝난다

    def test_a_silent_tunnel_times_out_and_leaves_no_process(self):
        script = write_script(self.dir, "cloudflared-silent", "#!/bin/sh\nexec sleep 30\n")
        process, url, reason = panel.start_quick_tunnel(8124, binary=str(script), timeout=0.5)
        self.assertEqual((process, url, reason), (None, "", "tunnel_timeout"))

    def test_a_missing_binary_is_reported_not_raised(self):
        process, url, reason = panel.start_quick_tunnel(8125, binary=str(self.dir / "nope"), timeout=0.5)
        self.assertIsNone(process)
        self.assertEqual(url, "")
        self.assertTrue(reason.startswith("tunnel_failed:"), reason)

    def test_cloudflared_is_found_next_to_the_server_or_on_path(self):
        binary = write_script(self.dir, "cloudflared", "#!/bin/sh\nexit 0\n")
        with mock.patch.object(panel, "BASE_DIR", str(self.dir)), \
                mock.patch.object(panel.shutil, "which", lambda name: None):
            self.assertEqual(panel.cloudflared_binary(), str(binary))


class VercelSyncTests(unittest.TestCase):
    def test_nothing_happens_without_a_token_and_project(self):
        with mock.patch.object(panel, "vercel_request") as request, \
                mock.patch.dict(os.environ, {"VERCEL_TOKEN": "", "VERCEL_PROJECT_ID": ""}, clear=False):
            self.assertEqual(panel.sync_vercel_env("https://x.trycloudflare.com", "tok"), [])
        request.assert_not_called()

    def test_both_variables_are_upserted(self):
        calls = []

        def fake_request(method, path, payload=None, token="", team_id="", timeout=10.0):
            calls.append((method, path, payload, token, team_id))
            return 200, {}

        with mock.patch.object(panel, "vercel_request", fake_request), \
                mock.patch.dict(os.environ, {}, clear=False):
            results = panel.sync_vercel_env(
                "https://x.trycloudflare.com", "tok", project_id="prj_1", vercel_token="vc"
            )
        self.assertEqual([r["ok"] for r in results], [True, True])
        self.assertEqual([r["key"] for r in results], ["NEOOS_BACKEND_URL", "NEOOS_API_TOKEN"])
        self.assertIn("upsert=true", calls[0][1])
        self.assertEqual(calls[0][2]["target"], ["production", "preview", "development"])
        self.assertEqual(calls[0][2]["value"], "https://x.trycloudflare.com")
        self.assertEqual(calls[1][2]["value"], "tok")
        self.assertEqual(calls[0][3], "vc")

    def test_a_failure_is_returned_as_data(self):
        def fake_request(*args, **kwargs):
            raise OSError("no network")

        with mock.patch.object(panel, "vercel_request", fake_request):
            results = panel.sync_vercel_env(
                "https://x.trycloudflare.com", "tok", project_id="prj_1", vercel_token="vc"
            )
        self.assertEqual([r["ok"] for r in results], [False, False])
        self.assertEqual(results[0]["error"], "OSError")


class CliTests(unittest.TestCase):
    def test_flags_default_to_auto_with_a_tunnel(self):
        args = panel.parse_args([])
        self.assertFalse(args.no_tunnel)
        self.assertFalse(args.print_only)
        self.assertTrue(panel.parse_args(["--no-tunnel"]).no_tunnel)
        self.assertTrue(panel.parse_args(["--auto"]).auto)


if __name__ == "__main__":
    unittest.main()

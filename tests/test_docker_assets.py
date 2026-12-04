"""Static checks for the Docker packaging: image, entrypoint, compose, docs."""

import importlib.util
import os
import re
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")
ENTRYPOINT = (ROOT / "docker/entrypoint.sh").read_text(encoding="utf-8")
COMPOSE = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
IGNORE = (ROOT / ".dockerignore").read_text(encoding="utf-8")
ENV_EXAMPLE = (ROOT / ".env.example").read_text(encoding="utf-8")

spec = importlib.util.spec_from_file_location("neoos_healthcheck", ROOT / "docker/healthcheck.py")
healthcheck = importlib.util.module_from_spec(spec)
spec.loader.exec_module(healthcheck)


class DockerfileTests(unittest.TestCase):
    def test_one_image_serves_both_platform_ports(self):
        self.assertIn("ENV", DOCKERFILE)
        self.assertRegex(DOCKERFILE, r"PORT=8000")
        self.assertRegex(DOCKERFILE, r"EXPOSE 8000 7860")

    def test_runs_as_the_hugging_face_uid(self):
        self.assertIn("UID 1000", DOCKERFILE)
        self.assertIn("--uid 1000", DOCKERFILE)
        self.assertIn("USER 1000:1000", DOCKERFILE)

    def test_bundles_the_docker_cli_but_not_the_daemon(self):
        self.assertIn("download.docker.com/linux/static/stable", DOCKERFILE)
        self.assertIn('getmember' if "getmember" in DOCKERFILE else 'extractfile("docker/docker")', DOCKERFILE)
        self.assertNotIn("dockerd", DOCKERFILE)
        self.assertIn("TARGETARCH", DOCKERFILE)

    def test_entrypoint_and_healthcheck_are_the_runtime(self):
        self.assertIn('ENTRYPOINT ["/app/docker/entrypoint.sh"]', DOCKERFILE)
        self.assertIn('CMD ["python3", "/app/docker/healthcheck.py"]', DOCKERFILE)
        self.assertTrue((ROOT / "docker/entrypoint.sh").stat().st_mode & 0o100)

    def test_python_dependencies_come_from_requirements(self):
        self.assertIn("pip install --no-cache-dir -r requirements.txt", DOCKERFILE)


class EntrypointTests(unittest.TestCase):
    def test_port_defaults_by_host(self):
        self.assertIn("SPACE_ID", ENTRYPOINT)
        self.assertRegex(ENTRYPOINT, r"PORT=7860")
        self.assertRegex(ENTRYPOINT, r"PORT=8000")

    def test_every_service_has_a_branch(self):
        for service in ("podroid", "status", "mcp", "ai"):
            self.assertRegex(ENTRYPOINT, r"\n\s+%s\)" % service)
        self.assertIn("podroid_vps_server.py", ENTRYPOINT)
        self.assertIn("vps_server.py", ENTRYPOINT)
        self.assertIn("neoos_mcp.py", ENTRYPOINT)
        self.assertIn("neo_ai_server.py", ENTRYPOINT)

    def test_signals_reach_the_server(self):
        self.assertNotIn("python3 -u \"$APP_DIR/podroid_vps_server.py\" &", ENTRYPOINT)
        self.assertEqual(ENTRYPOINT.count("exec python3"), 4)

    def test_a_missing_docker_socket_is_reported_not_ignored(self):
        self.assertIn("/var/run/docker.sock", ENTRYPOINT)

    def test_the_ai_service_passes_the_single_port(self):
        self.assertIn('export NEO_PORT="$PORT"', ENTRYPOINT)


class HealthcheckTests(unittest.TestCase):
    def ports(self, **env):
        with mock.patch.dict(os.environ, env, clear=True):
            return list(healthcheck.candidate_ports())

    def test_explicit_port_wins(self):
        self.assertEqual(self.ports(PORT="8091", SPACE_ID="x/y"), [8091])

    def test_space_defaults_to_7860_then_8000(self):
        self.assertEqual(self.ports(SPACE_ID="x/y"), [7860, 8000])

    def test_plain_host_defaults_to_8000(self):
        self.assertEqual(self.ports(), [8000])


class ComposeTests(unittest.TestCase):
    def test_panel_uses_host_docker_and_host_networking(self):
        self.assertIn("NEOOS_SERVICE: podroid", COMPOSE)
        self.assertIn("/var/run/docker.sock:/var/run/docker.sock", COMPOSE)
        self.assertIn("network_mode: host", COMPOSE)
        self.assertIn("group_add:", COMPOSE)
        self.assertIn("DOCKER_GID", COMPOSE)

    def test_ai_and_mcp_are_optional_profiles(self):
        self.assertIn('profiles: ["ai"]', COMPOSE)
        self.assertIn('profiles: ["mcp"]', COMPOSE)
        self.assertIn("NEOOS_SERVICE: ai", COMPOSE)
        self.assertIn("NEOOS_SERVICE: mcp", COMPOSE)

    def test_secrets_are_required_not_defaulted(self):
        self.assertIn("NEOOS_API_TOKEN:?", COMPOSE.replace(" ", ""))
        self.assertIn("NEOOS_MCP_TOKEN:?", COMPOSE.replace(" ", ""))

    def test_every_compose_variable_is_documented(self):
        referenced = set(re.findall(r"\$\{([A-Z_0-9]+)", COMPOSE))
        documented = set(re.findall(r"^([A-Z_0-9]+)=", ENV_EXAMPLE, re.M))
        self.assertEqual(referenced - documented, set())


class ImageContentTests(unittest.TestCase):
    def test_secrets_and_repo_metadata_stay_out_of_the_image(self):
        for entry in (".git", ".env", ".env.*", "tests/", "archive/"):
            self.assertIn(entry, IGNORE.split())

    def test_the_backend_modules_are_included(self):
        ignored = set(IGNORE.split())
        for module in (
            "podroid_vps_server.py",
            "vps_server.py",
            "neoos_mcp.py",
            "neoos_store.py",
            "neo_ai_server.py",
            "requirements.txt",
            "docker",
        ):
            self.assertNotIn(module, ignored)


class DocsTests(unittest.TestCase):
    def test_deployment_docs_exist(self):
        for path in ("docs/deploy/docker.md", "docs/deploy/hf-space-readme.md"):
            self.assertTrue((ROOT / path).is_file(), path)

    def test_space_metadata_is_documented(self):
        space = (ROOT / "docs/deploy/hf-space-readme.md").read_text(encoding="utf-8")
        self.assertIn("sdk: docker", space)
        self.assertIn("app_port: 7860", space)

    def test_readme_points_at_the_docker_docs(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("## Docker", readme)
        self.assertIn("docs/deploy/docker.md", readme)


if __name__ == "__main__":
    unittest.main()

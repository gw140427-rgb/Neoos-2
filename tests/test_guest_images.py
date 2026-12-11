"""Guest images: the three Dockerfiles and the panel's per-image wiring.

The guest images are built on the phone, so their size is a feature: the
Ubuntu build used to pull in a whole dev stack and timed out the console's
create request. These tests pin what may (and may not) be installed, and that
each OS choice resolves to its own image and build context.
"""

import importlib.util
import os
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
UBUNTU_DOCKERFILE = (ROOT / "docker/guest/Dockerfile").read_text(encoding="utf-8")
ALPINE_DOCKERFILE = (ROOT / "docker/guest-alpine/Dockerfile").read_text(encoding="utf-8")
DEBIAN_DOCKERFILE = (ROOT / "docker/guest-debian/Dockerfile").read_text(encoding="utf-8")
UBUNTU_ENTRYPOINT = (ROOT / "docker/guest/entrypoint.sh").read_text(encoding="utf-8")
ALPINE_ENTRYPOINT = (ROOT / "docker/guest-alpine/entrypoint.sh").read_text(encoding="utf-8")
DEBIAN_ENTRYPOINT = (ROOT / "docker/guest-debian/entrypoint.sh").read_text(encoding="utf-8")


def load_server(**env):
    """Import a fresh copy of the panel module, optionally with env applied."""
    spec = importlib.util.spec_from_file_location("podroid_guest_images", ROOT / "podroid_vps_server.py")
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(os.environ, env):
        spec.loader.exec_module(module)
    return module


def packages(dockerfile: str) -> str:
    """The package-install part of a Dockerfile, without its comments."""
    lines = [line for line in dockerfile.splitlines() if not line.lstrip().startswith("#")]
    return "\n".join(lines)


class UbuntuGuestDockerfileTests(unittest.TestCase):
    def test_stays_on_the_console_advertised_base(self):
        self.assertIn("FROM ubuntu:26.04", packages(UBUNTU_DOCKERFILE))

    def test_keeps_only_the_packages_the_panel_needs(self):
        body = packages(UBUNTU_DOCKERFILE)
        for package in (
            "curl",
            "ca-certificates",
            "iproute2",
            "iputils-ping",
            "procps",
            "openssh-server",
        ):
            self.assertRegex(body, r"\n\s+%s\s*\\" % package, package)

    def test_drops_the_dev_stack_that_made_the_build_time_out(self):
        # These were the slow layers: Node.js, npm, Python 3 + pip/venv/pipx,
        # git and dnsutils. A guest can install what it needs itself.
        body = packages(UBUNTU_DOCKERFILE)
        for package in (
            "nodejs",
            "npm",
            "python3",
            "python3-pip",
            "python3-venv",
            "pipx",
            "git",
            "dnsutils",
        ):
            self.assertNotRegex(body, r"\n\s+%s\s*\\?" % package, package)

    def test_keeps_the_isolation_contract(self):
        body = packages(UBUNTU_DOCKERFILE)
        # SSH stays key-only on 2222 (sshd has to run with every capability
        # dropped, so it cannot bind a privileged port) and the panel's
        # entrypoint is still the image's entrypoint.
        self.assertIn("'Port 2222'", body)
        self.assertIn("'PasswordAuthentication no'", body)
        self.assertIn("'PermitRootLogin no'", body)
        self.assertIn("COPY entrypoint.sh /usr/local/bin/neoos-entrypoint.sh", body)
        self.assertIn('ENTRYPOINT ["/usr/local/bin/neoos-entrypoint.sh"]', body)
        self.assertIn('CMD ["sleep", "infinity"]', body)
        # The guest's root must stay contained by the panel, not by a USER line.
        self.assertNotIn("USER ", body)


class AlpineGuestDockerfileTests(unittest.TestCase):
    def test_is_alpine_based(self):
        self.assertRegex(packages(ALPINE_DOCKERFILE), r"FROM alpine:3\.\d+")

    def test_installs_only_the_minimum(self):
        body = packages(ALPINE_DOCKERFILE)
        self.assertIn("apk add --no-cache", body)
        for package in ("openssh-server", "bash", "curl", "ca-certificates", "iproute2"):
            self.assertRegex(body, r"\n\s+%s\s*\\?" % package, package)
        # `procps` does not exist in Alpine (checked against the v3.25 index);
        # ps/top/free come from BusyBox, and an apk install of it would have
        # failed the whole build on the phone.
        for package in ("python3", "git", "nodejs", "npm", "pip", "procps"):
            self.assertNotRegex(body, r"\n\s+%s\s*\\?" % package, package)

    def test_ships_the_same_ssh_and_entrypoint_contract(self):
        body = packages(ALPINE_DOCKERFILE)
        self.assertIn("'Port 2222'", body)
        self.assertIn("'PasswordAuthentication no'", body)
        self.assertIn("'PermitRootLogin no'", body)
        self.assertIn("COPY entrypoint.sh /usr/local/bin/neoos-entrypoint.sh", body)
        self.assertIn('ENTRYPOINT ["/usr/local/bin/neoos-entrypoint.sh"]', body)
        # sshd_config.d only works when sshd_config includes it; the image
        # makes sure of that instead of assuming a distro default.
        self.assertIn("sshd_config.d", body)

    def test_entrypoints_do_not_drift(self):
        # The Alpine and Debian contexts cannot COPY from docker/guest, so
        # the script is duplicated; this keeps the copies honest.
        self.assertEqual(UBUNTU_ENTRYPOINT, ALPINE_ENTRYPOINT)
        self.assertEqual(UBUNTU_ENTRYPOINT, DEBIAN_ENTRYPOINT)
        for dockerfile in (UBUNTU_DOCKERFILE, ALPINE_DOCKERFILE, DEBIAN_DOCKERFILE):
            self.assertIn("RUN chmod +x /usr/local/bin/neoos-entrypoint.sh", packages(dockerfile))

    def test_all_build_contexts_are_in_the_repo(self):
        for context in ("docker/guest", "docker/guest-alpine", "docker/guest-debian"):
            self.assertTrue((ROOT / context / "Dockerfile").is_file(), context)
            self.assertTrue((ROOT / context / "entrypoint.sh").is_file(), context)


class DebianGuestDockerfileTests(unittest.TestCase):
    def test_is_debian_slim_based(self):
        self.assertIn("FROM debian:trixie-slim", packages(DEBIAN_DOCKERFILE))

    def test_keeps_only_the_packages_the_panel_needs(self):
        body = packages(DEBIAN_DOCKERFILE)
        for package in (
            "bash",
            "curl",
            "ca-certificates",
            "iproute2",
            "iputils-ping",
            "procps",
            "openssh-server",
        ):
            self.assertRegex(body, r"\n\s+%s\s*\\" % package, package)

    def test_drops_the_dev_stack_that_made_the_build_time_out(self):
        # Same slow layers as the Ubuntu image: a guest installs what it
        # needs itself from the web terminal.
        body = packages(DEBIAN_DOCKERFILE)
        for package in (
            "nodejs",
            "npm",
            "python3",
            "python3-pip",
            "python3-venv",
            "pipx",
            "git",
            "dnsutils",
        ):
            self.assertNotRegex(body, r"\n\s+%s\s*\\?" % package, package)

    def test_keeps_the_isolation_contract(self):
        body = packages(DEBIAN_DOCKERFILE)
        # SSH stays key-only on 2222 (sshd has to run with every capability
        # dropped, so it cannot bind a privileged port) and the panel's
        # entrypoint is still the image's entrypoint.
        self.assertIn("'Port 2222'", body)
        self.assertIn("'PasswordAuthentication no'", body)
        self.assertIn("'PermitRootLogin no'", body)
        self.assertIn("COPY entrypoint.sh /usr/local/bin/neoos-entrypoint.sh", body)
        self.assertIn('ENTRYPOINT ["/usr/local/bin/neoos-entrypoint.sh"]', body)
        self.assertIn('CMD ["sleep", "infinity"]', body)
        # sshd_config.d only works when sshd_config includes it; the image
        # makes sure of that instead of assuming a distro default.
        self.assertIn("sshd_config.d", body)
        # The guest's root must stay contained by the panel, not by a USER line.
        self.assertNotIn("USER ", body)


class GuestImageMappingTests(unittest.TestCase):
    def test_each_os_choice_resolves_to_its_own_image(self):
        module = load_server()
        self.assertEqual(module.OS_IMAGES["alpine"], module.GUEST_ALPINE_IMAGE)
        self.assertEqual(module.OS_IMAGES["ubuntu"], module.GUEST_IMAGE)
        self.assertEqual(module.OS_IMAGES["debian"], module.GUEST_DEBIAN_IMAGE)
        self.assertNotEqual(module.GUEST_IMAGE, module.GUEST_ALPINE_IMAGE)
        self.assertNotEqual(module.GUEST_IMAGE, module.GUEST_DEBIAN_IMAGE)
        self.assertNotEqual(module.GUEST_ALPINE_IMAGE, module.GUEST_DEBIAN_IMAGE)
        self.assertTrue(module.GUEST_ALPINE_IMAGE.endswith(":latest"))
        self.assertTrue(module.GUEST_DEBIAN_IMAGE.endswith(":latest"))

    def test_each_image_builds_from_its_own_bundled_context(self):
        module = load_server()
        self.assertTrue(module.guest_build_context().endswith("docker/guest"))
        self.assertTrue(module.guest_build_context(module.GUEST_ALPINE_IMAGE).endswith("docker/guest-alpine"))
        self.assertTrue(module.guest_build_context(module.GUEST_DEBIAN_IMAGE).endswith("docker/guest-debian"))
        self.assertTrue(module.guest_build_context(module.GUEST_IMAGE).endswith("docker/guest"))

    def test_existing_image_overrides_still_work(self):
        module = load_server(NEOOS_GUEST_IMAGE="neoos-guest:phone")
        self.assertEqual(module.GUEST_IMAGE, "neoos-guest:phone")
        self.assertEqual(module.OS_IMAGES["ubuntu"], "neoos-guest:phone")
        self.assertEqual(module.OS_IMAGES["debian"], "neoos-guest-debian:latest")
        self.assertEqual(module.OS_IMAGES["alpine"], "neoos-guest-alpine:latest")

    def test_the_alpine_image_can_be_overridden_too(self):
        module = load_server(NEOOS_GUEST_ALPINE_IMAGE="tiny:test")
        self.assertEqual(module.OS_IMAGES["alpine"], "tiny:test")
        self.assertTrue(module.guest_build_context("tiny:test").endswith("docker/guest-alpine"))

    def test_the_debian_image_can_be_overridden_too(self):
        module = load_server(NEOOS_GUEST_DEBIAN_IMAGE="slim:test")
        self.assertEqual(module.OS_IMAGES["debian"], "slim:test")
        self.assertTrue(module.guest_build_context("slim:test").endswith("docker/guest-debian"))

    def test_context_overrides_are_per_image(self):
        module = load_server()
        with mock.patch.dict(
            os.environ,
            {
                "NEOOS_GUEST_CONTEXT": "/tmp/ubuntu-ctx",
                "NEOOS_GUEST_ALPINE_CONTEXT": "/tmp/alpine-ctx",
                "NEOOS_GUEST_DEBIAN_CONTEXT": "/tmp/debian-ctx",
            },
        ):
            self.assertEqual(module.guest_build_context(), "/tmp/ubuntu-ctx")
            self.assertEqual(module.guest_build_context(module.GUEST_ALPINE_IMAGE), "/tmp/alpine-ctx")
            self.assertEqual(module.guest_build_context(module.GUEST_DEBIAN_IMAGE), "/tmp/debian-ctx")

    def test_the_same_tag_does_not_get_two_build_contexts(self):
        module = load_server(NEOOS_GUEST_IMAGE="one-image:latest", NEOOS_GUEST_ALPINE_IMAGE="one-image:latest")
        self.assertEqual(
            module.GUEST_IMAGE_CONTEXTS,
            {"one-image:latest": "docker/guest", "neoos-guest-debian:latest": "docker/guest-debian"},
        )
        self.assertEqual(len(module._guest_images), 1)


if __name__ == "__main__":
    unittest.main()

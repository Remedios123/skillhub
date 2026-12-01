import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

DEPLOY = Path(__file__).resolve().parents[1]
BEGIN = b"# BEGIN GEEHY SKILLHUB"
END = b"# END GEEHY SKILLHUB"
sys.path.insert(0, str(DEPLOY))
import deployment


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def helper(self, *args):
        return subprocess.run(
            [sys.executable, str(DEPLOY / "deployment.py"), *map(str, args)],
            capture_output=True, check=False,
        )

    def test_route_can_be_reapplied_and_removed_without_touching_cas(self):
        original = self.root / "cas-browser.conf"
        original.write_bytes(b"location = /authorize { return 204; }\n")
        applied = self.helper("route-render", "apply", original, DEPLOY / "skillhub.nginx.conf")
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertEqual(applied.stdout.count(BEGIN), 1)
        self.assertIn(b"location = /authorize { return 204; }", applied.stdout)
        self.assertIn(b"location ^~ /skillhub/", applied.stdout)
        configured = self.root / "applied.conf"
        configured.write_bytes(applied.stdout)
        again = self.helper("route-render", "apply", configured, DEPLOY / "skillhub.nginx.conf")
        self.assertEqual(again.stdout, applied.stdout, again.stderr)
        removed = self.helper("route-render", "remove", configured, DEPLOY / "skillhub.nginx.conf")
        self.assertEqual(removed.stdout, original.read_bytes(), removed.stderr)

    def test_unmanaged_route_and_broken_markers_are_rejected(self):
        original = self.root / "cas-browser.conf"
        for content in (b"location ^~ /skillhub/ { return 204; }\n", BEGIN + b"\n"):
            with self.subTest(content=content):
                original.write_bytes(content)
                result = self.helper("route-render", "apply", original, DEPLOY / "skillhub.nginx.conf")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"Error:", result.stderr)
                self.assertEqual(original.read_bytes(), content)

    def test_nginx_route_probe_failure_restores_original_file_and_keeps_backup(self):
        original = b"location = /authorize { return 204; }\n"
        filename = self.root / "cas-browser.inc"
        filename.write_bytes(original)
        (self.root / "backups").mkdir()
        nginx = ("docker", "exec", "registry", "nginx")
        reloaded_contents = []

        def run(*arguments):
            if arguments[-1] == deployment.ROUTE_INCLUDE:
                return filename.read_bytes()
            if arguments[-2:] == ("-s", "reload"):
                reloaded_contents.append(filename.read_bytes())
            return b""

        with (patch.object(deployment, "gateway_mount", return_value=(nginx, "registry", filename)),
              patch.object(deployment, "capture", side_effect=run),
              patch.object(deployment, "gateway_status", return_value=[200, 401]),
              patch.object(deployment, "check_public", side_effect=ValueError("wrong callback"))):
            with self.assertRaisesRegex(ValueError, "wrong callback"):
                deployment.update_gateway("apply", self.root, (DEPLOY / "skillhub.nginx.conf").read_bytes(),
                                          "https://example.com/skillhub", "https://example.com/realms/test")
        self.assertEqual(filename.read_bytes(), original)
        self.assertEqual(len(reloaded_contents), 2)
        self.assertIn(BEGIN, reloaded_contents[0])
        self.assertEqual(reloaded_contents[1], original)
        self.assertEqual(next((self.root / "backups").iterdir()).read_bytes(), original)

    def test_installer_preserves_a_preexisting_release_and_refuses_zip_traversal(self):
        archive = self.root / "release.zip"
        with zipfile.ZipFile(archive, "w") as package:
            package.writestr("compose.release.yml", "services: {}\n")
            package.writestr("deploy/enterprise/linux/deploy.sh", "#!/bin/bash\n")
        release_dir = self.root / "releases" / "v0.2.28-geehy.1"
        first = self.helper("extract-release", archive, release_dir)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual((release_dir / "compose.release.yml").read_text(), "services: {}\n")
        second = self.helper("extract-release", archive, release_dir)
        self.assertEqual(second.returncode, 0, second.stderr)
        with zipfile.ZipFile(archive, "a") as package:
            package.writestr("../escape", "payload")
        rejected = self.helper("extract-release", archive, release_dir.with_name("other"))
        self.assertNotEqual(rejected.returncode, 0)
        self.assertFalse((release_dir.parent / "escape").exists())
        changed = self.helper("extract-release", archive, release_dir)
        self.assertNotEqual(changed.returncode, 0)

    def test_image_lock_rejects_missing_digests_revisions_and_wrong_platform(self):
        image = "ghcr.io/iflytek/skillhub-server:v0.2.28"
        digest = "sha256:" + "1" * 64
        revision = "b81af32f145c393c03051865031eae7bfbeaafa4"
        data = {"Id": digest, "Os": "linux", "Architecture": "amd64",
                "RepoDigests": ["ghcr.io/iflytek/skillhub-server@" + digest],
                "Config": {"Labels": {"org.opencontainers.image.revision": revision}}}
        metadata = self.root / "inspect.json"
        metadata.write_text(json.dumps([data]))
        result = self.helper("image-record", "server", image, metadata, revision)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["id"], digest)
        for changed in (
            dict(data, Architecture="arm64"),
            dict(data, RepoDigests=[]),
            dict(data, Config={"Labels": {"org.opencontainers.image.revision": "wrong"}}),
        ):
            metadata.write_text(json.dumps([changed]))
            result = self.helper("image-record", "server", image, metadata, revision)
            self.assertNotEqual(result.returncode, 0)

    def test_gateway_discovery_requires_exact_issuer_and_same_origin_endpoints(self):
        issuer = "https://mcpgateway.geehy.com/realms/mcp-gateway"
        discovery = self.root / "discovery.json"
        fields = ["authorization_endpoint", "token_endpoint", "jwks_uri", "userinfo_endpoint"]
        data = {key: issuer + "/protocol/openid-connect/" + key for key in fields}
        data["issuer"] = issuer
        discovery.write_text(json.dumps(data))
        result = self.helper("discovery", issuer, discovery)
        self.assertEqual(result.returncode, 0, result.stderr)
        data["token_endpoint"] = "http://keycloak:8080/realms/mcp-gateway/token"
        discovery.write_text(json.dumps(data))
        self.assertNotEqual(self.helper("discovery", issuer, discovery).returncode, 0)


if __name__ == "__main__":
    unittest.main()

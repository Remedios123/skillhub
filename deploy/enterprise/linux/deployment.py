"""Validation and file operations for the Geehy SkillHub deployment."""

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener
import zipfile


BEGIN = b"# BEGIN GEEHY SKILLHUB"
END = b"# END GEEHY SKILLHUB"
ROUTE_INCLUDE = "/etc/nginx/cas-browser.inc"
GATEWAY_NETWORK = "mcp-gateway_default"
IMAGE_KEYS = {
    "server": "SKILLHUB_SERVER_REF",
    "web": "SKILLHUB_WEB_REF",
    "scanner": "SKILLHUB_SCANNER_REF",
    "postgres": "POSTGRES_IMAGE",
    "redis": "REDIS_IMAGE",
}
DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
DEERFLOW_SERVER_IMAGE = "local/skillhub-server:v0.2.28-geehy.1-deerflow"
DEERFLOW_SERVER_BASE = "b81af32f145c393c03051865031eae7bfbeaafa4"
DEERFLOW_SERVER_LABEL = "com.geehy.skillhub.upstream-revision"


def read_env(path):
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        name, separator, value = line.partition("=")
        if not separator or not re.fullmatch(r"[A-Z][A-Z0-9_]*", name) or name in values:
            raise ValueError(f"Invalid or duplicate assignment in {path.name}")
        values[name] = value
    return values


def without_route(content):
    pattern = rb"(?m)^" + BEGIN + rb"\r?\n[\s\S]*?^" + END + rb"(?:\r?\n|$)"
    result, count = re.subn(pattern, b"", content)
    if count > 1 or BEGIN in result or END in result:
        raise ValueError("Gateway route markers are incomplete or duplicated")
    return result


def render_route(action, content, snippet):
    base = without_route(content)
    if action == "remove":
        return base
    if re.search(rb"(?m)^[ \t]*location\s+(?:(?:=|\^~)\s+)?/skillhub(?:/|\s|\{)", base):
        raise ValueError("Gateway already has an unmanaged /skillhub route")
    if not snippet.startswith(BEGIN + b"\n") or without_route(snippet):
        raise ValueError("Bundled Nginx route snippet is malformed")
    separator = b"" if not base or base.endswith(b"\n") else b"\n"
    return base + separator + snippet


def extract_release(archive, destination):
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    marker = "geehy-package.sha256"
    if destination.exists():
        if (destination / marker).is_file() and (destination / marker).read_text().strip() == digest:
            return
        raise ValueError("Release directory already exists with a different package")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".skillhub-", dir=destination.parent) as scratch:
        staging = Path(scratch) / "release"
        staging.mkdir()
        with zipfile.ZipFile(archive) as package:
            names = set()
            for item in package.infolist():
                path = PurePosixPath(item.filename)
                mode = item.external_attr >> 16
                if (not path.parts or path.is_absolute() or ".." in path.parts or "\\" in item.filename
                        or ":" in item.filename or ".git" in path.parts or str(path) == marker
                        or stat.S_ISLNK(mode) or str(path) in names):
                    raise ValueError("Unsafe or duplicate path in release ZIP")
                names.add(str(path))
                target = staging.joinpath(*path.parts)
                if item.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with package.open(item) as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output)
                target.chmod(0o755 if mode & 0o111 else 0o644)
        for required in ("compose.release.yml", "deploy/enterprise/linux/deploy.sh"):
            if not (staging / required).is_file():
                raise ValueError(f"Release ZIP is missing {required}")
        (staging / marker).write_text(digest + "\n", encoding="ascii")
        staging.rename(destination)


def image_record(role, reference, data, revision):
    image_id = data.get("Id", "")
    if data.get("Os") != "linux" or data.get("Architecture") != "amd64" or not DIGEST.fullmatch(image_id):
        raise ValueError(f"{role}: expected a linux/amd64 image with a valid image ID")
    repository = reference.rsplit(":", 1)[0]
    repo_digests = [
        value for value in data.get("RepoDigests", [])
        if value.startswith(repository + "@") and DIGEST.fullmatch(value.split("@", 1)[1])
    ]
    if not repo_digests:
        raise ValueError(f"{role}: no repository digest for the pinned image source")
    labels = data.get("Config", {}).get("Labels") or {}
    source_revision = labels.get("org.opencontainers.image.revision")
    if revision and source_revision and source_revision != revision:
        raise ValueError(f"{role}: OCI revision differs from the pinned upstream release")
    return {"role": role, "reference": reference, "id": image_id, "platform": "linux/amd64",
            "repo_digests": sorted(repo_digests), "revision": source_revision}


def capture(*args):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout


def verify_images(directory):
    images = read_env(directory / "images.env")
    records = [json.loads(line) for line in (directory / "images.jsonl").read_text().splitlines()]
    if len(records) != len(IMAGE_KEYS) or {item["role"] for item in records} != set(IMAGE_KEYS):
        raise ValueError("Expected one lock entry for each of the five release images")
    for item in records:
        reference = item["reference"]
        local_build = item["role"] == "server" and reference == DEERFLOW_SERVER_IMAGE
        if (images.get(IMAGE_KEYS[item["role"]]) != reference
                or not DIGEST.fullmatch(item["id"])
                or item["platform"] != "linux/amd64"
                or (not local_build and not item["repo_digests"])
                or (local_build and item.get("revision") != DEERFLOW_SERVER_BASE)):
            raise ValueError(f"{item['role']}: image lock and configuration differ")
        data = json.loads(capture("sudo", "docker", "image", "inspect", "--", reference))[0]
        if data["Id"] != item["id"] or (data["Os"], data["Architecture"]) != ("linux", "amd64"):
            raise ValueError(f"{item['role']}: local image differs from the verified image lock")
        if local_build and (data.get("Config", {}).get("Labels") or {}).get(DEERFLOW_SERVER_LABEL) != DEERFLOW_SERVER_BASE:
            raise ValueError("The offline DeerFlow server image does not match the approved SkillHub source base")
    print("Five local linux/amd64 images match the release lock.")


def check_compose(config, secrets_path, images_path, origin, issuer):
    secrets = read_env(secrets_path)
    secret = secrets.get("SKILLHUB_OIDC_CLIENT_SECRET", "")
    if not secret or secret == "REPLACE_WITH_KEYCLOAK_CLIENT_SECRET":
        raise ValueError("Set the SkillHub Keycloak client secret in the private secrets.env")
    for name in ("POSTGRES_PASSWORD", "SKILLHUB_DOWNLOAD_ANON_COOKIE_SECRET", "BOOTSTRAP_ADMIN_PASSWORD"):
        if len(secrets.get(name, "")) < 32:
            raise ValueError(f"Set a generated deployment secret for {name}")
    images = read_env(images_path / "images.env")
    services = config["services"]
    desired_images = {
        "server": "SKILLHUB_SERVER_REF", "storage-permissions": "SKILLHUB_SERVER_REF",
        "web": "SKILLHUB_WEB_REF", "skill-scanner": "SKILLHUB_SCANNER_REF",
        "postgres": "POSTGRES_IMAGE", "redis": "REDIS_IMAGE",
    }
    running_services = {name for name, service in services.items() if not service.get("profiles")}
    if running_services != set(desired_images):
        raise ValueError("The resolved stack must contain only the six expected services")
    for name, image_key in desired_images.items():
        service = services[name]
        if service.get("ports") or service.get("image") != images[image_key]:
            raise ValueError(f"{name}: unexpected host port or image")
        networks = service.get("networks") or {}
        if name == "web":
            aliases = (networks.get("gateway") or {}).get("aliases") or []
            if set(networks) != {"default", "gateway"} or "skillhub-web" not in aliases:
                raise ValueError("Web must use the private and gateway networks with the skillhub-web alias")
        elif set(networks) - {"default"}:
            raise ValueError(f"{name}: only the web service may join the gateway network")
    gateway = config["networks"]["gateway"]
    if gateway.get("name") != GATEWAY_NETWORK or not gateway.get("external"):
        raise ValueError("Wrong external Docker network")
    expected = {
        "server": {
            "SPRING_SECURITY_OAUTH2_CLIENT_PROVIDER_KEYCLOAK_ISSUER_URI": issuer,
            "SPRING_SECURITY_OAUTH2_CLIENT_REGISTRATION_KEYCLOAK_CLIENT_ID": "skillhub",
            "SPRING_SECURITY_OAUTH2_CLIENT_REGISTRATION_KEYCLOAK_CLIENT_SECRET": secret,
            "SPRING_SECURITY_OAUTH2_CLIENT_REGISTRATION_KEYCLOAK_REDIRECT_URI":
                origin + "/login/oauth2/code/keycloak",
            "SESSION_COOKIE_SECURE": "true",
            "SKILLHUB_STORAGE_PROVIDER": "local",
            "SKILLHUB_SECURITY_SCANNER_ENABLED": "true",
            "SKILLHUB_SECURITY_SCANNER_MODE": "upload",
        },
        "web": {
            "SKILLHUB_PUBLIC_BASE_URL": origin, "SKILLHUB_WEB_BASE_PATH": "/skillhub/",
            "SKILLHUB_WEB_API_BASE_URL": "/skillhub", "SKILLHUB_TRUST_FORWARDED_PROTO": "true",
        },
    }
    for name, environment in expected.items():
        for key, value in environment.items():
            if services[name]["environment"].get(key) != value:
                raise ValueError(f"{name}: wrong resolved value for {key}")
    for volume, folder in (("postgres_data", "postgres"), ("redis_data", "redis"), ("skillhub_storage", "skills")):
        options = config["volumes"][volume]["driver_opts"]
        if options != {"type": "none", "o": "bind", "device": f"/data/skillhub/data/{folder}"}:
            raise ValueError(f"{volume}: wrong persistent storage mapping")
    print("Resolved Compose configuration has the intended images, isolation, OIDC and paths.")


def validate_discovery(issuer, metadata):
    if metadata.get("issuer") != issuer:
        raise ValueError("Keycloak discovery returned a different issuer")
    for field in ("authorization_endpoint", "token_endpoint", "jwks_uri", "userinfo_endpoint"):
        if not metadata.get(field, "").startswith(issuer + "/"):
            raise ValueError(f"Keycloak {field} is missing or outside the public realm")
    print("Keycloak discovery advertises the expected public realm.")


class Scripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.files = []

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            source = dict(attrs).get("src", "")
            if source.startswith("/skillhub/assets/"):
                self.files.append(source)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def gateway_status(origin):
    opener = build_opener(ProxyHandler({}), NoRedirect())
    statuses = []
    for path in ("/", "/airegistry-tools/mcp"):
        try:
            with opener.open(origin + path, timeout=10) as response:
                statuses.append(response.status)
        except HTTPError as error:
            statuses.append(error.code)
            error.close()
    if statuses[0] != 200 or statuses[1] not in (200, 400, 401, 403, 404, 405, 406):
        raise ValueError(f"Unexpected gateway health response: homepage={statuses[0]}, MCP={statuses[1]}")
    return statuses


def probe_public(origin, issuer):
    opener = build_opener(ProxyHandler({}), NoRedirect())
    with opener.open(origin + "/", timeout=10) as response:
        page = Scripts()
        page.feed(response.read().decode("utf-8"))
    if not page.files:
        raise ValueError("SkillHub HTML is missing a prefixed application asset")
    with opener.open(origin.removesuffix("/skillhub") + page.files[0], timeout=10) as response:
        if "javascript" not in response.headers.get("Content-Type", ""):
            raise ValueError("SkillHub application asset is not JavaScript")
    with opener.open(origin + "/api/v1/auth/methods", timeout=10) as response:
        if "/oauth2/authorization/keycloak" not in json.dumps(json.load(response)):
            raise ValueError("SkillHub is not advertising the Keycloak login method")
    try:
        with opener.open(origin + "/oauth2/authorization/keycloak", timeout=10):
            raise ValueError("SkillHub OIDC start did not redirect to Keycloak")
    except HTTPError as error:
        try:
            location = error.headers.get("Location", "")
            query = parse_qs(urlsplit(location).query)
            if (error.code not in (302, 303) or not location.startswith(issuer + "/")
                    or query.get("client_id") != ["skillhub"]
                    or query.get("redirect_uri") != [origin + "/login/oauth2/code/keycloak"]):
                raise ValueError("SkillHub OIDC redirect does not match the planned client and callback") from None
        finally:
            error.close()


def check_public(origin, issuer):
    for attempt in range(5):
        try:
            probe_public(origin, issuer)
            print("SkillHub HTML, prefixed asset, authentication API and OIDC redirect passed.")
            return
        except (ValueError, OSError):
            if attempt == 4:
                raise
            time.sleep(1)


def gateway_mount():
    ids = capture("docker", "ps", "-q", "--filter", "label=com.docker.compose.project=mcp-gateway",
                  "--filter", "label=com.docker.compose.service=registry").split()
    if len(ids) != 1:
        raise ValueError("Expected exactly one running Registry container in the mcp-gateway project")
    container = ids[0].decode("ascii")
    data = json.loads(capture("docker", "inspect", container))[0]
    if GATEWAY_NETWORK not in data["NetworkSettings"]["Networks"]:
        raise ValueError(f"Registry is not connected to {GATEWAY_NETWORK}")
    mounts = [item for item in data["Mounts"] if item["Destination"] == ROUTE_INCLUDE]
    if len(mounts) != 1 or mounts[0]["Type"] != "bind":
        raise ValueError(f"Registry must bind-mount {ROUTE_INCLUDE}")
    filename = Path(mounts[0]["Source"])
    if (filename.is_symlink() or not filename.is_file() or
            not filename.resolve().is_relative_to(Path("/data/mcp-gateway"))):
        raise ValueError("Registry's Nginx include must be a regular file under /data/mcp-gateway")
    nginx = ("docker", "exec", container, "nginx")
    if f"# configuration file {ROUTE_INCLUDE}:".encode() not in capture(*nginx, "-T"):
        raise ValueError("Registry Nginx is not loading the expected CAS browser include")
    return nginx, container, filename


def update_gateway(action, home, snippet, origin, issuer):
    nginx, container, filename = gateway_mount()
    original = filename.read_bytes()
    if capture("docker", "exec", container, "cat", ROUTE_INCLUDE) != original:
        raise ValueError("Registry is reading a different bind-mount inode than the host file")
    updated = render_route(action, original, snippet)
    if updated == original:
        if action == "apply":
            check_public(origin, issuer)
        return
    gateway_origin = origin.removesuffix("/skillhub")
    baseline = gateway_status(gateway_origin) if action == "apply" else None
    backup = home / "backups" / datetime.now(timezone.utc).strftime("nginx-%Y%m%dT%H%M%S%fZ.conf")
    with open(backup, "xb", opener=lambda path, flags: os.open(path, flags, 0o600)) as output:
        output.write(original)
    with filename.open("r+b") as config:
        if config.read() != original:
            raise ValueError("Registry's Nginx include changed during deployment")
        def write_config(content):
            config.seek(0)
            config.write(content)
            config.truncate()
            config.flush()
            os.fsync(config.fileno())

        reload_attempted = False
        try:
            write_config(updated)
            capture(*nginx, "-t")
            reload_attempted = True
            capture(*nginx, "-s", "reload")
            if action == "apply":
                check_public(origin, issuer)
                if gateway_status(gateway_origin) != baseline:
                    raise ValueError("Existing gateway HTTP or MCP response changed after reloading")
        except (ValueError, OSError, subprocess.CalledProcessError):
            write_config(original)
            if reload_attempted:
                capture(*nginx, "-t")
                capture(*nginx, "-s", "reload")
            raise
    print(f"SkillHub route {action} complete. Backup: {backup}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    extract = commands.add_parser("extract-release")
    extract.add_argument("archive", type=Path)
    extract.add_argument("destination", type=Path)
    render = commands.add_parser("route-render")
    route = commands.add_parser("route")
    for command in (render, route):
        command.add_argument("action", choices=("apply", "remove"))
    render.add_argument("original", type=Path)
    route.add_argument("home", type=Path)
    for command in (render, route):
        command.add_argument("snippet", type=Path)
    route.add_argument("origin")
    route.add_argument("issuer")
    image = commands.add_parser("image-record")
    image.add_argument("role", choices=IMAGE_KEYS)
    image.add_argument("reference")
    image.add_argument("inspect_file", type=Path)
    image.add_argument("revision", nargs="?", default="")
    commands.add_parser("verify-images").add_argument("directory", type=Path)
    compose = commands.add_parser("check-compose")
    compose.add_argument("secrets", type=Path)
    compose.add_argument("images", type=Path)
    compose.add_argument("origin")
    compose.add_argument("issuer")
    discovery = commands.add_parser("discovery")
    discovery.add_argument("issuer")
    discovery.add_argument("json_file", type=Path)
    public = commands.add_parser("check-public")
    public.add_argument("origin")
    public.add_argument("issuer")
    args = parser.parse_args()
    if args.command == "extract-release":
        extract_release(args.archive, args.destination)
    elif args.command == "route-render":
        sys.stdout.buffer.write(render_route(args.action, args.original.read_bytes(), args.snippet.read_bytes()))
    elif args.command == "route":
        update_gateway(args.action, args.home, args.snippet.read_bytes(), args.origin, args.issuer)
    elif args.command == "image-record":
        data = json.loads(args.inspect_file.read_text(encoding="utf-8"))[0]
        print(json.dumps(image_record(args.role, args.reference, data, args.revision)))
    elif args.command == "verify-images":
        verify_images(args.directory)
    elif args.command == "check-compose":
        check_compose(json.load(sys.stdin), args.secrets, args.images, args.origin, args.issuer)
    elif args.command == "discovery":
        validate_discovery(args.issuer, json.loads(args.json_file.read_text(encoding="utf-8")))
    elif args.command == "check-public":
        check_public(args.origin, args.issuer)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        print(f"Error: {error.cmd[0]} {error.cmd[1]} failed (exit {error.returncode}).", file=sys.stderr)
        raise SystemExit(1) from None
    except (ValueError, KeyError, OSError, zipfile.BadZipFile) as error:
        print(f"Error: {error}", file=sys.stderr)
        raise SystemExit(1) from None

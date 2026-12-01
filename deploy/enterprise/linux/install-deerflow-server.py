#!/usr/bin/env python3
"""Select the offline SkillHub server image in the existing .geehy.1 release."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import tempfile


HOME = Path("/data/skillhub")
RELEASE = "v0.2.28-geehy.1"
IMAGE = "local/skillhub-server:v0.2.28-geehy.1-deerflow"
UPSTREAM = "b81af32f145c393c03051865031eae7bfbeaafa4"
LABEL = "com.geehy.skillhub.upstream-revision"
AUTH_KEYS = ("ENABLED", "AUDIENCE", "AUTHORIZED_PARTY")


def update_helper(text):
    if 'DEERFLOW_SERVER_IMAGE = "' in text:
        return text
    digest = next(line for line in text.splitlines() if line.startswith("DIGEST = "))
    edits = [
        (digest, digest + f'\nDEERFLOW_SERVER_IMAGE = "{IMAGE}"\nDEERFLOW_SERVER_BASE = "{UPSTREAM}"\nDEERFLOW_SERVER_LABEL = "{LABEL}"'),
        ('        if (images.get(IMAGE_KEYS[item["role"]]) != reference',
         '        local_build = item["role"] == "server" and reference == DEERFLOW_SERVER_IMAGE\n'
         '        if (images.get(IMAGE_KEYS[item["role"]]) != reference'),
        ('                or not item["repo_digests"]):',
         '                or (not local_build and not item["repo_digests"])\n'
         '                or (local_build and item.get("revision") != DEERFLOW_SERVER_BASE)):'),
        ('    print("Five local linux/amd64 images match the release lock.")',
         '        if local_build and (data.get("Config", {}).get("Labels") or {}).get(DEERFLOW_SERVER_LABEL) != DEERFLOW_SERVER_BASE:\n'
         '            raise ValueError("The offline DeerFlow server image does not match the approved SkillHub source base")\n'
         '    print("Five local linux/amd64 images match the release lock.")'),
    ]
    for old, new in edits:
        if text.count(old) != 1:
            raise ValueError("Unrecognized SkillHub deployment helper.")
        text = text.replace(old, new, 1)
    return text


def update_compose(text):
    keys = {key: "SKILLHUB_ENTERPRISE_BEARER_" + key for key in AUTH_KEYS}
    anchor = "      SERVER_SERVLET_SESSION_COOKIE_NAME: SKILLHUB_SESSION"
    expected = "\n".join(f'      {value}: "${{{value}:-{"false" if key == "ENABLED" else ""}}}"' for key, value in keys.items())
    matches = [value for value in keys.values() if f"      {value}:" in text]
    if matches and len(matches) != len(keys):
        raise ValueError("The installed Compose file has an incomplete enterprise authentication configuration.")
    if matches:
        return text
    if text.count(anchor) != 1:
        raise ValueError("Unrecognized SkillHub Compose file.")
    return text.replace(anchor, expected + "\n" + anchor, 1)


def changes(home, image):
    actual = image.get("Id")
    if (
        not isinstance(actual, str) or re.fullmatch(r"sha256:[0-9a-f]{64}", actual) is None
        or (image.get("Os"), image.get("Architecture")) != ("linux", "amd64")
        or (image.get("Config", {}).get("Labels") or {}).get(LABEL) != UPSTREAM
    ):
        raise ValueError("Expected the offline DeerFlow server image for the pinned linux/amd64 SkillHub release.")
    deployment = home / "releases" / RELEASE / "deploy/enterprise/linux"
    images = home / "images" / RELEASE
    env = images / "images.env"
    lock = images / "images.jsonl"
    compose = deployment / "compose.override.yml"
    helper = deployment / "deployment.py"
    old_env = env.read_text(encoding="utf-8")
    new_env, count = re.subn(r"(?m)^SKILLHUB_SERVER_REF=.+$", f"SKILLHUB_SERVER_REF={IMAGE}", old_env)
    records = [json.loads(line) for line in lock.read_text(encoding="utf-8").splitlines()]
    if count != 1 or sum(item.get("role") == "server" for item in records) != 1:
        raise ValueError("The installed server image lock is incomplete.")
    for item in records:
        if item["role"] == "server":
            item.update(reference=IMAGE, id=actual, platform="linux/amd64", revision=UPSTREAM, repo_digests=[])
    return {
        helper: update_helper(helper.read_text(encoding="utf-8")),
        compose: update_compose(compose.read_text(encoding="utf-8")),
        env: new_env,
        lock: "".join(json.dumps(row, separators=(",", ":")) + "\n" for row in records),
    }


def install():
    import fcntl

    release = HOME / "releases" / RELEASE
    if (HOME / "current").resolve(strict=True) != release:
        raise ValueError("The active SkillHub release must be v0.2.28-geehy.1.")
    with (HOME / ".deploy.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        image = json.loads(subprocess.check_output(["sudo", "docker", "image", "inspect", IMAGE], text=True))[0]
        proposed = changes(HOME, image)
        selected = {path: text for path, text in proposed.items() if path.read_text(encoding="utf-8") != text}
        if not selected:
            print("The offline enterprise image is already selected.")
            return
        backup = HOME / "backups" / datetime.now(timezone.utc).strftime("deerflow-server-%Y%m%dT%H%M%S%fZ")
        backup.mkdir(mode=0o700)
        for path in proposed:
            original = backup / path.name
            original.write_bytes(path.read_bytes())
            original.chmod(0o600)
        replaced = []
        try:
            for path, text in selected.items():
                write_atomic(path, text.encode("utf-8"))
                replaced.append(path)
        except BaseException:
            for path in reversed(replaced):
                write_atomic(path, (backup / path.name).read_bytes())
            raise
        print(f"Selected {IMAGE}. Original files: {backup}")


def write_atomic(path, contents):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as target:
        staged = Path(target.name)
        try:
            target.write(contents)
            target.close()
            staged.chmod(path.stat().st_mode & 0o777)
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    try:
        install()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error)) from None

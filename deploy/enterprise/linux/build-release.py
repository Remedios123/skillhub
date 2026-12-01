"""Package the pinned SkillHub source and Geehy deployment files."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile


HERE = Path(__file__).resolve().parent
RELEASE = "v0.2.28-geehy.1"
TAG = "v0.2.28"
REVISION = "b81af32f145c393c03051865031eae7bfbeaafa4"
FILES = (
    "build-release.py", "compose.override.yml", "deploy.sh", "deployment.py", "DEPLOY.md",
    "install-skillhub.sh", "release.env", "site.env.example", "skillhub.nginx.conf",
    "tests/test_deployment.py",
)


def package_source(repo, out):
    # Git archive applies working-tree conversions, including Windows autocrlf.
    git = ["git", "-c", "core.autocrlf=false", "-c", "core.eol=lf", "-C", str(repo)]
    commit = subprocess.check_output([*git, "rev-parse", "--verify", f"{TAG}^{{commit}}"], text=True).strip()
    if commit != REVISION:
        raise SystemExit(f"{TAG} does not point to the pinned upstream revision")
    out.mkdir(parents=True, exist_ok=True)
    filename = f"skillhub-{RELEASE}-linux-amd64.zip"
    with tempfile.TemporaryDirectory(prefix=".skillhub-", dir=out) as tmpdir:
        stage = Path(tmpdir)
        package = stage / filename
        subprocess.run([*git, "archive", "--format=zip", "-o", str(package), commit], check=True)
        with zipfile.ZipFile(package, "a", compression=zipfile.ZIP_DEFLATED) as archive:
            prefix = "deploy/enterprise/linux/"
            reserved = {prefix + name for name in FILES} | {"geehy-release.json"}
            if reserved.intersection(archive.namelist()):
                raise SystemExit("Upstream release already contains a reserved enterprise deployment path")
            for name in FILES:
                data = (HERE / name).read_bytes().replace(b"\r\n", b"\n")
                archive.writestr(prefix + name, data)
            archive.writestr("geehy-release.json", json.dumps({
                "release": RELEASE, "upstream_tag": TAG, "upstream_revision": REVISION,
                "platform": "linux/amd64",
            }, indent=2) + "\n")
        for name in ("install-skillhub.sh", "DEPLOY.md"):
            (stage / name).write_bytes((HERE / name).read_bytes().replace(b"\r\n", b"\n"))
        lines = []
        for name in (filename, "install-skillhub.sh", "DEPLOY.md"):
            with (stage / name).open("rb") as stream:
                lines.append(f"{hashlib.file_digest(stream, 'sha256').hexdigest()}  {name}\n")
        (stage / "SHA256SUMS").write_bytes("".join(lines).encode("ascii"))
        for name in (filename, "install-skillhub.sh", "DEPLOY.md", "SHA256SUMS"):
            shutil.move(stage / name, out / name)
    print(out / filename)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=HERE.parents[2])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    package_source(args.repo.resolve(), args.out.resolve())

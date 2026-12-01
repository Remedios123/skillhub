#!/usr/bin/env bash
set -euo pipefail
umask 077

incoming=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
home=/data/skillhub
release=v0.2.28-geehy.1
archive="$incoming/skillhub-$release-linux-amd64.zip"
destination="$home/releases/$release"

[[ $(uname -m) == x86_64 ]] || { echo "This release is for Linux amd64." >&2; exit 1; }
mountpoint -q /data || { echo "/data must be mounted." >&2; exit 1; }
[[ -d $home && -w $home ]] || { echo "$home must be writable by the deployment account." >&2; exit 1; }
(cd "$incoming" && sha256sum -c SHA256SUMS)
exec 8>"$home/.install.lock"
flock -n 8 || { echo "Another SkillHub package install is running." >&2; exit 1; }
python3 - "$archive" "$destination" <<'PY'
import sys
import zipfile

archive, destination = sys.argv[1:]
helper = "deploy/enterprise/linux/deployment.py"
with zipfile.ZipFile(archive) as package:
    source = package.read(helper)
    if package.namelist().count(helper) != 1:
        raise SystemExit("Release ZIP must contain exactly one deployment helper")
sys.argv = [helper, "extract-release", archive, destination]
exec(compile(source, helper, "exec"), {"__name__": "__main__"})
PY
bash "$destination/deploy/enterprise/linux/deploy.sh" init
printf 'Installed source and deployment files at %s\n' "$destination"
printf 'Follow %s/DEPLOY.md to set Keycloak credentials, prepare images and start.\n' "$incoming"

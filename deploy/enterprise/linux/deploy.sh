#!/usr/bin/env bash
set -euo pipefail
umask 077

here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
repo=$(cd "$here/../../.." && pwd -P)
home=/data/skillhub
# release.env is version-controlled and ships in the checked ZIP.
source "$here/release.env"
images="$home/images/$SKILLHUB_RELEASE"
site="$home/config/site.env"
secrets="$home/config/secrets.env"
public=https://mcpgateway.geehy.com/skillhub
issuer=https://mcpgateway.geehy.com/realms/mcp-gateway
helper=(python3 "$here/deployment.py")
docker=(sudo docker)
operation=${1:-help}

fail() { printf 'Error: %s\n' "$*" >&2; exit 1; }
docker_check() {
  [[ $(uname -m) == x86_64 ]] || fail "This release is for Linux amd64."
  command -v python3 >/dev/null || fail "python3 is required."
  command -v flock >/dev/null || fail "flock is required."
  sudo -v
  "${docker[@]}" compose version >/dev/null
}

host_check() {
  mountpoint -q /data || fail "/data must be mounted."
  docker_check
}

locked() {
  exec 9>"${1:-$home/.deploy.lock}"
  flock -n 9 || fail "Another SkillHub deployment command is running."
}

prepare_image_workspace() {
  if [[ -n ${SKILLHUB_IMAGE_WORKSPACE:-} ]]; then
    docker_check
    images=$(realpath -m -- "$SKILLHUB_IMAGE_WORKSPACE")
    [[ $images != "$home" && $images != / ]] || fail "Use a dedicated image workspace directory."
    mkdir -p "$images"
    if [[ $images != "$home/images/$SKILLHUB_RELEASE" ]]; then
      locked "$images/.image.lock"
      return
    fi
  else
    host_check
  fi
  locked
}

compose() {
  "${docker[@]}" compose --project-name skillhub \
    --env-file "$site" --env-file "$secrets" --env-file "$images/images.env" \
    -f "$repo/compose.release.yml" -f "$here/compose.override.yml" "$@"
}

initialize() {
  mkdir -p "$home"/{incoming,releases,config,data,images,logs,backups}
  chmod 700 "$home/config" "$home/backups"
  mkdir -p "$home"/data/{postgres,redis,skills} "$images"
  locked
  if [[ ! -e $site ]]; then install -m 600 "$here/site.env.example" "$site"; fi
  if [[ ! -e $secrets ]]; then
    command -v openssl >/dev/null || fail "openssl is required to generate deployment secrets."
    local draft postgres_password cookie_secret admin_password
    postgres_password=$(openssl rand -hex 32)
    cookie_secret=$(openssl rand -hex 32)
    admin_password=$(openssl rand -hex 24)
    draft=$(mktemp "$home/config/.secrets.XXXXXX")
    trap 'rm -f -- "$draft"' RETURN
    {
      printf 'POSTGRES_PASSWORD=%s\n' "$postgres_password"
      printf 'SKILLHUB_DOWNLOAD_ANON_COOKIE_SECRET=%s\n' "$cookie_secret"
      printf 'BOOTSTRAP_ADMIN_PASSWORD=Gh!%s\n' "$admin_password"
      printf 'SKILLHUB_OIDC_CLIENT_SECRET=REPLACE_WITH_KEYCLOAK_CLIENT_SECRET\n'
    } >"$draft"
    mv -- "$draft" "$secrets"
    trap - RETURN
  fi
  printf 'Private settings: %s and %s\n' "$site" "$secrets"
}

pull_images() (
  local source="${1:-mirror}" prefix role key reference revision
  local staging env_file lock_file
  case "$source" in
    mirror) prefix=crpi-ptu2rqimrigtq0qx.cn-hangzhou.personal.cr.aliyuncs.com/skill_hub ;;
    --official) prefix=ghcr.io/iflytek ;;
    *) fail "Usage: deploy.sh pull-images [--official]" ;;
  esac
  mkdir -p "$images"
  staging=$(mktemp -d "$images/.pull.XXXXXX")
  trap 'rm -f -- "$staging/images.env" "$staging/images.jsonl" "$staging/inspect.json"; rmdir -- "$staging"' EXIT
  env_file="$staging/images.env"
  lock_file="$staging/images.jsonl"
  while read -r role key reference; do
    printf 'Pulling %s\n' "$reference"
    timeout 600s "${docker[@]}" pull --platform linux/amd64 "$reference" ||
      fail "Could not pull $reference. See DEPLOY.md for the offline installation."
    "${docker[@]}" image inspect "$reference" >"$staging/inspect.json"
    revision=
    case "$role" in server|web|scanner) revision=$SKILLHUB_UPSTREAM_REVISION ;; esac
    "${helper[@]}" image-record "$role" "$reference" "$staging/inspect.json" "$revision" >>"$lock_file"
    printf '%s=%s\n' "$key" "$reference" >>"$env_file"
  done <<EOF
server SKILLHUB_SERVER_REF $prefix/skillhub-server:$SKILLHUB_UPSTREAM_TAG
web SKILLHUB_WEB_REF $prefix/skillhub-web:$SKILLHUB_UPSTREAM_TAG
scanner SKILLHUB_SCANNER_REF $prefix/skillhub-scanner:$SKILLHUB_UPSTREAM_TAG
postgres POSTGRES_IMAGE public.ecr.aws/docker/library/postgres:16-alpine
redis REDIS_IMAGE public.ecr.aws/docker/library/redis:7-alpine
EOF
  "${helper[@]}" verify-images "$staging"
  mv -- "$env_file" "$images/images.env"
  mv -- "$lock_file" "$images/images.jsonl"
)

export_images() {
  local target
  local -a refs
  target=$(realpath -m -- "${1:-$images}")
  mkdir -p "$target"
  "${helper[@]}" verify-images "$images"
  [[ ! -e $target/images.tar.gz && ! -e $target/SHA256SUMS ]] || fail "Offline bundle already exists at $target."
  if [[ $target != "$images" ]]; then
    install -m 600 "$images/images.env" "$images/images.jsonl" "$target/"
  fi
  mapfile -t refs < <(cut -d= -f2- "$images/images.env")
  "${docker[@]}" save "${refs[@]}" | gzip -1 >"$target/images.tar.gz.part"
  mv -- "$target/images.tar.gz.part" "$target/images.tar.gz"
  (cd "$target" && sha256sum images.env images.jsonl images.tar.gz >SHA256SUMS)
  printf 'Offline images: %s\n' "$target"
}

load_images() {
  local source
  [[ $# == 1 ]] || fail "Usage: deploy.sh load-images DIRECTORY"
  source=$(realpath -- "$1")
  (
    cd "$source"
    awk 'NF != 2 { exit 1 } { found[$2]++ }
         END { if (NR != 3 || found["images.env"] != 1 || found["images.jsonl"] != 1 ||
                   found["images.tar.gz"] != 1) exit 1 }' SHA256SUMS ||
      fail "Offline SHA256SUMS must cover all three image files."
    sha256sum -c SHA256SUMS
  )
  gzip -dc "$source/images.tar.gz" | "${docker[@]}" load
  "${helper[@]}" verify-images "$source"
  mkdir -p "$images"
  if [[ $source != "$images" ]]; then
    install -m 600 "$source/images.env" "$source/images.jsonl" "$images/"
  fi
}

check() (
  local tmp server_ref
  [[ -f $site && -f $secrets && $(stat -c '%a' "$secrets") == 600 ]] ||
    fail "Run init and keep secrets.env at mode 0600."
  "${helper[@]}" verify-images "$images"
  compose config --format json | "${helper[@]}" check-compose "$secrets" "$images" "$public" "$issuer"
  "${docker[@]}" network inspect mcp-gateway_default >/dev/null ||
    fail "The mcp-gateway_default network is missing."
  tmp=$(mktemp "$home/logs/.discovery.XXXXXX")
  trap 'rm -f -- "$tmp"' EXIT
  curl --noproxy '*' -fsS --connect-timeout 5 --max-time 15 \
    "$issuer/.well-known/openid-configuration" -o "$tmp"
  "${helper[@]}" discovery "$issuer" "$tmp"
  server_ref=$(sed -n 's/^SKILLHUB_SERVER_REF=//p' "$images/images.env")
  "${docker[@]}" run --rm --pull never --network mcp-gateway_default \
    --entrypoint wget "$server_ref" -q -T 10 -O - \
    "$issuer/.well-known/openid-configuration" >"$tmp" ||
    fail "The SkillHub server image cannot reach Keycloak over verified HTTPS."
  "${helper[@]}" discovery "$issuer" "$tmp"
  printf 'Compose, image, host and container preflight passed.\n'
)

route() {
  [[ $# == 1 && ( $1 == apply || $1 == remove ) ]] || fail "Usage: deploy.sh route apply|remove"
  sudo "${helper[@]}" route "$1" "$home" "$here/skillhub.nginx.conf" "$public" "$issuer"
}

gateway_probe() {
  curl --noproxy '*' -fsS --connect-timeout 5 --max-time 15 -o /dev/null https://mcpgateway.geehy.com/
}

up() {
  check
  gateway_probe
  [[ ! -e $home/current || -L $home/current ]] || fail "current exists and is not a symlink."
  compose up -d --pull never --wait --wait-timeout 300
  compose exec -T server wget -q -T 10 -O /dev/null "$issuer/.well-known/openid-configuration" ||
    fail "SkillHub's running server cannot reach Keycloak over verified HTTPS."
  route apply
  gateway_probe
  ln -sfnT -- "$repo" "$home/current"
  compose ps
  printf 'Browser/CAS and skill-publishing acceptance remains to be completed.\n'
}

case "$operation" in
  help|-h|--help)
    printf '%s\n' 'init | pull-images [--official] | export-images [DIR] | load-images DIR | check | up | status | logs [SERVICE] | route apply|remove | stop'
    ;;
  init) host_check; initialize ;;
  pull-images) shift; prepare_image_workspace; pull_images "$@" ;;
  export-images) shift; prepare_image_workspace; export_images "$@" ;;
  load-images) shift; host_check; locked; load_images "$@" ;;
  check) host_check; locked; check ;;
  up) host_check; locked; up ;;
  status) shift; compose ps "$@" ;;
  logs) shift; compose logs --tail 100 "$@" ;;
  route) shift; host_check; locked; route "$@" ;;
  stop) host_check; locked; compose stop ;;
  *) fail "Unknown command. Run deploy.sh help." ;;
esac

#!/usr/bin/env bash
# Fresh installation only. Run as root on the Docker host.
set -Eeuo pipefail
umask 077

fail() { printf '安装停止，%s\n' "$*" >&2; exit 1; }

install_relay_desk() {
  local version=v2.2.0 repo=sanqixy-sudo/relay-desk
  local target=/opt/relay-desk project=relay-desk port=13333
  local command volume source image code mapping
  [[ $EUID -eq 0 && $(uname -s) == Linux ]] || fail '请使用 Linux root 用户运行。'
  for command in docker curl tar; do
    command -v "$command" >/dev/null || fail "缺少 $command。"
  done
  unset COMPOSE_PROJECT_NAME COMPOSE_FILE COMPOSE_PROFILES COMPOSE_ENV_FILES RELAY_IMAGE RELAY_PORT
  docker info >/dev/null || fail 'Docker 未启动。'
  docker compose version >/dev/null || fail '需要 Docker Compose v2。'
  [[ $(docker compose up --help) == *"--wait "* ]] || fail '请升级 Compose 以支持 --wait。'
  [[ ! -e "$target" && ! -L "$target" ]] || fail "$target 已存在，不覆盖。请在该目录运行 docker compose ps 核对。"
  [[ -z $(docker ps -aq --filter "label=com.docker.compose.project=$project") ]] || fail '同名项目已存在。'
  for volume in relay_data relay_secrets; do
    if docker volume inspect "${project}_$volume" >/dev/null 2>&1; then
      fail "发现已有数据卷 ${project}_$volume，不覆盖。"
    fi
  done
  if command -v ss >/dev/null && [[ -n $(ss -Hltn "sport = :$port") ]]; then
    fail "本机端口 $port 已被占用。"
  fi
  if [[ ${1:-} == --local ]]; then
    source=$(cd "$(dirname "$0")" && pwd)
  else
    work=$(mktemp -d)
    trap 'rm -rf -- "$work"' EXIT
    source=$work/source
    mkdir "$source"
    echo "正在从 GitHub 下载 Relay Desk $version …"
    curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 --connect-timeout 15 \
      "https://codeload.github.com/$repo/tar.gz/refs/tags/$version" -o "$work/source.tgz"
    tar -xzf "$work/source.tgz" --strip-components=1 --no-same-owner -C "$source"
  fi
  [[ -f "$source/docker-compose.yml" && -f "$source/Dockerfile" && -f "$source/server/operations.py" ]] || fail '源码不完整。'
  grep -Fxq "VERSION = \"${version#v}\"" "$source/server/operations.py" || fail '版本不匹配。'
  image="relay-desk:source-$version"
  echo '正在构建前端和服务端，首次安装需要几分钟。'
  DOCKER_BUILDKIT=1 docker build -t "$image" "$source" </dev/null
  mkdir -m 700 "$target"
  cd "$target"
  install -m 600 "$source/docker-compose.yml" docker-compose.yml
  printf 'COMPOSE_PROJECT_NAME=%s\nRELAY_IMAGE=%s\nRELAY_PORT=%s\n' "$project" "$image" "$port" >.env
  docker compose config --quiet
  docker compose up -d --pull never --wait --wait-timeout 120 </dev/null || fail "请在 $target 中运行 docker compose logs --tail 50 relay 排查。"
  mapping=$(docker compose port relay 8090)
  [[ "$mapping" = "127.0.0.1:$port" ]] || fail "端口映射异常，实际为 $mapping。"
  curl --noproxy '*' -fsS --max-time 5 "http://$mapping/health" >/dev/null || fail '本机健康检查失败。'
  code=$(docker compose exec -T relay python store.py setup-code </dev/null)
  printf '\nRelay Desk %s 已启动，目录 %s\n反向代理目标 http://%s，请开启 HTTPS 和 WebSocket。\n一次性安装码（15 分钟有效） %s\n' "$version" "$target" "$mapping" "$code"
}

install_relay_desk "$@"

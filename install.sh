#!/usr/bin/env bash
# Run as root on the Docker host. Upgrades require an explicit --upgrade.
set -Eeuo pipefail
umask 077

fail() { printf '安装停止，%s\n' "$*" >&2; exit 1; }

install_relay_desk() {
  local version=v2.2.2 repo=sanqixy-sudo/relay-desk
  local target=/opt/relay-desk project=relay-desk port=13333
  local command volume source image code mapping arch file assets digest
  [[ $EUID -eq 0 && $(uname -s) == Linux ]] || fail '请使用 Linux root 用户运行。'
  for command in docker curl tar sha256sum; do
    command -v "$command" >/dev/null || fail "缺少 $command。"
  done
  unset COMPOSE_PROJECT_NAME COMPOSE_FILE COMPOSE_PROFILES COMPOSE_ENV_FILES RELAY_IMAGE RELAY_PORT
  docker info >/dev/null || fail 'Docker 未启动。'
  docker compose version >/dev/null || fail '需要 Docker Compose v2。'
  [[ $(docker compose up --help) == *"--wait "* ]] || fail '请升级 Compose 以支持 --wait。'
  local upgrade=false previous script_dir
  if [[ ${1:-} == --upgrade ]]; then
    upgrade=true
    shift
  fi
  [[ $# -eq 0 || ( $# -eq 1 && $1 == --local ) ]] || fail '仅支持 [--upgrade] [--local]。'
  if [[ ${1:-} == --local ]]; then script_dir=$(cd "$(dirname "$0")" && pwd); fi
  if $upgrade; then
    [[ -d "$target" && ! -L "$target" ]] || fail "未找到 $target 的原安装。"
    cd "$target"
    [[ -f .env && ! -L .env && -f docker-compose.yml && ! -L docker-compose.yml ]] || fail '缺少原部署配置。'
    grep -Fxq "COMPOSE_PROJECT_NAME=$project" .env && grep -Fxq "RELAY_PORT=$port" .env || fail '仅支持默认项目和端口。'
    previous=$(docker compose config --images)
    case "$previous" in
      relay-desk:"$version"|relay-desk:source-"$version") echo "已经是 $version"; return ;;
      relay-desk:2.2.0|relay-desk:v2.2.0|relay-desk:source-v2.2.0|relay-desk:v2.2.1|relay-desk:source-v2.2.1) ;;
      *) fail '仅支持升级一键安装的 v2.2.0 或 v2.2.1。' ;;
    esac
    grep -Fxq "RELAY_IMAGE=$previous" .env || fail '镜像配置与 .env 不一致。'
    for volume in relay_data relay_secrets; do
      docker volume inspect "${project}_$volume" >/dev/null || fail "缺少原数据卷 $volume。"
    done
  else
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
  fi
  if [[ ${1:-} == --local ]]; then
    source=$script_dir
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
  arch=$(docker version --format '{{.Server.Arch}}')
  file="relay-desk-$version-linux-$arch.tar.gz"
  assets="https://github.com/$repo/releases/download/$version"
  if [[ ${1:-} != --local && "$arch" =~ ^(amd64|arm64)$ ]] &&
     curl -qfsL --proto '=https' --proto-redir '=https' --connect-timeout 15 --max-time 45 "$assets/SHA256SUMS" -o "$work/SHA256SUMS"; then
    digest=$(awk -v file="$file" '$2==file {print $1}' "$work/SHA256SUMS")
    [[ "$digest" =~ ^[0-9a-f]{64}$ ]] || fail '发布包清单异常。'
    echo "正在下载已测试的 $arch 镜像 …"
    curl -qfL --proto '=https' --proto-redir '=https' --connect-timeout 15 --retry 3 "$assets/$file" -o "$work/$file"
    printf '%s  %s\n' "$digest" "$file" | (cd "$work" && sha256sum -c -)
    docker load -i "$work/$file"
    image="relay-desk:$version"
    docker image inspect "$image" >/dev/null
  else
    image="relay-desk:source-$version"
    echo '使用本地源码构建，首次安装需要几分钟。'
    DOCKER_BUILDKIT=1 docker build -t "$image" "$source" </dev/null
  fi
  if $upgrade; then
    cmp -s docker-compose.yml "$source/docker-compose.yml" || fail 'Compose 文件已自定义，请手动升级。'
    [[ "$(RELAY_IMAGE="$image" docker compose config --images)" == "$image" ]] || fail '检测到镜像覆盖配置。'
    echo "正在保存数据库快照，并从 $previous 升级到 $version …"
    docker compose exec -T relay python -c 'import store, sys
store.init()
if store.get("restore"):
    sys.exit("存在待恢复任务，请先核对备份设置。")
print(store.backup())' </dev/null
    if RELAY_IMAGE="$image" docker compose up -d --pull never --wait --wait-timeout 120 </dev/null &&
       curl --noproxy '*' -fsS --max-time 5 "http://127.0.0.1:$port/health" >/dev/null &&
       sed -i "s|^RELAY_IMAGE=.*|RELAY_IMAGE=$image|" .env; then
      printf '已升级到 %s，原账号、配置和数据卷已保留。请刷新网页。\n' "$version"
      return
    fi
    echo '升级未通过，正在切回原镜像。' >&2
    docker compose up -d --pull never --wait --wait-timeout 120 </dev/null || fail "切回失败，请在 $target 中检查 docker compose logs。"
    fail '已切回原镜像。'
  fi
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

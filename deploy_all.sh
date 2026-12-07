#!/bin/bash
# CrossPilot M7 D7 一键部署脚本
# 用法: ./deploy_all.sh [deploy|restart|stop|status|help]
# 架构: 8018(主) / 8019(备) 双实例 + Nginx(80) 主备故障转移

set -e

# ============ 变量定义 ============
BACKEND_IMAGE="crosspilot-backend:latest"
NET="crosspilot_default"
C1="cp-backend-8018"          # 主实例
C2="cp-backend-8019"          # 备实例
HOST_PORT_1=8018
HOST_PORT_2=8019
GATEWAY_PORT=80

# 环境变量（容器内服务名: postgres / redis，走 compose 网络）
ENV_ARGS="
  -e DATABASE_URL=postgresql+asyncpg://crosspilot:crosspilot123@postgres:5432/crosspilot
  -e REDIS_URL=redis://redis:6379/0
  -e CELERY_BROKER_URL=redis://redis:6379/1
  -e CELERY_RESULT_BACKEND=redis://redis:6379/2
  -e MINIO_ENDPOINT=
  -e MINIO_ACCESS_KEY=minioadmin
  -e MINIO_SECRET_KEY=minioadmin
"

# ============ 帮助信息 ============
show_help() {
  echo "用法: $0 [选项]"
  echo "选项:"
  echo "  deploy   - 完整部署（构建镜像 + 起 8018/8019 双实例 + 配 Nginx）"
  echo "  restart  - 重启主备实例"
  echo "  stop     - 停止主备实例"
  echo "  status   - 查看实例与网关状态"
  echo "  help     - 显示帮助"
}

# ============ 构建镜像 ============
build_image() {
  echo "=== 构建后端镜像 $BACKEND_IMAGE ==="
  cd "$(dirname "$0")/backend"
  docker build -t "$BACKEND_IMAGE" .
  cd - >/dev/null
}

# ============ 停止并移除容器 ============
remove_containers() {
  for c in "$C1" "$C2"; do
    if [ -n "$(docker ps -q -f name="^$c$")" ]; then
      echo "=== 停止 $c ==="; docker stop "$c"
    fi
    if [ -n "$(docker ps -aq -f name="^$c$")" ]; then
      echo "=== 移除 $c ==="; docker rm "$c"
    fi
  done
}

# ============ 启动单个后端实例 ============
start_one() {
  local name=$1 host_port=$2
  echo "=== 启动实例 $name (宿主机 $host_port -> 容器 8000) ==="
  docker run -d \
    --name "$name" \
    --network "$NET" \
    --restart unless-stopped \
    $ENV_ARGS \
    -p ${host_port}:8000 \
    "$BACKEND_IMAGE" \
    sh -c 'uvicorn app.main:app --host 0.0.0.0 --port 8000'
}

start_instances() {
  start_one "$C1" "$HOST_PORT_1"
  start_one "$C2" "$HOST_PORT_2"
  sleep 8
}

# ============ 配置 Nginx 网关 ============
setup_nginx() {
  echo "=== 配置 Nginx 主备网关 (:80) ==="
  if ! command -v nginx >/dev/null 2>&1; then
    apt-get update -qq && apt-get install -y -qq nginx
  fi
  rm -f /etc/nginx/sites-enabled/default
  cp "$(dirname "$0")/ha_nginx.conf" /etc/nginx/conf.d/ha.conf
  nginx -t && systemctl reload nginx
}

# ============ 重启 / 停止 / 状态 ============
restart_containers() {
  for c in "$C1" "$C2"; do
    if [ -n "$(docker ps -q -f name="^$c$")" ]; then
      echo "=== 重启 $c ==="; docker restart "$c"
    else
      echo "=== $c 未运行，启动 ==="
      [ "$c" = "$C1" ] && start_one "$C1" "$HOST_PORT_1" || start_one "$C2" "$HOST_PORT_2"
    fi
  done
}

stop_containers() {
  remove_containers
}

show_status() {
  echo "=== 容器状态 ==="
  docker ps -a --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}' | grep -E 'cp-backend|NAMES'
  echo "=== Nginx 网关 (:80) 当前走向 ==="
  curl -s -D - -o /dev/null --max-time 10 "http://127.0.0.1:${GATEWAY_PORT}/healthz" \
    | grep -iE 'HTTP/|X-Backend-Port' || echo "网关未响应"
}

# ============ 主流程 ============
main() {
  case "${1:-deploy}" in
    restart) restart_containers ;;
    stop)    stop_containers ;;
    status)  show_status ;;
    help)    show_help ;;
    deploy|*)
      remove_containers
      build_image
      start_instances
      setup_nginx
      ;;
  esac
  echo "=== 操作完成: ${1:-deploy} ==="
  [ "${1:-deploy}" != "status" ] && show_status || true
}

main "$@"

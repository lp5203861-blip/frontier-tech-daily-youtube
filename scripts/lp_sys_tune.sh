#!/usr/bin/env bash
# lp-sys-tune: InstaBox 云电脑 lp 底层系统调优、容器内存避让、zram/tmpfs 守护与 /data 75% 红线清理
set -eo pipefail

ACTION="${1:-tune}"
TOOLBOX_DIR="/data/apps/toolbox"
CONTAINERS=(code-server n8n it-tools uptime-kuma postgres redis)

ensure_dirs() {
  mkdir -p /data/cache/scenes /data/cache/whisper /data/cache/huggingface /data/assets/bgm /data/assets/sfx /data/intel
}

tune_zram_and_shm() {
  ensure_dirs
  echo "[LP-TUNE] Checking /dev/shm & memory baseline..."
  df -h /dev/shm /data 2>/dev/null || df -h
  free -h || true

  # 若内核和权限允许，开启 2GB LZ4 zram 兜底防 4K60 10-bit OOM；受限容器环境自动跳过不报错
  if command -v zramctl >/dev/null 2>&1 && [ ! -e /dev/zram0 ]; then
    if sudo -n modprobe zram 2>/dev/null; then
      DEV=$(sudo -n zramctl --find --size 2G --algorithm lz4 2>/dev/null || true)
      if [ -n "$DEV" ]; then
        sudo -n mkswap "$DEV" >/dev/null 2>&1 && sudo -n swapon -p 100 "$DEV" >/dev/null 2>&1 && echo "[LP-TUNE] Enabled 2G LZ4 zram on $DEV" || true
      fi
    else
      echo "[LP-TUNE] zram kernel module not permitted in current container; relying on x264 memory cap + toolbox pause."
    fi
  fi
}

pause_toolbox() {
  if ! command -v docker >/dev/null 2>&1; then
    echo "[LP-GUARD] docker not found; skipping toolbox pause."
    return 0
  fi
  echo "[LP-GUARD] Pausing non-essential toolbox containers to free RAM/CPU for 4K60 10-bit render..."
  for c in "${CONTAINERS[@]}"; do
    if docker ps --format '{{.Names}}' | grep -qx "$c"; then
      docker stop -t 10 "$c" >/dev/null 2>&1 && echo "  stopped: $c" || true
    fi
  done
  free -h || true
}

resume_toolbox() {
  if ! command -v docker >/dev/null 2>&1; then
    return 0
  fi
  if [ -f "$TOOLBOX_DIR/docker-compose.yml" ] || [ -f "$TOOLBOX_DIR/compose.yml" ]; then
    echo "[LP-GUARD] Restoring toolbox containers after render..."
    (cd "$TOOLBOX_DIR" && docker compose up -d >/dev/null 2>&1) || true
  else
    for c in "${CONTAINERS[@]}"; do
      docker start "$c" >/dev/null 2>&1 || true
    done
  fi
}

disk_guard() {
  ensure_dirs
  MAX_PCT="${2:-75}"
  USE_PCT=$(df -P /data 2>/dev/null | awk 'NR==2 {gsub("%",""); print $5}' || echo 0)
  echo "[LP-DISK] /data usage=${USE_PCT}% (limit=${MAX_PCT}%)"
  find /data/cache/scenes -mindepth 1 -maxdepth 1 -type d -mtime +3 -exec rm -rf {} + 2>/dev/null || true
  USE_PCT=$(df -P /data 2>/dev/null | awk 'NR==2 {gsub("%",""); print $5}' || echo 0)
  if [ "${USE_PCT:-0}" -ge "$MAX_PCT" ]; then
    echo "[LP-DISK] /data still >= ${MAX_PCT}%, pruning oldest cached scene dirs..."
    ls -1dt /data/cache/scenes/* 2>/dev/null | tail -n +2 | xargs -r rm -rf || true
  fi
  df -h /data 2>/dev/null || true
}

case "$ACTION" in
  tune) tune_zram_and_shm ;;
  pause-toolbox) pause_toolbox ;;
  resume-toolbox) resume_toolbox ;;
  disk-guard) disk_guard "$@" ;;
  *) echo "Usage: $0 {tune|pause-toolbox|resume-toolbox|disk-guard [max_pct]}"; exit 1 ;;
esac

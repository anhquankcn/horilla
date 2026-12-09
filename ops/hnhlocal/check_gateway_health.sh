#!/usr/bin/env bash
# check_gateway_health.sh — chạy trên hnhlocal, cron mỗi 15 phút.
# Đẩy trạng thái dịch vụ đọc máy chấm công lên prod qua URL công khai (Cloudflare),
# nên vẫn báo được khi Tailscale đứt. Prod tự gửi cảnh báo (base/health_alerts.py).
# Vị trí thật: ~/hnh-standby/check_gateway_health.sh
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
[ -f "$DIR/.sync_push_env" ] && source "$DIR/.sync_push_env"
PROD_URL="${PROD_SYNC_URL:-https://qlns.hnhtravel.work}"
TOKEN="${PROD_SYNC_TOKEN:-}"
LOG="$DIR/check_gateway.log"
CONF="$HOME/hnh/gw-data/config.ini"
SVC=hnh-attendance-gateway
# cron không có sẵn biến này, journalctl/systemctl --user cần nó
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"

ACTIVE=$(systemctl --user is-active "$SVC" 2>/dev/null)
RECENT=$(journalctl --user -u "$SVC" --since "-65min" --no-pager 2>/dev/null)
OK_CYCLES=$(printf '%s\n' "$RECENT" | grep -cE "Không có lượt mới|Gửi [0-9]+ lượt")
LAST_ERR=$(printf '%s\n' "$RECENT" | grep " ERROR " | tail -1 | sed -E 's/.* ERROR //' | tr -d '"\\' | cut -c1-160)
HRM_URL=$(sed -nE 's/^url *= *//p' "$CONF" | head -1 | tr -d ' \r')
HRM_HOST=$(sed -nE 's/^host_header *= *//p' "$CONF" | head -1 | tr -d ' \r')

hrm_code() { curl -s -m 20 -o /dev/null -w "%{http_code}" -H "Host: $HRM_HOST" "$HRM_URL/"; }
CODE=$(hrm_code)
[ "$CODE" = "000" ] && { sleep 60; CODE=$(hrm_code); }

if [ "$ACTIVE" != "active" ]; then
  STATUS=error; MSG="Dịch vụ đọc máy chấm công đang tắt ($ACTIVE)."
elif [ "$OK_CYCLES" -eq 0 ]; then
  STATUS=error; MSG="Hơn 1 giờ không đọc/gửi được lượt chấm. Lỗi gần nhất: ${LAST_ERR:-không rõ}"
elif [ "$CODE" = "000" ]; then
  STATUS=error; MSG="hnhlocal không tới được HRM qua $HRM_URL (kiểm tra Tailscale)."
else
  STATUS=ok; MSG="$OK_CYCLES chu kỳ thành công trong 65 phút qua."
fi

echo "[$(date '+%F %T')] $STATUS ok_cycles=$OK_CYCLES hrm=$CODE" >> "$LOG"
[ -t 1 ] && echo "$STATUS | $MSG"
[ -z "$TOKEN" ] && { echo "[$(date '+%F %T')] SKIP push: no token" >> "$LOG"; exit 0; }
HTTP=$(curl -s -m 30 -o /dev/null -w "%{http_code}" -X POST "$PROD_URL/api/base/system-health/" \
  -H "X-Sync-Token: $TOKEN" -H "Content-Type: application/json" \
  -d "{\"check_type\":\"attendance_gateway\",\"status\":\"$STATUS\",\"details\":{\"ok_cycles\":$OK_CYCLES},\"message\":\"$MSG\"}")
[ "$HTTP" = "201" ] || echo "[$(date '+%F %T')] push FAIL http=$HTTP" >> "$LOG"

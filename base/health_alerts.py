"""Cảnh báo hạ tầng: gửi thông báo app (kèm web push) khi đồng bộ chấm công hoặc
bản sao DB dự phòng hỏng. Trạng thái do hnhlocal đẩy lên /api/base/system-health/.

Người nhận: env HEALTH_ALERT_USERS (username, cách nhau dấu phẩy).
"""
import logging
import os
from datetime import timedelta

from django.contrib.auth.models import Group, User
from django.utils import timezone

logger = logging.getLogger(__name__)

LABELS = {
    "prod_standby": "Bản sao DB dự phòng",
    "attendance_gateway": "Đồng bộ máy chấm công",
}
REPEAT_AFTER = timedelta(hours=6)
STALE_AFTER = timedelta(hours=3)
# Standby trễ ngắn (vd pg_dump làm tươi staging ban đêm) không phải sự cố.
STANDBY_LAG_ALERT_SECONDS = 3600


def _send(title, body):
    from notifications.signals import notify

    names = os.environ.get("HEALTH_ALERT_USERS", "quan.na@hongngocha.com")
    users = list(User.objects.filter(
        username__in=[n.strip() for n in names.split(",") if n.strip()], is_active=True
    ))
    # Tiêu đề push lấy từ str(sender) → dùng nhóm quản trị cho dễ nhận ra.
    sender = Group.objects.filter(name="Admin Hệ thống").first()
    for user in users:
        notify.send(
            sender or user, recipient=user, verb=title, description=body,
            icon="warning", redirect="/notifications",
        )
    if not users:
        logger.warning("health alert khong co nguoi nhan: %s", title)
    return len(users)


def _mark(log, key):
    log.details = {**(log.details or {}), key: True}
    log.save(update_fields=["details"])


def handle(log):
    """Xét 1 SystemHealthLog vừa ghi: báo lỗi (tối đa 6h/lần) hoặc báo đã khôi phục."""
    from base.models import SystemHealthLog

    label = LABELS.get(log.check_type)
    if not label:
        return
    others = SystemHealthLog.objects.filter(check_type=log.check_type).exclude(pk=log.pk)
    last_mark = (
        others.filter(details__has_any_keys=["alerted", "recovered"])
        .order_by("-checked_at").first()
    )
    open_alert = bool(last_mark and last_mark.details.get("alerted"))

    if log.status == "error":
        details = log.details or {}
        if log.check_type == "prod_standby" and not details.get("stale"):
            lag = details.get("lag_seconds") or 0
            prev = others.order_by("-checked_at").first()
            if lag <= STANDBY_LAG_ALERT_SECONDS and not (prev and prev.status == "error"):
                return
        if open_alert and timezone.now() - last_mark.checked_at < REPEAT_AFTER:
            return
        _send(f"⚠ Sự cố: {label}", f"{label} đang lỗi. {log.message}"[:500])
        _mark(log, "alerted")
    elif log.status == "ok" and open_alert:
        _send(f"✓ Đã khôi phục: {label}", f"{label} đã hoạt động lại. {log.message}"[:500])
        _mark(log, "recovered")


def check_heartbeat():
    """Báo khi KHÔNG còn nhận được trạng thái nào (hnhlocal tắt, mất mạng...)."""
    from base.models import SystemHealthLog

    stale = []
    for check_type in LABELS:
        last = (
            SystemHealthLog.objects.filter(check_type=check_type)
            .exclude(details__has_key="stale")
            .order_by("-checked_at").first()
        )
        if last is None or timezone.now() - last.checked_at <= STALE_AFTER:
            continue
        log = SystemHealthLog.objects.create(
            check_type=check_type,
            status="error",
            details={"stale": True},
            message=(
                "Không nhận được tín hiệu từ máy hnhlocal từ "
                f"{timezone.localtime(last.checked_at):%H:%M %d/%m}."
            ),
        )
        handle(log)
        stale.append(check_type)
    return stale

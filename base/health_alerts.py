"""Cảnh báo hạ tầng: gửi thông báo app (kèm web push) khi đồng bộ chấm công hoặc
bản sao DB dự phòng hỏng. Trạng thái do hnhlocal đẩy lên /api/base/system-health/.

Người nhận: env HEALTH_ALERT_USERS (username, thông báo app) và
HEALTH_ALERT_EMAILS (email), cách nhau dấu phẩy.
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


def _env_list(name, default):
    return [v.strip() for v in os.environ.get(name, default).split(",") if v.strip()]


def _email(title, body):
    """Gửi email cảnh báo qua hộp Gmail đã cấu hình trong HRM. Người nhận:
    HEALTH_ALERT_EMAILS, mặc định chính hộp Gmail đó (hộp Office 365 đang từ chối
    đăng nhập SMTP nên không dùng)."""
    from django.core.mail import EmailMessage
    from django.core.mail.backends.smtp import EmailBackend

    from base.models import DynamicEmailConfiguration

    cfg = DynamicEmailConfiguration.objects.filter(host__icontains="gmail").first()
    if cfg is None:
        logger.warning("health alert: chua cau hinh Gmail, bo qua email")
        return False
    try:
        backend = EmailBackend(
            host=cfg.host, port=cfg.port, username=cfg.username, password=cfg.password,
            use_tls=cfg.use_tls, use_ssl=cfg.use_ssl, timeout=15, fail_silently=False,
        )
        EmailMessage(
            subject=f"[HNH HRM] {title}", body=body, from_email=cfg.from_email,
            to=_env_list("HEALTH_ALERT_EMAILS", cfg.from_email), connection=backend,
        ).send()
        return True
    except Exception:  # noqa: BLE001
        logger.warning("health alert email loi qua %s", cfg.host, exc_info=True)
        return False


def _send(title, body):
    from notifications.signals import notify

    _email(title, body)
    users = list(User.objects.filter(
        username__in=_env_list("HEALTH_ALERT_USERS", "coo@hongngocha.com"), is_active=True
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

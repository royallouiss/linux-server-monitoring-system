import logging
from decimal import Decimal
from decimal import InvalidOperation

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.utils import timezone

from linux_server_monitoring_system.servers.models import Alert
from linux_server_monitoring_system.servers.models import Server

logger = logging.getLogger(__name__)


def usage_percent(value):
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() and 0 <= number <= 100 else None


def resource_thresholds(resource):
    trigger = usage_percent(getattr(settings, f"ALERT_{resource}_THRESHOLD"))
    recovery = usage_percent(getattr(settings, f"ALERT_{resource}_RECOVERY_THRESHOLD"))
    if trigger is None or recovery is None or recovery >= trigger:
        raise ImproperlyConfigured(
            f"ALERT_{resource}_RECOVERY_THRESHOLD must be at least 0 and less than "
            f"ALERT_{resource}_THRESHOLD, which must be at most 100.",
        )
    return trigger, recovery


def _set_condition(server_id, kind, present, *, mount_point="", title="", message=""):
    alerts = Alert.objects.filter(
        server_id=server_id, kind=kind, mount_point=mount_point, status__in=Alert.OPEN_STATUSES,
    )
    if not present:
        alerts.update(
            status=Alert.Status.RESOLVED,
            resolved_at=timezone.now(),
            resolution=Alert.Resolution.RECOVERED,
        )
        return
    if alerts.update(message=message):
        return
    Alert.objects.create(
        server_id=server_id, kind=kind, mount_point=mount_point, title=title, message=message,
        severity=Alert.Severity.CRITICAL if kind == Alert.Kind.OFFLINE else Alert.Severity.WARNING,
    )


def _check_threshold(server_id, kind, value, mount_point=""):
    reading = usage_percent(value)
    if reading is None:
        return
    trigger, recovery = resource_thresholds(kind)
    if reading <= recovery:
        _set_condition(server_id, kind, False, mount_point=mount_point)
    elif reading > trigger:
        resource = f"Disk usage on {mount_point}" if mount_point else "CPU usage"
        _set_condition(
            server_id, kind, True, mount_point=mount_point,
            title=f"{resource} above threshold"[:200],
            message=f"{resource} is {reading:.2f}% (threshold {trigger}%, recovery at {recovery}%).",
        )


@transaction.atomic
def record_observation(server, observed_at, *, online, message="", readings=None):
    """Serialize completed checks for one server without holding a lock during SSH."""
    servers = Server.objects.filter(pk=server.pk)
    previous = servers.select_for_update().values_list("last_check_at", flat=True).get()
    if previous is not None and observed_at <= previous:
        server.refresh_from_db(fields=["status", "last_check_at", "last_success_at", "last_error"])
        return

    fields = {
        "status": "UP" if online else "DOWN",
        "last_check_at": observed_at,
        "last_error": "" if online else message,
    }
    if online:
        fields["last_success_at"] = observed_at
    servers.update(**fields)
    for field, value in fields.items():
        setattr(server, field, value)

    try:
        with transaction.atomic():
            _set_condition(
                server.pk, Alert.Kind.OFFLINE, not online,
                title="SSH Connection Failed", message=message or "SSH monitoring failed.",
            )
            if online and readings:
                _check_threshold(server.pk, Alert.Kind.CPU, readings["cpu"])
                for mount_point, value in readings["disk"].items():
                    _check_threshold(server.pk, Alert.Kind.DISK, value, mount_point)
    except Exception:  # noqa: BLE001
        logger.error("Alert processing failed for server %s.", server.pk)

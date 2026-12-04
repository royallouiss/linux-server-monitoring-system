from django.conf import settings
from django.core.checks import Error
from django.core.checks import register
from django.core.exceptions import ImproperlyConfigured

from .alerts import resource_thresholds


@register()
def alert_configuration_check(app_configs, **kwargs):
    errors = []
    for resource in ("CPU", "DISK"):
        try:
            resource_thresholds(resource)
        except ImproperlyConfigured as error:
            errors.append(Error(str(error), id="monitoring.E001"))
    mounts = settings.MONITORING_DISK_MOUNT_POINTS
    if not mounts or any(not mount.startswith("/") or len(mount) > 240 for mount in mounts):
        errors.append(Error(
            "MONITORING_DISK_MOUNT_POINTS must contain absolute mount paths of at most 240 characters.",
            id="monitoring.E002",
        ))
    return errors

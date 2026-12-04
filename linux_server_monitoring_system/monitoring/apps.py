from django.apps import AppConfig


class MonitoringConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "linux_server_monitoring_system.monitoring"

    def ready(self):
        from . import checks  # noqa: F401, PLC0415

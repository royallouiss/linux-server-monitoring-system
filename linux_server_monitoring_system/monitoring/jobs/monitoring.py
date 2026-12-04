from django.utils import timezone

from linux_server_monitoring_system.core.ssh import redact_ssh_password
from linux_server_monitoring_system.monitoring.services.monitoring import (
    MonitoringService,
)


class MonitoringError(RuntimeError):
    """A monitoring failure with a message safe to return to users."""


def monitoring_error_message(error):
    if isinstance(error, MonitoringError):
        return str(error)
    return "Monitoring could not collect telemetry."


class MonitoringJob:
    @staticmethod
    def run(server):
        check_time = timezone.now()

        try:
            with MonitoringService.for_server(server) as service:
                service.collect()
        except Exception as error:
            message = (
                redact_ssh_password(str(error), server.password)
                if isinstance(error, RuntimeError)
                else "Monitoring could not collect telemetry."
            )
            message = message or "Monitoring failed."
            server.status = "DOWN"
            server.last_check_at = check_time
            server.last_error = message

            server.save(
                update_fields=[
                    "status",
                    "last_check_at",
                    "last_error",
                ]
            )

            raise MonitoringError(message) from None

        server.status = "UP"
        server.last_check_at = check_time
        server.last_success_at = check_time
        server.last_error = ""

        server.save(
            update_fields=[
                "status",
                "last_check_at",
                "last_success_at",
                "last_error",
            ]
        )

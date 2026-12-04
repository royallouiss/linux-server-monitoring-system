from django.utils import timezone

from linux_server_monitoring_system.core.ssh import redact_ssh_password
from linux_server_monitoring_system.monitoring.alerts import record_observation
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
                readings = service.collect()
        except Exception as error:
            message = (
                redact_ssh_password(str(error), server.password)
                if isinstance(error, RuntimeError)
                else "Monitoring could not collect telemetry."
            )
            message = message or "Monitoring failed."
            if isinstance(error, RuntimeError):
                record_observation(server, check_time, online=False, message=message)

            raise MonitoringError(message) from None

        record_observation(server, check_time, online=True, readings=readings)

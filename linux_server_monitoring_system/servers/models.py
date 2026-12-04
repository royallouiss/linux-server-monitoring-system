from django.core.validators import MaxValueValidator
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone

from linux_server_monitoring_system.core.ssh import redact_ssh_password

from .credentials import EncryptedPasswordField


class Server(models.Model):
    OPERATING_SYSTEM_CHOICES = [
        ("UBUNTU", "Ubuntu"),
        ("DEBIAN", "Debian"),
        ("CENTOS", "CentOS"),
        ("ROCKY", "Rocky Linux"),
        ("AMAZON", "Amazon Linux"),
    ]

    STATUS_CHOICES = [
        ("UNKNOWN", "Unknown"),
        ("UP", "Up"),
        ("DOWN", "Down"),
    ]

    server_name = models.CharField(
        max_length=100,
        help_text="Human-readable name of the server.",
    )

    hostname = models.CharField(
        max_length=255,
        unique=True,
        help_text="Hostname or IP address of the server.",
    )

    ssh_port = models.PositiveIntegerField(
        default=22,
        validators=[
            MinValueValidator(1),
            MaxValueValidator(65535),
        ],
        help_text="SSH port number.",
    )

    username = models.CharField(
        max_length=100,
        help_text="Username used for SSH authentication.",
    )

    password = EncryptedPasswordField(
        max_length=255,
        serialize=False,
        help_text="Password used for SSH authentication.",
    )

    operating_system = models.CharField(
        max_length=20,
        choices=OPERATING_SYSTEM_CHOICES,
        default="UBUNTU",
        help_text="Operating system running on the server.",
    )

    description = models.TextField(
        blank=True,
        help_text="Optional notes about the server.",
    )

    is_active = models.BooleanField(
        default=True,
        help_text="Whether monitoring is enabled for this server.",
    )

    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default="UNKNOWN",
        help_text="Current monitoring status of the server.",
    )

    last_check_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When monitoring was last attempted.",
    )

    last_success_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When monitoring last succeeded.",
    )

    last_error = models.TextField(
        blank=True,
        default="",
        help_text="Error from the latest failed monitoring attempt.",
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    def __str__(self):
        return self.server_name

    def ssh_identity_changed(self, values):
        return any(
            values.get(field, getattr(self, field)) != getattr(self, field)
            for field in ("hostname", "ssh_port", "username")
        )

    @property
    def safe_last_error(self):
        return redact_ssh_password(self.last_error, self.password)


class Alert(models.Model):
    class Kind(models.TextChoices):
        MANUAL = "MANUAL", "Manual"
        OFFLINE = "OFFLINE", "Server offline"
        CPU = "CPU", "CPU threshold"
        DISK = "DISK", "Disk threshold"

    class Resolution(models.TextChoices):
        RECOVERED = "RECOVERED", "Condition recovered"
        MANUAL = "MANUAL", "Manually resolved"
        SUPERSEDED = "SUPERSEDED", "Duplicate consolidated"

    class Severity(models.TextChoices):
        INFO = "INFO", "Info"
        WARNING = "WARNING", "Warning"
        CRITICAL = "CRITICAL", "Critical"

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        ACKNOWLEDGED = "ACKNOWLEDGED", "Acknowledged"
        RESOLVED = "RESOLVED", "Resolved"

    OPEN_STATUSES = (Status.ACTIVE, Status.ACKNOWLEDGED)

    server = models.ForeignKey(
        Server,
        on_delete=models.CASCADE,
        related_name="alerts",
        help_text="The server associated with this alert.",
    )
    kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.MANUAL)
    mount_point = models.CharField(max_length=255, blank=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    resolution = models.CharField(max_length=16, choices=Resolution.choices, blank=True)
    title = models.CharField(
        max_length=200,
        help_text="Summary of the alert issue.",
    )
    message = models.TextField(
        blank=True,
        help_text="Detailed alert description or diagnostic log.",
    )
    severity = models.CharField(
        max_length=20,
        choices=Severity.choices,
        default=Severity.WARNING,
        help_text="Severity level of the alert.",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
        help_text="Current state of the alert.",
    )
    is_read = models.BooleanField(
        default=False,
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
    )
    resolved_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Timestamp when the alert was marked resolved.",
    )

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["server", "kind", "mount_point"],
                condition=models.Q(
                    kind__in=["OFFLINE", "CPU", "DISK"],
                    status__in=["ACTIVE", "ACKNOWLEDGED"],
                ),
                name="unique_open_monitored_alert",
            ),
        ]

    def __str__(self):
        return f"[{self.severity}] {self.server.server_name}: {self.title}"

    @property
    def safe_message(self):
        return redact_ssh_password(self.message, self.server.password)

    @classmethod
    def acknowledge(cls, alerts):
        return alerts.filter(status=cls.Status.ACTIVE).update(
            status=cls.Status.ACKNOWLEDGED,
            acknowledged_at=timezone.now(),
            is_read=True,
        )

    @classmethod
    def resolve_manually(cls, alerts):
        return alerts.filter(kind=cls.Kind.MANUAL, status__in=cls.OPEN_STATUSES).update(
            status=cls.Status.RESOLVED,
            resolved_at=timezone.now(),
            resolution=cls.Resolution.MANUAL,
        )

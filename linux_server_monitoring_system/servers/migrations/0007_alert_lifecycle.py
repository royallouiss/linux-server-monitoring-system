from django.db import migrations
from django.db import models
from django.utils import timezone


def classify_legacy_alerts(apps, schema_editor):
    alert = apps.get_model("servers", "Alert")
    alerts = alert.objects.using(schema_editor.connection.alias)
    legacy = alerts.filter(title="SSH Connection Failed", severity="CRITICAL")
    seen = set()
    now = timezone.now()
    open_alerts = legacy.filter(status__in=["ACTIVE", "ACKNOWLEDGED"]).order_by(
        "server_id", "status", "-created_at", "-pk",
    )
    for alert_id, server_id in open_alerts.values_list("pk", "server_id").iterator():
        if server_id in seen:
            alerts.filter(pk=alert_id).update(
                status="RESOLVED", resolved_at=now, resolution="SUPERSEDED",
            )
        seen.add(server_id)
    legacy.update(kind="OFFLINE")


class Migration(migrations.Migration):
    dependencies = [("servers", "0006_encrypt_ssh_password_storage")]

    operations = [
        migrations.AddField(
            model_name="alert",
            name="kind",
            field=models.CharField(
                choices=[
                    ("MANUAL", "Manual"),
                    ("OFFLINE", "Server offline"),
                    ("CPU", "CPU threshold"),
                    ("DISK", "Disk threshold"),
                ],
                default="MANUAL",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="alert", name="mount_point",
            field=models.CharField(blank=True, max_length=255),
        ),
        migrations.AddField(
            model_name="alert", name="acknowledged_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="alert", name="resolution",
            field=models.CharField(
                blank=True, max_length=16,
                choices=[
                    ("RECOVERED", "Condition recovered"),
                    ("MANUAL", "Manually resolved"),
                    ("SUPERSEDED", "Duplicate consolidated"),
                ],
            ),
        ),
        migrations.RunPython(classify_legacy_alerts),
        migrations.AddConstraint(
            model_name="alert",
            constraint=models.UniqueConstraint(
                fields=["server", "kind", "mount_point"],
                condition=models.Q(
                    kind__in=["OFFLINE", "CPU", "DISK"],
                    status__in=["ACTIVE", "ACKNOWLEDGED"],
                ),
                name="unique_open_monitored_alert",
            ),
        ),
    ]

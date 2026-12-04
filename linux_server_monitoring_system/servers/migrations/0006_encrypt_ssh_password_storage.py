from django.db import migrations

from linux_server_monitoring_system.servers.credentials import EncryptedPasswordField


class Migration(migrations.Migration):
    dependencies = [("servers", "0005_alert_is_read")]

    operations = [
        migrations.AlterField(
            model_name="server",
            name="password",
            field=EncryptedPasswordField(
                max_length=255,
                serialize=False,
                help_text="Password used for SSH authentication.",
            ),
        ),
        # Narrowing the column could truncate valid ciphertext after rollout.
        migrations.RunPython(migrations.RunPython.noop),
    ]

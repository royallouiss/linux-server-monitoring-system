from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db import connection
from django.db import transaction
from django.db.migrations.recorder import MigrationRecorder
from django.views.decorators.debug import sensitive_variables

from linux_server_monitoring_system.servers.credentials import CIPHERTEXT_PREFIX
from linux_server_monitoring_system.servers.credentials import decrypt_password
from linux_server_monitoring_system.servers.credentials import encrypt_password
from linux_server_monitoring_system.servers.credentials import password_cipher
from linux_server_monitoring_system.servers.models import Server


class Command(BaseCommand):
    help = "Count legacy SSH credentials, or encrypt them in place with --apply."
    requires_migrations_checks = True

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        apply = options["apply"]
        try:
            pending = self._scan(apply)
        except ImproperlyConfigured as error:
            raise CommandError(str(error)) from None
        action = "Encrypted legacy SSH credentials" if apply else "Legacy SSH credentials found"
        self.stdout.write(f"{action}: {pending}")

    @sensitive_variables()
    @transaction.atomic
    def _scan(self, apply):
        schema_migration = ("servers", "0006_encrypt_ssh_password_storage")
        if apply and schema_migration not in MigrationRecorder(connection).applied_migrations():
            raise CommandError("Apply the SSH credential storage schema migration before rewriting credentials.")
        table = connection.ops.quote_name(Server._meta.db_table)
        cipher = password_cipher()
        pending = 0
        with connection.cursor() as cursor:
            lock = " FOR UPDATE" if apply else ""
            cursor.execute(f'SELECT "id", "password" FROM {table} ORDER BY "id"{lock}')  # noqa: S608
            for server_id, value in cursor.fetchall():
                if not value:
                    continue
                if value.startswith(CIPHERTEXT_PREFIX):
                    decrypt_password(value, cipher)
                    continue
                pending += 1
                if apply:
                    cursor.execute(
                        f'UPDATE {table} SET "password" = %s WHERE "id" = %s',  # noqa: S608
                        [encrypt_password(value, cipher), server_id],
                    )
        return pending

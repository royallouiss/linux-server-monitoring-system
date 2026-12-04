from django.core.management.base import BaseCommand

from linux_server_monitoring_system.core.ssh import SSHService
from linux_server_monitoring_system.core.ssh import redact_ssh_password
from linux_server_monitoring_system.servers.models import Server


def terminal_text(value):
    return "".join(character if character.isprintable() else " " for character in value)


class Command(BaseCommand):
    help = "Test SSH connection to a registered server."

    def handle(self, *args, **options):
        self.stdout.write(self.style.NOTICE("Testing SSH connection..."))

        # Get the first registered server
        server = Server.objects.first()

        if not server:
            self.stdout.write(
                self.style.ERROR("No server found in the database.")
            )
            return

        # Display server information
        self.stdout.write(f"Server : {terminal_text(server.server_name)}")
        self.stdout.write(f"Host   : {terminal_text(server.hostname)}")
        self.stdout.write(f"User   : {terminal_text(server.username)}")
        self.stdout.write(f"Port   : {server.ssh_port}")

        with SSHService() as ssh:
            success, message = ssh.connect(
                hostname=server.hostname,
                port=server.ssh_port,
                username=server.username,
                password=server.password,
            )
            if not success:
                self.stdout.write(self.style.ERROR(message))
                return
            self.stdout.write(self.style.SUCCESS(message))
            success, output = ssh.execute_command("hostname")
        output = redact_ssh_password(terminal_text(output), server.password)

        if success:
            self.stdout.write(
                self.style.SUCCESS(f"Hostname : {output}")
            )
        else:
            self.stdout.write(
                self.style.ERROR(output)
            )

        self.stdout.write(
            self.style.SUCCESS("SSH connection closed.")
        )

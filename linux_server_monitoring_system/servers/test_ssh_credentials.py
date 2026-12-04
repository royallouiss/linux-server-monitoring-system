from io import StringIO
from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.urls import reverse
from rest_framework.test import APIClient

from linux_server_monitoring_system.servers.credentials import CIPHERTEXT_PREFIX
from linux_server_monitoring_system.servers.models import Alert
from linux_server_monitoring_system.servers.models import Server
from linux_server_monitoring_system.users.models import User

pytestmark = pytest.mark.django_db


def read_storage(server):
    with connection.cursor() as cursor:
        cursor.execute("SELECT password FROM servers_server WHERE id = %s", [server.pk])
        return cursor.fetchone()[0]


def set_legacy_password(server, plaintext):
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE servers_server SET password = %s WHERE id = %s", [plaintext, server.pk],
        )


@pytest.fixture
def server():
    return Server.objects.create(
        server_name="SSH fixture",
        hostname="ssh.example.test",
        username="monitor",
        password="sample-" + "x" * 240,
    )


def test_password_is_encrypted_on_create_save_and_queryset_update(server):
    plaintext = server.password
    first = read_storage(server)
    assert first.startswith(CIPHERTEXT_PREFIX)
    assert plaintext not in first
    server.refresh_from_db()
    assert server.password == plaintext
    server.save()
    second = read_storage(server)
    assert second != first
    server.refresh_from_db()
    assert server.password == plaintext
    Server.objects.filter(pk=server.pk).update(password="replacement-fixture-password")
    assert read_storage(server).startswith(CIPHERTEXT_PREFIX)
    server.refresh_from_db()
    assert server.password == "replacement-fixture-password"


def test_backfill_is_dry_run_by_default_and_idempotent(server, settings):
    set_legacy_password(server, "legacy-fixture-password")
    server.refresh_from_db()
    assert server.password == "legacy-fixture-password"
    result = StringIO()
    call_command("encrypt_ssh_passwords", stdout=result)
    assert result.getvalue().strip() == "Legacy SSH credentials found: 1"
    assert read_storage(server) == "legacy-fixture-password"
    call_command("encrypt_ssh_passwords", "--apply", stdout=result)
    ciphertext = read_storage(server)
    assert ciphertext.startswith(CIPHERTEXT_PREFIX)
    call_command("encrypt_ssh_passwords", "--apply", stdout=result)
    assert read_storage(server) == ciphertext
    settings.SSH_ALLOW_LEGACY_PLAINTEXT = False
    server.refresh_from_db()
    assert server.password == "legacy-fixture-password"
    assert "legacy-fixture-password" not in result.getvalue()


def test_encryption_fails_closed_with_missing_or_wrong_key(server, settings):
    settings.SSH_PASSWORD_ENCRYPTION_KEY = Fernet.generate_key().decode("ascii")
    with pytest.raises(ImproperlyConfigured, match="could not be decrypted"):
        server.refresh_from_db()
    settings.SSH_PASSWORD_ENCRYPTION_KEY = ""
    with pytest.raises(ImproperlyConfigured, match="valid SSH password encryption key"):
        Server.objects.filter(pk=server.pk).update(password="new-fixture-password")


def test_token_like_password_is_round_tripped_as_plaintext(server):
    password = CIPHERTEXT_PREFIX + "test-literal-value"
    Server.objects.filter(pk=server.pk).update(password=password)
    assert read_storage(server) != password
    server.refresh_from_db()
    assert server.password == password


def test_backfill_rolls_back_when_existing_ciphertext_cannot_be_verified(server):
    set_legacy_password(server, "legacy-fixture-password")
    invalid = Server.objects.create(
        server_name="Invalid token fixture", hostname="invalid.example.test",
    )
    set_legacy_password(invalid, CIPHERTEXT_PREFIX + "invalid-fixture-token")
    with pytest.raises(CommandError, match="could not be decrypted"):
        call_command("encrypt_ssh_passwords", "--apply", stdout=StringIO())
    assert read_storage(server) == "legacy-fixture-password"


def test_backfill_refuses_to_write_without_storage_migration(server):
    set_legacy_password(server, "legacy-fixture-password")
    with (
        patch("django.db.migrations.recorder.MigrationRecorder.applied_migrations", return_value={}),
        pytest.raises(CommandError, match="schema migration"),
    ):
        call_command("encrypt_ssh_passwords", "--apply", stdout=StringIO())
    assert read_storage(server) == "legacy-fixture-password"


def test_admin_does_not_echo_password_and_blank_edit_keeps_it(admin_client, server):
    plaintext = server.password
    server.last_error = f"Legacy diagnostic: {plaintext}"
    server.save(update_fields=["last_error"])
    alert = Alert.objects.create(server=server, title="Diagnostic", message=server.last_error)
    url = reverse("admin:servers_server_change", args=[server.pk])
    for page in (url, reverse("admin:index"), reverse("admin:servers_alert_change", args=[alert.pk])):
        response = admin_client.get(page)
        assert response.status_code == 200
        assert plaintext.encode() not in response.content
        assert read_storage(server).encode() not in response.content
    data = {
        "server_name": "Renamed SSH fixture",
        "hostname": server.hostname,
        "username": server.username,
        "ssh_port": server.ssh_port,
        "password": "",
        "operating_system": server.operating_system,
        "status": server.status,
        "is_active": "on",
    }
    rejected = admin_client.post(url, {**data, "hostname": "other.example.test"})
    assert rejected.status_code == 200
    assert "password" in rejected.context["adminform"].form.errors
    response = admin_client.post(url, data)
    assert response.status_code == 302
    server.refresh_from_db()
    assert server.server_name == "Renamed SSH fixture"
    assert server.password == plaintext


def test_api_requires_new_password_to_change_ssh_identity(server, user):
    user.role = User.Role.OPERATOR
    client = APIClient()
    client.force_authenticate(user)
    url = f"/api/servers/{server.pk}/"
    for change in ({"hostname": "other.example.test"}, {"ssh_port": 2222}, {"username": "new-user"}):
        response = client.patch(url, change, format="json")
        assert response.status_code == 400
        assert "password" in response.json()
    server.refresh_from_db()
    assert server.hostname == "ssh.example.test"
    assert client.patch(
        url, {"hostname": "other.example.test", "password": "new-fixture-password"}, format="json",
    ).status_code == 200
    server.refresh_from_db()
    assert server.hostname == "other.example.test"
    assert server.password == "new-fixture-password"

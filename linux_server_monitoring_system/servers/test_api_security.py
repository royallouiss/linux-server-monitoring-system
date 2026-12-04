from unittest.mock import patch

import pytest
from rest_framework.test import APIClient

from linux_server_monitoring_system.servers.models import Alert
from linux_server_monitoring_system.servers.models import Server
from linux_server_monitoring_system.users.models import User
from linux_server_monitoring_system.users.tests.factories import UserFactory

pytestmark = pytest.mark.django_db


@pytest.fixture
def server():
    return Server.objects.create(
        server_name="Test server",
        hostname="monitor.example.test",
        username="monitor",
        password="test-ssh-secret",
    )


@pytest.mark.parametrize(
    ("role", "read", "operate", "admin"),
    [
        (User.Role.ADMIN, True, True, True),
        (User.Role.OPERATOR, True, True, False),
        (User.Role.VIEWER, True, False, False),
        ("anonymous", False, False, False),
        ("superuser", True, True, True),
    ],
)
def test_monitoring_api_role_matrix(server, role, read, operate, admin):
    client = APIClient()
    if role == "superuser":
        client.force_authenticate(UserFactory(is_superuser=True, is_staff=True))
    elif role != "anonymous":
        client.force_authenticate(UserFactory(role=role))

    alert = Alert.objects.create(server=server, title="Existing alert")
    server_url = f"/api/servers/{server.pk}/"
    alert_url = f"/api/alerts/{alert.pk}/"
    new_server = {
        "server_name": "New server",
        "hostname": "new.example.test",
        "username": "monitor",
        "password": "another-test-secret",
    }
    for url in (
        "/api/servers/",
        server_url,
        "/api/dashboard/stats/",
        "/api/servers/fleet-metrics/",
        f"{server_url}metrics/",
        f"{server_url}metrics/cpu_usage/",
        f"/api/monitoring/servers/{server.pk}/metrics/",
        "/api/alerts/",
        alert_url,
    ):
        assert client.get(url).status_code == (200 if read else 403), url

    assert client.post("/api/servers/", new_server).status_code == (201 if operate else 403)
    assert client.put(server_url, {
        "server_name": server.server_name,
        "hostname": server.hostname,
        "username": server.username,
    }).status_code == (200 if operate else 403)
    assert client.patch(server_url, {"description": "Updated"}).status_code == (
        200 if operate else 403
    )
    with (
        patch("linux_server_monitoring_system.servers.api.views.SSHService") as ssh,
        patch("linux_server_monitoring_system.servers.api.views.MonitoringJob.run") as run,
    ):
        client_ssh = ssh.return_value.__enter__.return_value
        client_ssh.connect.return_value = (True, "Connected")
        client_ssh.execute_command.return_value = (True, "remote-host")
        assert client.post(f"{server_url}test_connection/").status_code == (
            200 if operate else 403
        )
        assert client.post(f"{server_url}collect_metrics/").status_code == (
            200 if operate else 403
        )
        assert ssh.called == operate
        assert run.called == operate

    new_alert = {"server": server.pk, "title": "New alert"}
    assert client.post("/api/alerts/", new_alert).status_code == (201 if admin else 403)
    assert client.put(alert_url, new_alert).status_code == (200 if admin else 403)
    assert client.patch(alert_url, {"title": "Updated"}).status_code == (
        200 if admin else 403
    )
    assert client.post("/api/alerts/mark-read/").status_code == (200 if admin else 403)
    assert client.post(f"{alert_url}acknowledge/").status_code == (200 if admin else 403)
    assert client.post(f"{alert_url}resolve/").status_code == (200 if admin else 403)
    alert.refresh_from_db()
    assert (alert.status == Alert.Status.RESOLVED) == admin
    assert alert.is_read == admin
    assert client.delete(alert_url).status_code == (204 if admin else 403)
    assert client.delete(server_url).status_code == (204 if admin else 403)


@pytest.mark.parametrize("role", [User.Role.OPERATOR, User.Role.VIEWER])
def test_alert_reads_do_not_write_for_read_only_alert_roles(server, role):
    server.status = "DOWN"
    server.save(update_fields=["status"])
    client = APIClient()
    client.force_authenticate(UserFactory(role=role))
    assert client.get("/api/alerts/").status_code == 200
    assert not Alert.objects.filter(server=server).exists()


def test_server_registration_requires_credentials_and_ignores_health_fields(server):
    client = APIClient()
    client.force_authenticate(UserFactory(role=User.Role.OPERATOR))
    payload = {
        "server_name": "New server",
        "hostname": "new.example.test",
        "username": "monitor",
    }
    url = "/api/servers/"
    assert "password" in client.post(url, payload).json()
    assert "password" in client.post(url, {**payload, "password": "  "}).json()
    invalid = client.post(url, {**payload, "username": "", "password": "test-secret"})
    assert invalid.status_code == 400
    assert "username" in invalid.json()

    health = {
        "status": "UP",
        "last_error": "Injected",
        "last_check_at": "2020-01-01T00:00:00Z",
        "last_success_at": "2020-01-01T00:00:00Z",
        "created_at": "2020-01-01T00:00:00Z",
        "updated_at": "2020-01-01T00:00:00Z",
    }
    result = client.post(url, {**payload, **health, "password": " padded-test-secret "})
    assert result.status_code == 201
    assert "password" not in result.json()
    created = Server.objects.get(pk=result.json()["id"])
    assert created.password == " padded-test-secret "

    result = client.patch(f"{url}{server.pk}/", health)
    assert result.status_code == 200
    assert "password" not in result.json()
    server.refresh_from_db()
    assert server.password == "test-ssh-secret"
    for item in (created, server):
        assert item.status == "UNKNOWN"
        assert item.last_error == ""
        assert item.last_check_at is None
        assert item.last_success_at is None
        assert item.created_at.year != 2020
        assert item.updated_at.year != 2020


def test_ssh_diagnostics_do_not_echo_password(server):
    message = f"SSH diagnostic contained {server.password}"
    server.last_error = message
    server.save(update_fields=["last_error"])
    alert = Alert.objects.create(server=server, title="Diagnostic", message=message)
    client = APIClient()
    client.force_authenticate(UserFactory(role=User.Role.OPERATOR))
    server_url = f"/api/servers/{server.pk}/"
    with (
        patch("linux_server_monitoring_system.servers.api.views.SSHService") as ssh,
        patch(
            "linux_server_monitoring_system.servers.api.views.MonitoringJob.run",
            side_effect=RuntimeError(message),
        ),
    ):
        ssh.return_value.__enter__.return_value.connect.return_value = (False, message)
        responses = [
            client.get(server_url),
            client.get(f"/api/monitoring/servers/{server.pk}/"),
            client.get(f"/api/alerts/{alert.pk}/"),
            client.post(f"{server_url}test_connection/"),
            client.post(f"{server_url}collect_metrics/"),
        ]
    assert [response.status_code for response in responses] == [200, 200, 200, 200, 400]
    assert all(server.password.encode() not in response.content for response in responses)
    assert responses[-1].json()["message"] == "Monitoring could not collect telemetry."


def test_browsable_api_does_not_echo_a_rejected_registration_password():
    client = APIClient()
    client.force_authenticate(UserFactory(role=User.Role.OPERATOR))
    password = "invalid-registration-test-secret"
    response = client.post(
        "/api/servers/",
        {"password": password},
        headers={"Accept": "text/html"},
    )
    assert response.status_code == 400
    assert password.encode() not in response.content
    assert b'type="password"' in response.content

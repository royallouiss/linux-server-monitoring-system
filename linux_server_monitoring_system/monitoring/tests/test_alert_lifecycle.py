from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import timedelta
from importlib import import_module
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock
from unittest.mock import patch

import pytest
from django.apps import apps
from django.db import IntegrityError
from django.db import connection
from django.db import connections
from django.db import transaction
from django.utils import timezone
from rest_framework.test import APIClient

from linux_server_monitoring_system.monitoring.alerts import record_observation
from linux_server_monitoring_system.monitoring.checks import alert_configuration_check
from linux_server_monitoring_system.monitoring.jobs.monitoring import MonitoringError
from linux_server_monitoring_system.monitoring.jobs.monitoring import MonitoringJob
from linux_server_monitoring_system.monitoring.services.monitoring import MonitoringService
from linux_server_monitoring_system.monitoring.models import MetricSample
from linux_server_monitoring_system.servers.models import Alert
from linux_server_monitoring_system.servers.models import Server
from linux_server_monitoring_system.users.models import User

pytestmark = pytest.mark.django_db


@pytest.fixture
def server():
    return Server.objects.create(server_name="Monitored fixture", hostname="monitored.example.test")


def observe(server, *, online=True, cpu=None, disk=None):
    server.refresh_from_db(fields=["last_check_at"])
    when = (
        server.last_check_at + timedelta(seconds=1)
        if server.last_check_at else timezone.now()
    )
    record_observation(server, when, online=online, readings={"cpu": cpu, "disk": disk or {}})


def test_job_fails_recovers_and_preserves_offline_incidents(server):
    target = "linux_server_monitoring_system.monitoring.jobs.monitoring.MonitoringService.for_server"
    with patch(target, side_effect=RuntimeError("SSH unavailable.")):
        for _ in range(2):
            with pytest.raises(MonitoringError, match="SSH unavailable"):
                MonitoringJob.run(server)
    first = server.alerts.get(kind=Alert.Kind.OFFLINE)
    assert first.status == Alert.Status.ACTIVE
    assert first.severity == Alert.Severity.CRITICAL

    assert Alert.acknowledge(server.alerts.filter(pk=first.pk)) == 1
    with patch(target, return_value=nullcontext(Mock(collect=Mock(return_value=None)))):
        MonitoringJob.run(server)
    server.refresh_from_db()
    first.refresh_from_db()
    assert server.status == "UP"
    assert first.status == Alert.Status.RESOLVED
    assert first.resolution == Alert.Resolution.RECOVERED
    assert first.acknowledged_at is not None
    assert first.resolved_at >= first.acknowledged_at

    with patch(target, side_effect=RuntimeError("SSH unavailable.")):
        with pytest.raises(MonitoringError):
            MonitoringJob.run(server)
    assert server.alerts.filter(kind=Alert.Kind.OFFLINE).count() == 2
    assert server.alerts.get(kind=Alert.Kind.OFFLINE, status=Alert.Status.ACTIVE).pk != first.pk


def test_cpu_threshold_boundaries_and_hysteresis(server, settings):
    settings.ALERT_CPU_THRESHOLD = "90"
    settings.ALERT_CPU_RECOVERY_THRESHOLD = "85"
    observe(server, cpu="90")
    assert not server.alerts.exists()
    observe(server, cpu="90.01")
    cpu = server.alerts.get(kind=Alert.Kind.CPU)
    Alert.acknowledge(server.alerts.filter(pk=cpu.pk))
    for reading in ("99", "90", "85.01", None, "NaN", "-1", "101", True):
        observe(server, cpu=reading)
        cpu.refresh_from_db()
        assert cpu.status == Alert.Status.ACKNOWLEDGED
    observe(server, cpu="85")
    cpu.refresh_from_db()
    assert cpu.status == Alert.Status.RESOLVED
    assert cpu.resolution == Alert.Resolution.RECOVERED
    observe(server, cpu="92")
    assert server.alerts.filter(kind=Alert.Kind.CPU).count() == 2


def test_disk_mounts_recover_independently_and_missing_mount_remains_open(server, settings):
    settings.ALERT_DISK_THRESHOLD = "90"
    settings.ALERT_DISK_RECOVERY_THRESHOLD = "85"
    observe(server, disk={"/": 91, "/data": 99, "/archive": 90})
    assert set(server.alerts.values_list("mount_point", flat=True)) == {"/", "/data"}
    observe(server, disk={"/": 85, "/archive": 20})
    assert server.alerts.get(mount_point="/").status == Alert.Status.RESOLVED
    assert server.alerts.get(mount_point="/data").status == Alert.Status.ACTIVE
    observe(server, disk={"/data": "invalid"})
    assert server.alerts.get(mount_point="/data").status == Alert.Status.ACTIVE
    observe(server, disk={"/data": 84})
    assert server.alerts.get(mount_point="/data").status == Alert.Status.RESOLVED


def test_stale_check_cannot_reverse_newer_recovery(server):
    when = timezone.now()
    record_observation(server, when, online=False)
    record_observation(server, when + timedelta(seconds=2), online=True)
    record_observation(server, when + timedelta(seconds=1), online=False)
    server.refresh_from_db()
    assert server.status == "UP"
    assert server.alerts.get().status == Alert.Status.RESOLVED


def test_alert_failure_does_not_rollback_health_or_mark_server_offline(server, caplog):
    with patch(
        "linux_server_monitoring_system.monitoring.alerts._check_threshold",
        side_effect=IntegrityError("simulated internal database error"),
    ):
        observe(server, cpu=99)
    server.refresh_from_db()
    assert server.status == "UP"
    assert server.last_error == ""
    assert not server.alerts.exists()
    assert "Alert processing failed" in caplog.text
    assert "internal database error" not in caplog.text


def test_unusable_telemetry_does_not_change_existing_conditions(server):
    observe(server, cpu=99)
    target = "linux_server_monitoring_system.monitoring.jobs.monitoring.MonitoringService.for_server"
    with patch(target, side_effect=ValueError("Invalid CPU counters.")):
        with pytest.raises(MonitoringError, match="could not collect telemetry"):
            MonitoringJob.run(server)
    server.refresh_from_db()
    assert server.status == "UP"
    assert server.alerts.get(kind=Alert.Kind.CPU).status == Alert.Status.ACTIVE
    assert not server.alerts.filter(kind=Alert.Kind.OFFLINE).exists()


def test_completed_collection_uses_valid_readings_without_manufacturing_cpu_recovery(server):
    observe(server, cpu=99)
    service = MonitoringService(
        server=server,
        cpu_collector=Mock(collect=Mock(return_value={"usage_percent": "NaN"})),
        memory_collector=Mock(collect=Mock(return_value={
            "memory": {"used_bytes": 1, "available_bytes": 3, "usage_percent": 25},
            "swap": {"usage_percent": 0},
        })),
        disk_collector=Mock(collect=Mock(return_value={"/data": {"usage_percent": 95}})),
        network_collector=Mock(collect=Mock(return_value={})),
    )
    with patch.object(MonitoringService, "for_server", return_value=nullcontext(service)):
        MonitoringJob.run(server)
    assert server.alerts.get(kind=Alert.Kind.CPU).status == Alert.Status.ACTIVE
    assert server.alerts.get(kind=Alert.Kind.DISK, mount_point="/data").status == Alert.Status.ACTIVE
    assert MetricSample.objects.filter(server=server, metric_name="disk_usage:/data").exists()
    assert not MetricSample.objects.filter(server=server, metric_name="cpu_usage").exists()


def test_admin_get_never_creates_updates_or_resolves_alerts(server, user):
    user.role = User.Role.ADMIN
    client = APIClient()
    client.force_authenticate(user)
    server.status = "DOWN"
    server.last_error = "Current SSH error."
    server.save(update_fields=["status", "last_error"])
    response = client.get("/api/alerts/")
    assert response.status_code == 200
    assert not server.alerts.exists()
    existing = Alert.objects.create(
        server=server, kind=Alert.Kind.OFFLINE, title="SSH Connection Failed",
        message="Stored detail.", severity=Alert.Severity.CRITICAL,
    )
    for current in ("DOWN", "UP"):
        server.status = current
        server.save(update_fields=["status"])
        for endpoint in ("/api/alerts/", f"/api/alerts/{existing.pk}/", "/api/dashboard/stats/"):
            assert client.get(endpoint).status_code == 200
        existing.refresh_from_db()
        assert existing.message == "Stored detail."
        assert existing.status == Alert.Status.ACTIVE
        assert not existing.is_read


def test_acknowledge_does_not_manually_resolve_an_automatic_alert(server, user):
    observe(server, cpu=95)
    alert = server.alerts.get()
    client = APIClient()
    user.role = User.Role.ADMIN
    client.force_authenticate(user)
    url = f"/api/alerts/{alert.pk}/"
    for _ in range(2):
        response = client.post(f"{url}acknowledge/")
        assert response.status_code == 200
        assert response.json()["status"] == Alert.Status.ACKNOWLEDGED
    assert client.get("/api/alerts/", {"status": "OPEN"}).json()[0]["id"] == alert.pk
    assert client.post(f"{url}resolve/").status_code == 409
    assert client.patch(url, {"status": "RESOLVED"}).status_code == 400
    observe(server, cpu=80)
    assert client.post(f"{url}acknowledge/").status_code == 409
    alert.refresh_from_db()
    assert alert.resolution == Alert.Resolution.RECOVERED


def test_database_unique_constraint_includes_acknowledged_incidents(server):
    fields = {"server": server, "kind": Alert.Kind.DISK, "title": "Disk", "mount_point": "/data"}
    Alert.objects.create(**fields, status=Alert.Status.ACKNOWLEDGED)
    with pytest.raises(IntegrityError), transaction.atomic():
        Alert.objects.create(**fields)
    Alert.objects.create(**fields, status=Alert.Status.RESOLVED)


def test_legacy_migration_consolidates_open_duplicates_without_rewriting_resolved_history(server):
    old_recovery = timezone.now() - timedelta(days=1)
    common = {"server": server, "title": "SSH Connection Failed", "severity": Alert.Severity.CRITICAL}
    historic = Alert.objects.create(**common, status=Alert.Status.RESOLVED, resolved_at=old_recovery)
    survivor = Alert.objects.create(**common, status=Alert.Status.ACKNOWLEDGED)
    duplicate = Alert.objects.create(**common, message="Original failed check.")
    unrelated = Alert.objects.create(server=server, title="Manual incident")
    migration = import_module(
        "linux_server_monitoring_system.servers.migrations.0007_alert_lifecycle",
    )
    migration.classify_legacy_alerts(apps, SimpleNamespace(connection=connection))

    for alert in (historic, survivor, duplicate, unrelated):
        alert.refresh_from_db()
    assert historic.resolved_at == old_recovery
    assert historic.kind == Alert.Kind.OFFLINE
    assert survivor.status == Alert.Status.ACKNOWLEDGED
    assert survivor.resolved_at is None
    assert duplicate.status == Alert.Status.RESOLVED
    assert duplicate.resolution == Alert.Resolution.SUPERSEDED
    assert duplicate.message == "Original failed check."
    assert unrelated.kind == Alert.Kind.MANUAL
    assert server.alerts.count() == 4


@pytest.mark.django_db(transaction=True)
def test_concurrent_checks_create_one_open_offline_alert(server):
    barrier = Barrier(2)
    when = timezone.now()

    def fail_at(observed_at):
        try:
            worker_server = Server.objects.get(pk=server.pk)
            barrier.wait(timeout=5)
            record_observation(worker_server, observed_at, online=False)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(fail_at, when + timedelta(milliseconds=i)) for i in range(2)]
        for future in futures:
            future.result(timeout=10)

    assert server.alerts.filter(kind=Alert.Kind.OFFLINE, status=Alert.Status.ACTIVE).count() == 1


@pytest.mark.parametrize("trigger,recovery", [("NaN", "85"), ("101", "85"), ("90", "90"), ("90", "-1")])
def test_invalid_threshold_configuration_is_rejected(settings, trigger, recovery):
    settings.ALERT_CPU_THRESHOLD = trigger
    settings.ALERT_CPU_RECOVERY_THRESHOLD = recovery
    errors = alert_configuration_check(None)
    assert [error.id for error in errors] == ["monitoring.E001"]

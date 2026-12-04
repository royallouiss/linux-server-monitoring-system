from datetime import timedelta
from unittest.mock import patch

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from linux_server_monitoring_system.monitoring.models import MetricSample
from linux_server_monitoring_system.servers.models import Server

pytestmark = pytest.mark.django_db


@pytest.fixture
def dashboard(user):
    client = APIClient()
    client.force_authenticate(user)
    server = Server.objects.create(
        hostname="telemetry.example.test",
        server_name="Telemetry server",
        status="DOWN",
    )
    return client, server


def add_sample(server, timestamp, name, value, unit="percent"):
    return MetricSample.objects.create(
        server=server, timestamp=timestamp, metric_name=name, value=value, unit=unit,
    )


def test_network_rates_match_across_dashboard_apis(dashboard):
    client, server = dashboard
    timestamp = timezone.now()
    previous = timestamp - timedelta(seconds=30)
    add_sample(server, previous, "network_receive_rate:eth0", 0, "bytes_per_second")
    add_sample(server, previous, "network_transmit_rate:eth0", 0, "bytes_per_second")
    for name, value in (
        ("network_receive_rate:eth1", 8192),
        ("network_transmit_rate:eth0", 3072),
        ("network_receive_rate:eth0", 1536),
        ("network_transmit_rate:eth1", 16384),
    ):
        add_sample(server, timestamp, name, value, "bytes_per_second")

    detail = client.get(f"/api/servers/{server.pk}/").json()
    network = detail["latest_metrics"]["network"]
    assert network["interface"] == "eth0"
    assert network["raw_rate_unit"] == "B/s"
    assert network["rate_unit"] == "KiB/s"
    assert network["receive_rate"] == 1536
    assert network["receive_rate_kib_per_second"] == network["receive_rate_kbps"] == 1.5
    assert network["transmit_rate_kib_per_second"] == 3.0
    assert network["rx_delta_kib_per_second"] == 1.5

    for url in (f"/api/servers/{server.pk}/metrics/", "/api/servers/fleet-metrics/"):
        response = client.get(url, {"range": "1h"}).json()
        assert response["network_rate_unit"] == "KiB/s"
        assert response["network_rx"] == [0.0, 1.5]
        assert response["network_tx"] == [0.0, 3.0]

    activity = client.get("/api/dashboard/stats/").json()["recent_activity"]
    assert activity[0]["network_rx_kib_per_second"] == 1.5
    assert activity[0]["network_rate_unit"] == "KiB/s"


def test_history_uses_stored_readings_and_excludes_unrecorded_attempts(dashboard):
    client, server = dashboard
    now = timezone.now()
    earlier = now - timedelta(minutes=5)
    add_sample(server, earlier, "cpu_usage", 17)
    add_sample(server, earlier + timedelta(seconds=30), "cpu_usage", 26)
    server.last_check_at = now
    server.save(update_fields=["last_check_at"])
    response = client.get("/api/dashboard/stats/").json()
    assert response["offline_servers"] == 1
    rows = response["recent_activity"]
    assert len(rows) == 2
    assert [item["cpu_usage"] for item in rows] == [26, 17]
    assert [item["cpu_delta"] for item in rows] == [9, None]
    assert all(item["status"] == "RECORDED" for item in rows)
    assert all(item["result"] == "Metrics recorded" for item in rows)
    assert all(item["memory_usage"] is None for item in rows)
    assert all(item["network_rx_kib_per_second"] is None for item in rows)


def test_network_summary_preserves_counter_only_samples(dashboard):
    client, server = dashboard
    now = timezone.now()
    add_sample(server, now, "network_received_bytes:ens3", 4096, "bytes")
    add_sample(server, now, "network_transmitted_bytes:ens3", 1024, "bytes")
    network = client.get(f"/api/servers/{server.pk}/").json()["latest_metrics"]["network"]
    assert network["interface"] == "ens3"
    assert network["received_bytes"] == 4096
    assert network["transmitted_bytes"] == 1024


def test_network_delta_does_not_compare_a_missing_direction_with_zero(dashboard):
    client, server = dashboard
    now = timezone.now()
    previous = now - timedelta(seconds=30)
    add_sample(server, previous, "network_receive_rate:eth0", 0, "bytes_per_second")
    add_sample(server, now, "network_receive_rate:eth0", 1024, "bytes_per_second")
    add_sample(server, now, "network_transmit_rate:eth0", 2048, "bytes_per_second")
    network = client.get(f"/api/servers/{server.pk}/").json()["latest_metrics"]["network"]
    assert network["rx_delta_kib_per_second"] == 1.0
    assert network["tx_delta_kib_per_second"] == 0.0


@pytest.mark.parametrize("endpoint", [
    "/api/servers/{id}/metrics/",
    "/api/servers/{id}/metrics/cpu_usage/",
    "/api/monitoring/servers/{id}/metrics/",
    "/api/monitoring/servers/{id}/metrics/cpu_usage/",
])
def test_raw_metric_lists_are_bounded_and_stably_ordered(dashboard, endpoint):
    client, server = dashboard
    now = timezone.now()
    older = add_sample(server, now - timedelta(days=1), "cpu_usage", 12)
    first = add_sample(server, now, "cpu_usage", 23)
    newest = add_sample(server, now, "cpu_usage", 34)
    with patch("linux_server_monitoring_system.monitoring.api.serializers.RAW_SAMPLE_LIMIT", 2):
        response = client.get(endpoint.format(id=server.pk))
    assert response.status_code == 200
    assert [item["id"] for item in response.json()] == [newest.pk, first.pk]
    assert MetricSample.objects.filter(pk=older.pk).exists()


def test_chart_marks_fallback_readings_outside_requested_range(dashboard):
    client, server = dashboard
    add_sample(server, timezone.now() - timedelta(days=2), "cpu_usage", 12)
    response = client.get(f"/api/servers/{server.pk}/metrics/", {"range": "1h"}).json()
    assert response["outside_requested_range"] is True
    assert response["cpu"] == [12.0]


def test_server_list_reads_only_latest_metric_snapshots(dashboard):
    client, server = dashboard
    now = timezone.now()
    for days in range(5):
        add_sample(server, now - timedelta(days=days), "cpu_usage", 20 - days)
    with CaptureQueriesContext(connection) as queries:
        response = client.get("/api/servers/")
    assert response.status_code == 200
    metric_queries = [
        entry["sql"] for entry in queries if '"monitoring_metricsample"' in entry["sql"]
    ]
    assert len(metric_queries) == 2
    assert "LIMIT 2" in metric_queries[0]
    assert '"timestamp" IN' in metric_queries[1]
    assert response.json()[0]["latest_metrics"]["cpu"]["delta"] == 1.0

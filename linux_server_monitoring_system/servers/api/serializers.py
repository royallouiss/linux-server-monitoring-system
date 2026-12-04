from django.core.exceptions import ImproperlyConfigured
from rest_framework import serializers

from linux_server_monitoring_system.servers.credentials import password_cipher
from linux_server_monitoring_system.servers.models import Alert
from linux_server_monitoring_system.servers.models import Server


def _parse_disk_metrics(sample_dict):
    disk_usage = 0.0
    disk_used = 0
    disk_avail = 0
    disk_mount = "/"
    for key, val in sample_dict.items():
        if key.startswith("disk_usage:"):
            disk_usage = val
            disk_mount = key.split(":", 1)[1]
        elif key.startswith("disk_used:"):
            disk_used = int(val)
        elif key.startswith("disk_available:"):
            disk_avail = int(val)
    return {
        "mount_point": disk_mount,
        "usage_percent": round(disk_usage, 2),
        "used_bytes": disk_used,
        "available_bytes": disk_avail,
        "used_gb": round(disk_used / (1024**3), 2),
        "total_gb": round((disk_used + disk_avail) / (1024**3), 2),
    }


NETWORK_RATE_UNIT = "KiB/s"
BYTES_PER_KIBIBYTE = 1024


def get_network_rates(sample_dict, interface=None):
    if interface is None:
        interface = min(
            (
                name.split(":", 1)[1]
                for name in sample_dict
                if name.startswith(("network_receive_rate:", "network_transmit_rate:"))
            ),
            default=None,
        )
    receive = sample_dict.get(f"network_receive_rate:{interface}", 0.0)
    transmit = sample_dict.get(f"network_transmit_rate:{interface}", 0.0)
    return interface, receive, transmit


def _parse_network_metrics(sample_dict):
    interface, receive, transmit = get_network_rates(sample_dict)
    if interface is None:
        interface = min(
            (
                name.split(":", 1)[1]
                for name in sample_dict
                if name.startswith(("network_received_bytes:", "network_transmitted_bytes:"))
            ),
            default=None,
        )
    rx_kib = round(receive / BYTES_PER_KIBIBYTE, 2)
    tx_kib = round(transmit / BYTES_PER_KIBIBYTE, 2)
    return {
        "interface": interface,
        "receive_rate": round(receive, 2),
        "transmit_rate": round(transmit, 2),
        "raw_rate_unit": "B/s",
        "rate_unit": NETWORK_RATE_UNIT,
        "receive_rate_kib_per_second": rx_kib,
        "transmit_rate_kib_per_second": tx_kib,
        # Legacy keys retain their numerical KiB/s interpretation.
        "receive_rate_kbps": rx_kib,
        "transmit_rate_kbps": tx_kib,
        "received_bytes": int(sample_dict.get(f"network_received_bytes:{interface}", 0)),
        "transmitted_bytes": int(sample_dict.get(f"network_transmitted_bytes:{interface}", 0)),
    }


def _calculate_deltas(sample_dict, prev_dict):
    cpu_usage = sample_dict.get("cpu_usage", 0.0)
    prev_cpu = prev_dict.get("cpu_usage", cpu_usage)
    cpu_delta = round(cpu_usage - prev_cpu, 2)

    mem_usage = sample_dict.get("memory_usage", 0.0)
    prev_mem = prev_dict.get("memory_usage", mem_usage)
    mem_delta = round(mem_usage - prev_mem, 2)

    return {
        "cpu_usage": round(cpu_usage, 2),
        "cpu_delta": cpu_delta,
        "mem_usage": round(mem_usage, 2),
        "mem_delta": mem_delta,
    }


def get_server_latest_metrics(server):
    distinct_times = list(
        server.metric_samples.values_list("timestamp", flat=True)
        .distinct()
        .order_by("-timestamp")[:2],
    )

    if not distinct_times:
        return None

    latest_time = distinct_times[0]
    by_time = {timestamp: {} for timestamp in distinct_times}
    samples = server.metric_samples.filter(timestamp__in=distinct_times).values_list(
        "timestamp", "metric_name", "value",
    )
    for timestamp, name, value in samples:
        by_time[timestamp][name] = float(value)
    sample_dict = by_time[latest_time]
    prev_dict = by_time[distinct_times[1]] if len(distinct_times) > 1 else {}
    interval_sec = 30
    if len(distinct_times) > 1:
        prev_time = distinct_times[1]
        interval_sec = max(1, int((latest_time - prev_time).total_seconds()))

    deltas = _calculate_deltas(sample_dict, prev_dict)

    mem_used = int(sample_dict.get("memory_used", 0))
    mem_avail = int(sample_dict.get("memory_available", 0))

    disk_data = _parse_disk_metrics(sample_dict)
    prev_disk = _parse_disk_metrics(prev_dict) if prev_dict else disk_data
    disk_data["delta"] = round(
        disk_data["usage_percent"] - prev_disk["usage_percent"],
        2,
    )

    net_data = _parse_network_metrics(sample_dict)
    interface = net_data["interface"]
    for direction, short_name in (("receive", "rx"), ("transmit", "tx")):
        key = f"network_{direction}_rate:{interface}"
        delta = 0.0
        if key in sample_dict and key in prev_dict:
            delta = round((sample_dict[key] - prev_dict[key]) / BYTES_PER_KIBIBYTE, 2)
        net_data[f"{short_name}_delta_kib_per_second"] = delta
        net_data[f"{short_name}_delta_kbps"] = delta

    return {
        "timestamp": latest_time.isoformat(),
        "interval_seconds": interval_sec,
        "cpu": {
            "usage_percent": deltas["cpu_usage"],
            "delta": deltas["cpu_delta"],
            "load_1m": round(sample_dict.get("load_1m", 0.0), 2),
            "load_5m": round(sample_dict.get("load_5m", 0.0), 2),
            "load_15m": round(sample_dict.get("load_15m", 0.0), 2),
        },
        "memory": {
            "usage_percent": deltas["mem_usage"],
            "delta": deltas["mem_delta"],
            "used_bytes": mem_used,
            "available_bytes": mem_avail,
            "used_gb": round(mem_used / (1024**3), 2),
            "total_gb": round((mem_used + mem_avail) / (1024**3), 2),
        },
        "disk": disk_data,
        "network": net_data,
    }




class AlertSerializer(serializers.ModelSerializer):
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)
    resolution_display = serializers.CharField(source="get_resolution_display", read_only=True)
    server_name = serializers.CharField(
        source="server.server_name",
        read_only=True,
    )
    server_hostname = serializers.CharField(
        source="server.hostname",
        read_only=True,
    )
    severity_display = serializers.CharField(
        source="get_severity_display",
        read_only=True,
    )
    status_display = serializers.CharField(
        source="get_status_display",
        read_only=True,
    )

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["message"] = instance.safe_message
        return data

    def validate(self, attrs):
        if self.instance is not None and self.instance.kind != Alert.Kind.MANUAL:
            raise serializers.ValidationError("Monitoring alerts are maintained by monitoring.")
        return attrs

    class Meta:
        model = Alert
        fields = [
            "id",
            "server",
            "server_name",
            "server_hostname",
            "kind",
            "kind_display",
            "mount_point",
            "title",
            "message",
            "severity",
            "severity_display",
            "status",
            "is_read",
            "status_display",
            "created_at",
            "acknowledged_at",
            "resolved_at",
            "resolution",
            "resolution_display",
        ]
        read_only_fields = [
            "kind", "mount_point", "status", "acknowledged_at", "resolved_at", "resolution",
        ]


class ServerSerializer(serializers.ModelSerializer):
    password = serializers.CharField(
        max_length=255,
        write_only=True,
        required=False,
        trim_whitespace=False,
        style={"template": "rest_framework/ssh_password.html"},
    )
    operating_system_display = serializers.CharField(
        source="get_operating_system_display",
        read_only=True,
    )
    status_display = serializers.CharField(
        source="get_status_display",
        read_only=True,
    )
    active_alerts_count = serializers.SerializerMethodField()
    latest_metrics = serializers.SerializerMethodField()

    class Meta:
        model = Server
        fields = [
            "id",
            "server_name",
            "hostname",
            "ssh_port",
            "username",
            "password",
            "operating_system",
            "operating_system_display",
            "status",
            "status_display",
            "last_check_at",
            "last_success_at",
            "last_error",
            "description",
            "is_active",
            "active_alerts_count",
            "latest_metrics",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "status",
            "last_check_at",
            "last_success_at",
            "last_error",
            "created_at",
            "updated_at",
        ]

    def validate_password(self, value: str) -> str:
        if not value.strip():
            raise serializers.ValidationError("Enter an SSH password.")
        return value

    def validate(self, attrs):
        if self.instance is None and "password" not in attrs:
            raise serializers.ValidationError({"password": "An SSH password is required."})
        if (
            self.instance is not None
            and "password" not in attrs
            and self.instance.ssh_identity_changed(attrs)
        ):
            raise serializers.ValidationError(
                {"password": "Re-enter an SSH password when changing the host, port, or username."},
            )
        if "password" in attrs or (self.instance and self.instance.password):
            try:
                password_cipher()
            except ImproperlyConfigured:
                raise serializers.ValidationError(
                    {"password": "SSH credential storage is unavailable."},
                ) from None
        return attrs

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["last_error"] = instance.safe_last_error
        return data

    def get_active_alerts_count(self, obj: Server) -> int:
        return obj.alerts.filter(status__in=Alert.OPEN_STATUSES).count()

    def get_latest_metrics(self, obj: Server):
        return get_server_latest_metrics(obj)


class DashboardStatsSerializer(serializers.Serializer):
    total_servers = serializers.IntegerField()
    online_servers = serializers.IntegerField()
    offline_servers = serializers.IntegerField()
    unknown_servers = serializers.IntegerField()
    active_alerts = serializers.IntegerField()
    critical_alerts = serializers.IntegerField()
    warning_alerts = serializers.IntegerField()
    healthy_percent = serializers.FloatField()
    avg_cpu = serializers.FloatField()
    avg_cpu_delta = serializers.FloatField(default=0.0)
    avg_memory = serializers.FloatField()
    avg_memory_delta = serializers.FloatField(default=0.0)
    avg_disk = serializers.FloatField()
    recent_activity = serializers.ListField(
        child=serializers.DictField(),
        required=False,
        default=list,
    )
    last_updated = serializers.DateTimeField()


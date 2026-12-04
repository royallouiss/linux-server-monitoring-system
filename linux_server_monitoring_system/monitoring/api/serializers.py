from rest_framework import serializers

from linux_server_monitoring_system.core.ssh import redact_ssh_password
from linux_server_monitoring_system.monitoring.models import MetricSample
from linux_server_monitoring_system.servers.models import Server


class ServerSerializer(serializers.ModelSerializer):
    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["last_error"] = redact_ssh_password(data["last_error"], instance.password)
        return data

    class Meta:
        model = Server
        fields = [
            "id",
            "server_name",
            "hostname",
            "ssh_port",
            "username",
            "operating_system",
            "description",
            "is_active",
            "status",
            "last_check_at",
            "last_success_at",
            "last_error",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "status",
            "last_check_at",
            "last_success_at",
            "last_error",
            "created_at",
            "updated_at",
        ]


class MetricSampleSerializer(serializers.ModelSerializer):
    class Meta:
        model = MetricSample
        fields = [
            "id",
            "server",
            "metric_name",
            "value",
            "unit",
            "timestamp",
        ]
        read_only_fields = ["id"]

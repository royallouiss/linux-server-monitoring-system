from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.viewsets import ReadOnlyModelViewSet

from linux_server_monitoring_system.monitoring.models import MetricSample
from linux_server_monitoring_system.servers.models import Server
from linux_server_monitoring_system.users.permissions import IsViewerRole

from .serializers import ServerSerializer
from .serializers import serialize_recent_samples


class ServerViewSet(ReadOnlyModelViewSet):
    queryset = Server.objects.all()
    serializer_class = ServerSerializer
    permission_classes = [IsViewerRole]
    lookup_field = "pk"

    @action(detail=True, methods=["get"], url_path="metrics")
    def metrics(self, request, pk=None):
        server = self.get_object()
        metrics = MetricSample.objects.filter(server=server)

        return Response(
            status=status.HTTP_200_OK,
            data=serialize_recent_samples(metrics, request),
        )

    @action(
        detail=True,
        methods=["get"],
        url_path=r"metrics/(?P<metric>[^/.]+)",
    )
    def metric(self, request, pk=None, metric=None):
        server = self.get_object()

        metrics = MetricSample.objects.filter(
            server=server,
            metric_name=metric,
        )

        return Response(
            status=status.HTTP_200_OK,
            data=serialize_recent_samples(metrics, request),
        )

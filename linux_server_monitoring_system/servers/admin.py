from django import forms
from django.contrib import admin
from django.contrib import messages
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone
from django.utils.html import format_html

from linux_server_monitoring_system.core.ssh import SSHService
from linux_server_monitoring_system.monitoring.alerts import record_observation

from .credentials import password_cipher
from .models import Alert
from .models import Server


class ServerAdminForm(forms.ModelForm):
    password = forms.CharField(
        widget=forms.PasswordInput(render_value=False),
        required=False,
        max_length=255,
        strip=False,
        help_text=(
            "Enter an SSH password when adding a server. Leave blank on edit to keep it."
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial.pop("password", None)

    def clean_password(self):
        password = self.cleaned_data["password"]
        if not password.strip() and (password or not self.instance.pk):
            raise forms.ValidationError("Enter an SSH password.")
        if password or self.instance.password:
            try:
                password_cipher()
            except ImproperlyConfigured:
                raise forms.ValidationError("SSH credential storage is unavailable.") from None
        return password

    def clean(self):
        data = super().clean()
        if self.instance.pk and data.get("password") == "":
            if self.instance.ssh_identity_changed(data):
                self.add_error(
                    "password", "Re-enter an SSH password when changing the host, port, or username.",
                )
            else:
                data["password"] = self.instance.password
        return data

    class Meta:
        model = Server
        fields = [
            "server_name",
            "hostname",
            "ssh_port",
            "username",
            "password",
            "operating_system",
            "description",
            "is_active",
            "status",
        ]


@admin.register(Server)
class ServerAdmin(admin.ModelAdmin):
    form = ServerAdminForm

    list_display = (
        "server_name",
        "hostname",
        "status_badge",
        "os_badge",
        "username",
        "ssh_port",
        "is_active",
        "last_check_at",
        "created_at",
    )

    search_fields = (
        "server_name",
        "hostname",
        "username",
    )

    list_filter = (
        "status",
        "operating_system",
        "is_active",
    )

    ordering = (
        "server_name",
    )

    readonly_fields = (
        "created_at",
        "updated_at",
        "last_check_at",
        "last_success_at",
        "redacted_last_error",
    )

    fieldsets = (
        (
            "Server Identity",
            {
                "fields": (
                    "server_name",
                    "hostname",
                    "description",
                    "is_active",
                ),
            },
        ),
        (
            "SSH Credentials & Access",
            {
                "fields": (
                    "username",
                    "ssh_port",
                    "password",
                ),
                "description": (
                    "Credentials are used by SSH workers to poll system telemetry."
                ),
            },
        ),
        (
            "Health & Telemetry Status",
            {
                "fields": (
                    "status",
                    "operating_system",
                    "last_check_at",
                    "last_success_at",
                    "redacted_last_error",
                ),
            },
        ),
        (
            "Audit Timestamps",
            {
                "fields": (
                    "created_at",
                    "updated_at",
                ),
                "classes": ("collapse",),
            },
        ),
    )

    actions = ["test_ssh_connectivity"]

    @admin.display(description="Last error")
    def redacted_last_error(self, obj):
        return obj.safe_last_error if obj else ""

    @admin.display(description="Status", ordering="status")
    def status_badge(self, obj):
        status_classes = {
            "UP": "badge-admin-up",
            "DOWN": "badge-admin-down",
            "UNKNOWN": "badge-admin-unknown",
        }
        dot_classes = {
            "UP": "badge-dot-up",
            "DOWN": "badge-dot-down",
            "UNKNOWN": "badge-dot-unknown",
        }
        css_class = status_classes.get(obj.status, "badge-admin-unknown")
        dot_class = dot_classes.get(obj.status, "badge-dot-unknown")
        return format_html(
            '<span class="badge-admin-status {}">'
            '<span class="badge-dot {}"></span>{}</span>',
            css_class,
            dot_class,
            obj.get_status_display(),
        )

    @admin.display(description="OS", ordering="operating_system")
    def os_badge(self, obj):
        os_lower = (obj.operating_system or "").lower()
        if "ubuntu" in os_lower:
            os_cls = "badge-os-ubuntu"
        elif "debian" in os_lower:
            os_cls = "badge-os-debian"
        else:
            os_cls = ""
        return format_html(
            '<span class="badge-os {}">{}</span>',
            os_cls,
            obj.operating_system or "Linux",
        )

    @admin.action(
        permissions=["change"], description="Test SSH connectivity for selected servers",
    )
    def test_ssh_connectivity(self, request, queryset):
        success_count = 0
        fail_count = 0
        for server in queryset:
            now = timezone.now()
            with SSHService() as ssh:
                success, msg = ssh.connect(
                    hostname=server.hostname,
                    port=server.ssh_port,
                    username=server.username,
                    password=server.password,
                )
                verified = success and ssh.execute_command("hostname")[0]
            if success and not verified:
                fail_count += 1
                continue
            record_observation(server, now, online=success, message=msg)
            if success:
                success_count += 1
            else:
                fail_count += 1

        if success_count:
            self.message_user(
                request,
                f"Successfully connected to {success_count} server(s).",
                level=messages.SUCCESS,
            )
        if fail_count:
            self.message_user(
                request,
                f"Connection failed for {fail_count} server(s).",
                level=messages.ERROR,
            )


@admin.register(Alert)
class AlertAdmin(admin.ModelAdmin):
    list_display = (
        "server",
        "title",
        "kind",
        "severity_badge",
        "status_badge",
        "created_at",
        "acknowledged_at",
        "resolved_at",
    )

    search_fields = (
        "server__server_name",
        "title",
        "message",
    )

    list_filter = (
        "severity",
        "status",
        "kind",
        "created_at",
    )

    date_hierarchy = "created_at"

    ordering = (
        "-created_at",
    )

    readonly_fields = (
        "created_at",
        "kind",
        "mount_point",
        "status",
        "acknowledged_at",
        "resolved_at",
        "resolution",
    )

    actions = ["mark_acknowledged", "mark_resolved"]

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        if obj is not None and obj.kind != Alert.Kind.MANUAL:
            fields = (*fields, "server", "title", "message", "severity", "is_read")
        if obj is not None and obj.message != obj.safe_message:
            return (*dict.fromkeys((*fields, "message")), "redacted_message")
        return fields

    def get_fields(self, request, obj=None):
        fields = super().get_fields(request, obj)
        if "redacted_message" in fields:
            return [field for field in fields if field != "message"]
        return fields

    @admin.display(description="Message")
    def redacted_message(self, obj):
        return obj.safe_message if obj else ""

    def has_add_permission(self, request):
        return False

    @admin.display(description="Severity", ordering="severity")
    def severity_badge(self, obj):
        classes = {
            Alert.Severity.CRITICAL: "badge-admin-critical",
            Alert.Severity.WARNING: "badge-admin-warning",
            Alert.Severity.INFO: "badge-admin-info",
        }
        cls = classes.get(obj.severity, "badge-admin-info")
        return format_html(
            '<span class="badge-admin-status {}">{}</span>',
            cls,
            obj.get_severity_display(),
        )

    @admin.display(description="Status", ordering="status")
    def status_badge(self, obj):
        cls = (
            "badge-admin-active"
            if obj.status in Alert.OPEN_STATUSES
            else "badge-admin-resolved"
        )
        return format_html(
            '<span class="badge-admin-status {}">{}</span>',
            cls,
            obj.get_status_display(),
        )

    @admin.action(permissions=["change"], description="Resolve selected manual alerts")
    def mark_resolved(self, request, queryset):
        updated = Alert.resolve_manually(queryset)
        self.message_user(
            request,
            f"Marked {updated} alert(s) as RESOLVED.",
            level=messages.SUCCESS,
        )

    @admin.action(permissions=["change"], description="Acknowledge selected active alerts")
    def mark_acknowledged(self, request, queryset):
        updated = Alert.acknowledge(queryset)
        self.message_user(
            request,
            f"Acknowledged {updated} alert(s).",
            level=messages.INFO,
        )

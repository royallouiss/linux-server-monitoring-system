from django import forms
from django.contrib import admin
from django.contrib import messages
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone
from django.utils.html import format_html

from linux_server_monitoring_system.core.ssh import SSHService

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
        now = timezone.now()
        for server in queryset:
            with SSHService() as ssh:
                success, msg = ssh.connect(
                    hostname=server.hostname,
                    port=server.ssh_port,
                    username=server.username,
                    password=server.password,
                )
            server.last_check_at = now
            if success:
                server.status = "UP"
                server.last_success_at = now
                server.last_error = ""
                success_count += 1
            else:
                server.status = "DOWN"
                server.last_error = msg
                fail_count += 1
            server.save(
                update_fields=[
                    "status",
                    "last_check_at",
                    "last_success_at",
                    "last_error",
                ],
            )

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
        "severity_badge",
        "status_badge",
        "created_at",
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
        "created_at",
    )

    date_hierarchy = "created_at"

    ordering = (
        "-created_at",
    )

    readonly_fields = (
        "created_at",
    )

    actions = ["mark_resolved", "mark_active"]

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        if obj is not None and obj.message != obj.safe_message:
            return (*fields, "message", "redacted_message")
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
            if obj.status == Alert.Status.ACTIVE
            else "badge-admin-resolved"
        )
        return format_html(
            '<span class="badge-admin-status {}">{}</span>',
            cls,
            obj.get_status_display(),
        )

    @admin.action(description="Mark selected alerts as RESOLVED")
    def mark_resolved(self, request, queryset):
        updated = queryset.update(
            status=Alert.Status.RESOLVED,
            resolved_at=timezone.now(),
        )
        self.message_user(
            request,
            f"Marked {updated} alert(s) as RESOLVED.",
            level=messages.SUCCESS,
        )

    @admin.action(description="Mark selected alerts as ACTIVE")
    def mark_active(self, request, queryset):
        updated = queryset.update(
            status=Alert.Status.ACTIVE,
            resolved_at=None,
        )
        self.message_user(
            request,
            f"Marked {updated} alert(s) as ACTIVE.",
            level=messages.INFO,
        )

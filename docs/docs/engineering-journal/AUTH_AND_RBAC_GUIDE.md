# Linux Server Monitoring System

## Authentication & Role-Based Access Control (RBAC) Guide

This document explains the authentication architecture, user roles, permission hierarchy, and usage instructions implemented for **Member 4 (Authentication + Deployment + QA)**.

---

# System Roles & Responsibilities

The system defines three distinct user roles:

| Role | Responsibility | Access Scope | Login Location |
|---|---|---|---|
| **Admin** | System administration | Manage servers and alerts through the API. User management in Django admin requires staff access and the applicable model permissions. | Django admin for staff |
| **Operator** | Day-to-day server operations and monitoring | Add and edit servers, test SSH, collect metrics, and view alerts. | Dashboard sign-in for non-staff accounts |
| **Viewer** | Read-only monitoring | View the dashboard, servers, metrics, and alerts. | Dashboard sign-in for non-staff accounts |

## Signing in and out

By default, opening a protected dashboard page while signed out redirects to Django admin login. The sign-in flow preserves the requested path and query string. Use the **Sign in to the dashboard as an Operator or Viewer** link to open the existing allauth login page at `/accounts/login/` if your account is non-staff.

Django admin requires an active staff account and uses Django model permissions. The application API uses the role on the user account and grants superusers Admin access. Existing staff accounts retain their Django admin permissions. Public email and social signup are closed.

Use **Sign Out** and confirm to clear the shared Django session. The confirmation page itself leaves the session active. Once signed out, the dashboard, Django admin, and session-authenticated API requests require authentication again.

---

# Role Permission Matrix

| Dashboard or API operation | Admin / superuser | Operator | Viewer | Anonymous |
|---|:---:|:---:|:---:|:---:|
| View dashboard, servers, metrics, and alerts | Yes | Yes | Yes | No |
| Register and update servers and SSH credentials | Yes | Yes | No | No |
| Test SSH connectivity or collect metrics on demand | Yes | Yes | No | No |
| Delete servers | Yes | No | No | No |
| Create or update manual alerts, acknowledge open alerts, or mark alerts read | Yes | No | No | No |
| Resolve manual alerts or delete alert records | Yes | No | No | No |

API permission checks apply to standard operations and custom actions. Alert reads leave records unchanged for every role. Monitoring resolves automatic incidents when their conditions recover. See the [alert monitoring guide](ALERT_MONITORING.md) for thresholds, lifecycle transitions, and migration details.

The server API requires an SSH username and password at registration. Omitting the password during an update preserves the stored password. Passwords are write-only, and server health fields such as status, last check, last success, and last error are read-only.

---

# Initial Setup & Commands

### 1. Apply Database Migrations
Applies the `role` field to the PostgreSQL database:

```bash
uv run python manage.py migrate
```

---

### 2. Configure System Roles & Permissions
Automatically creates the `Admin`, `Operator`, and `Viewer` Django Groups and assigns model permissions:

```bash
uv run python manage.py setup_roles
```

---

### 3. Seed Demo Presentation Users
Creates three pre-configured accounts for testing and presentation:

```bash
uv run python manage.py seed_demo
```

Run the demo seeding command only in a disposable local environment. It creates accounts with preset credentials.

---

# Developer Integration Guide

Team members can easily enforce role permissions in their respective modules.

### For API Developers (DRF Permissions):
Import permission classes from `users.permissions`:

```python
from rest_framework.views import APIView
from linux_server_monitoring_system.users.permissions import IsAdminRole, IsOperatorRole, IsViewerRole

# View that only Admins can access (e.g., delete server, configure alerts)
class DeleteServerAPIView(APIView):
    permission_classes = [IsAdminRole]
    ...

# View that Operators and Admins can access (e.g., add or edit server)
class ManageServerAPIView(APIView):
    permission_classes = [IsOperatorRole]
    ...

# View that Viewers, Operators, and Admins can access (e.g., fetch metrics)
class MetricsAPIView(APIView):
    permission_classes = [IsViewerRole]
    ...
```

---

### For Dashboard & Template Developers:
Use granular capability properties directly in HTML templates:

```html
<!-- Only Admins can see the Delete button -->
{% if request.user.can_delete_server %}
    <button class="btn btn-danger">Delete Server</button>
{% endif %}

<!-- Only Admins can see Configure Alerts link -->
{% if request.user.can_configure_alerts %}
    <a href="/alerts/settings/">Configure Alert Rules</a>
{% endif %}

<!-- All authenticated users (Admin, Operator, Viewer) can see Dashboard -->
{% if request.user.can_view_dashboard %}
    <div class="metrics-card">...</div>
{% endif %}
```

---

### For Web Views (Mixins & Decorators):
Import from `users.mixins`:

```python
from linux_server_monitoring_system.users.mixins import RoleRequiredMixin, role_required

# Class-Based View protection
class ServerManagementView(RoleRequiredMixin, TemplateView):
    allowed_roles = ["ADMIN", "OPERATOR"]
    template_name = "servers/manage.html"

# Function-Based View protection
@role_required(["ADMIN"])
def configure_alerts_view(request):
    ...
```

---

# Automated Testing

To run the RBAC test suite:

```bash
uv run pytest linux_server_monitoring_system/users/tests/test_rbac.py -v
```

The role unit tests cover the following behavior.
- Role assignment and safe defaults.
- Role hierarchy (`Admin > Operator > Viewer`).
- DRF permission classes.
- Web view decorators and mixins.
- Granular capability checks (`can_add_server`, `can_delete_server`, etc.).

The endpoint and browser-session tests cover the API role matrix, anonymous access, sign-in redirects, logout, registration closure, and SSH credential handling. Run the full suite from the repository root on Windows.

```powershell
.\.venv\Scripts\python.exe -m pytest --tb=short
```

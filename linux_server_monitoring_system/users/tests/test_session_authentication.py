from urllib.parse import parse_qs
from urllib.parse import urlsplit

import pytest
from allauth.account.models import EmailAddress
from django.contrib.auth import SESSION_KEY
from django.test import Client
from django.urls import reverse

from linux_server_monitoring_system.users.models import User
from linux_server_monitoring_system.users.tests.factories import UserFactory

pytestmark = pytest.mark.django_db

PASSWORD = "Example-test-password-42!"


def test_admin_login_preserves_destination_and_logout_clears_shared_session():
    staff = UserFactory(role=User.Role.ADMIN, is_staff=True, password=PASSWORD)
    client = Client(enforce_csrf_checks=True)
    target = f'{reverse("alerts")}?severity=CRITICAL'
    location = urlsplit(client.get(target).url)
    assert location.path == reverse("admin:login")
    assert parse_qs(location.query)["next"] == [target]

    login = client.get(location.geturl())
    assert login.status_code == 200
    response = client.post(location.geturl(), {
        "username": staff.email,
        "password": PASSWORD,
        "next": target,
        "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
    })
    assert response.url == target
    assert client.session[SESSION_KEY] == str(staff.pk)
    assert client.get(target).status_code == 200
    assert client.get(reverse("admin:index")).status_code == 200
    assert client.get(reverse("api:dashboard-stats")).status_code == 200

    logout = reverse("account_logout")
    assert client.get(logout).status_code == 200
    assert SESSION_KEY in client.session
    assert client.post(logout).status_code == 403
    response = client.post(logout, {"csrfmiddlewaretoken": client.cookies["csrftoken"].value})
    assert response.url == reverse("admin:login")
    assert SESSION_KEY not in client.session
    assert client.get(target).status_code == 302
    assert client.get(reverse("api:dashboard-stats")).status_code == 403
    assert client.get(reverse("admin:index")).status_code == 302


@pytest.mark.parametrize("role", [User.Role.OPERATOR, User.Role.VIEWER])
def test_nonstaff_accounts_keep_dashboard_sign_in_without_admin_access(client, role):
    user = UserFactory(role=role, password=PASSWORD)
    EmailAddress.objects.create(user=user, email=user.email, primary=True, verified=True)
    target = reverse("alerts")
    admin_login = client.get(target).url
    response = client.get(admin_login)
    login_url = reverse("account_login", query={"next": target})
    assert f'href="{login_url.replace("%2F", "/")}"' in response.content.decode()
    response = client.post(admin_login, {
        "username": user.email,
        "password": PASSWORD,
        "next": target,
    })
    assert response.status_code == 200
    assert SESSION_KEY not in client.session
    response = client.post(login_url, {"login": user.email, "password": PASSWORD, "next": target})
    assert response.url == target
    assert client.get(target).status_code == 200
    assert client.get(reverse("api:dashboard-stats")).status_code == 200
    assert client.get(reverse("admin:index")).status_code == 302
    user.refresh_from_db()
    assert not user.is_staff


def test_public_registration_is_closed(client):
    email = "unregistered@example.test"
    response = client.post(reverse("account_signup"), {
        "email": email,
        "password1": PASSWORD,
        "password2": PASSWORD,
    })
    assert "account/signup_closed.html" in [template.name for template in response.templates]
    assert not User.objects.filter(email=email).exists()

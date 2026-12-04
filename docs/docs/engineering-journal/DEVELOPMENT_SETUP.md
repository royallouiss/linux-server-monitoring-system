# Local SSH monitoring

1. Install WSL and a supported Linux distribution. Install and start OpenSSH Server in Linux.
2. Create a dedicated monitoring account with enough access to read the collected metrics.
3. Configure the Django process and verify the Linux host key using the [SSH security guide](SSH_SECURITY.md).
4. Register the server through Django admin or the server API.
5. Run `python manage.py test_ssh` against the first registered server, or use the dashboard's SSH test for a specific server.

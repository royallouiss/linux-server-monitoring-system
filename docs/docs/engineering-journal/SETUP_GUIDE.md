# Linux Server Monitoring System

## Development Environment Setup Guide

This guide explains how to set up the project on a new computer.

---

# Prerequisites

Install the following software before cloning the project.

- Git
- Python 3.13+
- PostgreSQL
- VS Code
- UV Package Manager

---

# Clone the Repository

```bash
git clone https://github.com/royallouiss/linux-server-monitoring-system.git

cd linux-server-monitoring-system
```

---

# Create the Virtual Environment

Install all project dependencies.

```bash
uv sync
```

---

# Configure Environment Variables

Create a file named:

.env

Use the following template.

```env
DJANGO_READ_DOT_ENV_FILE=True

POSTGRES_DB=linux_monitoring
POSTGRES_USER=postgres
POSTGRES_PASSWORD=your_password
POSTGRES_HOST=127.0.0.1
POSTGRES_PORT=5432
```

Replace:

your_password

with your PostgreSQL password.

---

# Create PostgreSQL Database

Create a database named:

linux_monitoring

---

# Apply Database Migrations

```bash
python manage.py migrate
```

---

# Create Superuser

```bash
python manage.py createsuperuser
```

Follow the prompts.

---

# Run the Development Server

```bash
python manage.py runserver
```

Open:

http://127.0.0.1:8000

Admin Panel:

http://127.0.0.1:8000/admin

---

# Verify Installation

If the following work correctly, the setup is complete.

- Homepage loads successfully
- Admin page opens
- Superuser login works

# Daily Project Starting
 - open Windows Powershell "ACTIVATING THE SERVER"
 - do the following commands
    1. wsl --list --verbose
    2. wsl -d Ubuntu
    3. sudo systemctl status ssh
    4. Password:
    5. hostname: OUTPUT="YOURLAPID"
 - Open vscode
   1. C:\Projects\cd Linux-Monitoring-System\linux_server_monitoring_system
   2. .venv\Scripts\activate.bat
   3. python manage.py test_ssh

# Updating ip in Stored DB
 #DO
  1. python manage.py shell
  2. from linux_server_monitoring_system.servers.models import Server
   server = Server.objects.get(server_name="NAME OF PC")
   server.hostname = "192.168.1.2" <-- TYPE IP NEEDED TO BE UPDATED
   server.save()
  3. Server.objects.get(server_name="NAME OF PC").hostname VERIFY

Start the project
code: docker compose up -d
code: docker compose ps
code: docker compose down
docker compose logs -f web

Run Django commands

Instead of:

python manage.py migrate

use:

docker compose exec web python manage.py migrate

Instead of:

python manage.py createsuperuser

use:

docker compose exec web python manage.py createsuperuser

Instead of:

python manage.py test

use:

docker compose exec web pytest

And your monitoring command becomes:

docker compose exec web python manage.py monitor_servers

8. The commands worth remembering

I'd keep this little cheat sheet:

Task	Command
Start	docker compose up -d
Start + rebuild	docker compose up -d --build
Stop	docker compose down
Status	docker compose ps
Django logs	docker compose logs -f web
Migrations	docker compose exec web python manage.py migrate
Superuser	docker compose exec web python manage.py createsuperuser
Django shell	docker compose exec web python manage.py shell
Tests	docker compose exec web pytest
Monitoring	docker compose exec web python manage.py monitor_servers

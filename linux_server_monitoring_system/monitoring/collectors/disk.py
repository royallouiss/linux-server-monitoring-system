from django.conf import settings


class DiskCollector:

    EXCLUDED_FILESYSTEMS = {
        "tmpfs",
        "devtmpfs",
        "none",
        "overlay",
    }

    EXCLUDED_MOUNT_PREFIXES = (
        "/proc",
        "/sys",
        "/dev",
        "/run",
    )

    def __init__(self, ssh):
        self.ssh = ssh

    def collect(self):
        success, output = self.ssh.execute_command("df -B1")

        if not success:
            raise RuntimeError(output)

        return self.parse_disk_usage(output)

    @staticmethod
    def parse_disk_usage(output):
        lines = output.strip().splitlines()

        result = {}

        for line in lines[1:]:
            parts = line.split(maxsplit=5)
            if len(parts) != 6:
                continue
            filesystem, total, used, available, usage, mount_point = parts

            if filesystem in DiskCollector.EXCLUDED_FILESYSTEMS:
                continue

            if mount_point.startswith(
                DiskCollector.EXCLUDED_MOUNT_PREFIXES
            ):
                continue

            if mount_point not in settings.MONITORING_DISK_MOUNT_POINTS:
                continue

            try:
                total_bytes, used_bytes, available_bytes = int(total), int(used), int(available)
                usage_percent = float(usage.removesuffix("%"))
            except ValueError:
                continue
            if (
                not usage.endswith("%")
                or not 0 <= usage_percent <= 100
                or total_bytes <= 0
                or not 0 <= used_bytes <= total_bytes
                or not 0 <= available_bytes <= total_bytes
            ):
                continue

            result[mount_point] = {
                "total_bytes": total_bytes,
                "used_bytes": used_bytes,
                "available_bytes": available_bytes,
                "usage_percent": usage_percent,
            }

        return result

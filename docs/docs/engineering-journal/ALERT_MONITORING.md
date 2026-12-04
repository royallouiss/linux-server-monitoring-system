# Alert lifecycle and resource monitoring

## Lifecycle

Scheduled monitoring and on-demand metric collection reconcile alerts when a check completes. An SSH monitoring failure opens a critical offline incident. The next successful check resolves it. The SSH connectivity probes in the server API and Django admin can also update the offline incident. A probe must authenticate and complete its hostname command to confirm recovery. Probes leave CPU and disk incidents alone.

A resource reading above its trigger threshold opens a warning. A reading at or below its recovery threshold closes it. Readings between those boundaries retain the current state. An absent mount, missing CPU reading, invalid percentage, or incomplete metric collection cannot resolve a resource incident. A failed alert write rolls back the alert changes and leaves the observed server health intact. A completed check that started before a newer recorded check cannot reverse the newer result.

Only one open incident can exist for a server and monitored condition. Disk incidents also include the mount point in that identity. Open means **Active** or **Acknowledged**. Acknowledgement records when an Admin saw the alert and leaves it open. Monitoring records the recovery timestamp and resolution reason for automatic incidents. Admins can resolve manual alerts explicitly. Marking alerts read affects the unread indicator and leaves the lifecycle state alone. Resolved incidents remain in history unless an authorized Admin explicitly deletes a record.

Alert GET requests are read-only for every role. Admins can acknowledge, mark read, and resolve manual alerts. Operators and Viewers can view alerts. The alert page and dashboard show the type, severity, server, message, lifecycle state, and timestamps.

## Configuration

Use these settings in the process environment or a protected local configuration file. Apply the same values to the web and scheduler processes. See the tracked `.env.example` for defaults.

| Setting | Default | Purpose |
|---|---|---|
| `ALERT_CPU_THRESHOLD` | `90` | Open a CPU alert above this percentage |
| `ALERT_CPU_RECOVERY_THRESHOLD` | `85` | Resolve a CPU alert at or below this percentage |
| `ALERT_DISK_THRESHOLD` | `90` | Open a disk alert above this percentage |
| `ALERT_DISK_RECOVERY_THRESHOLD` | `85` | Resolve a disk alert at or below this percentage |
| `MONITORING_DISK_MOUNT_POINTS` | `/` | Comma-separated absolute mount paths, for example `/,/data,/srv/archive` |

Thresholds must be finite percentages from 0 to 100, with recovery strictly below the trigger. Mount paths must be absolute and at most 240 characters. Run `python manage.py check` with the intended settings before restarting the web process and scheduler. Removing a mount from the configuration leaves any existing open incident unchanged because there is no new reading to confirm recovery.

## Application migration

Use the deployment virtual environment and verify the intended database target. Stop the web process and scheduler, take a protected backup, and inspect the plan.

```text
python manage.py migrate servers 0007_alert_lifecycle --database default --plan
```

With schema and data migration approval, run the same command without `--plan`. If Task 6's `0006_encrypt_ssh_password_storage` is still pending, it will appear as a prerequisite. Review it separately using the [SSH security guide](SSH_SECURITY.md). The alert migration does not backfill SSH credentials.

The alert migration classifies previous critical **SSH Connection Failed** rows as offline incidents. For each server it retains an acknowledged open incident if one exists, otherwise the latest active one. Other open duplicates remain in history with the **Duplicate consolidated** reason. This is a migration timestamp and does not establish that the server recovered. Existing resolved alert timestamps are preserved. The migration is irreversible because it consolidates historical state. Follow the backup and restore procedure if rollback is needed.

After applying the approved migration, run `python manage.py check` and restart the web process and scheduler. Review the existing alerts and verify one scheduled check before ending the maintenance window.

## Deferred live checks

1. On an authorized Linux monitoring target, interrupt and restore SSH. Verify that repeated failures share one open incident and recovery closes it while retaining the history.
2. On a disposable target, cross the CPU and disk trigger and recovery thresholds. Verify that readings in the gap do not flap and that each configured mount recovers independently.
3. Verify the dashboard controls and status display as Admin, Operator, and Viewer. Acknowledge an incident, confirm it remains open, then observe its automatic recovery.

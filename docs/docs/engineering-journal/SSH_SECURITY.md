# SSH security and deployment

## Establish host trust

1. Obtain the SSH host public key or its SHA-256 fingerprint over an independent trusted channel, such as the server console. Use the public host key configured for the remote SSH daemon. A typical OpenSSH server exposes the Ed25519 public key at `/etc/ssh/ssh_host_ed25519_key.pub`. Run `ssh-keygen -E sha256 -lf /etc/ssh/ssh_host_ed25519_key.pub` at that console to display its fingerprint.
2. Prepare a dedicated OpenSSH `known_hosts` file. Enter the verified public key for the exact hostname or IP used in the server record. Use the plain name for port 22 and `[host]:port` for a nonstandard port. If you collect candidate keys with `ssh-keyscan`, verify each candidate against the independently obtained fingerprint before adding it.
3. Set `SSH_KNOWN_HOSTS_FILE` to the absolute file path. Give the monitoring process read access and reserve write access for trusted operators. Configure the API process and scheduler with the same trust file.
4. Verify any replacement key through the same independent channel before updating the file. Treat an unexpected key change as a trust failure and investigate it before reconnecting.

The app verifies the presented host key before authenticating. It rejects unknown and changed keys, and uses the registered password with the host key file provided by the operator. The same process applies to Ubuntu, RHEL, Rocky Linux, Debian, and other compatible OpenSSH servers. [Paramiko client documentation](https://docs.paramiko.org/en/stable/api/client.html)

## Restrict SSH destinations

Use the SSH entries in the repository's `.env.example`. The default CIDRs cover RFC 1918 private IPv4 and IPv6 unique local addresses, and the default port is 22. Set narrower CIDRs for deployment. To use WSL through deliberate localhost forwarding, add `127.0.0.1/32` or `::1/128` to the configured list as appropriate and pin the host key for that exact host and port. Include each nonstandard port explicitly.

The app checks every resolved address and connects to the first approved address through a numeric socket, while retaining the original hostname for host-key verification. Mixed allowed and disallowed DNS results fail closed. The app blocks unspecified, link-local, multicast, and reserved addresses other than explicitly allowed loopback. It also blocks the metadata addresses `100.100.100.200` and `fd00:ec2::254`, even if an allowlisted CIDR includes them. IPv4-mapped IPv6 addresses are evaluated using their IPv4 address. Use distinct host keys for distinct servers, configure a trusted OS resolver, and enforce outbound firewall rules. DNS resolution uses the OS resolver's timeout policy. Address checks do not validate routing or the behavior of an upstream NAT or tunnel. [AWS instance metadata endpoints](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/configuring-instance-metadata-options.html)

## Protect stored passwords

Provision `SSH_PASSWORD_ENCRYPTION_KEY` from a secret manager or a protected, untracked environment file. Generate a Fernet key with `cryptography.fernet.Fernet.generate_key()` and store the returned ASCII value directly in secret storage. Use the same key in every process that reads or writes server credentials. Keep a protected recovery copy separate from the database backup. A lost key makes encrypted passwords unreadable. Changing the environment key alone does not rotate existing ciphertext. [Fernet documentation](https://cryptography.io/en/latest/fernet/)

Passwords are encrypted on database writes. The API keeps them write-only, and Django admin leaves the password input empty on edit. Leaving the admin input blank or omitting the API field preserves the existing password when the SSH identity stays the same. A change to the hostname, port, or username requires an explicitly supplied password. Django fixture exports omit passwords, so use protected database backups and the matching key for credential recovery.

### Rollout for an existing database

Run the following steps from the repository root using the deployment virtual environment and the same deployment settings used by the web process and scheduler. Verify the effective `default` database target without displaying its connection string.

1. Schedule a maintenance window and stop the web process, scheduler, and any other credential writers. Back up the database, protect the backup as plaintext-sensitive, and provision the encryption key and host trust settings. Set `SSH_ALLOW_LEGACY_PLAINTEXT=true` for the transition.
2. Run `python manage.py migrate servers 0006_encrypt_ssh_password_storage --database default --plan`. Confirm the expected SSH schema migration on the intended database. With schema change approval, run `python manage.py migrate servers 0006_encrypt_ssh_password_storage --database default`. This widens the column and leaves stored values intact.
3. Run `python manage.py encrypt_ssh_passwords`. This read-only preflight prints the count of legacy credentials and verifies that already-encrypted rows are readable with the configured key. Stop on a missing or incorrect key or an invalid stored token.
4. With separate credential rewrite approval, run `python manage.py encrypt_ssh_passwords --apply`. It requires the applied schema migration, locks the server rows in primary-key order, encrypts legacy values in one transaction, and leaves valid ciphertext and empty values alone. The success count is printed after commit.
5. Run `python manage.py encrypt_ssh_passwords` again. Require `Legacy SSH credentials found: 0` before setting `SSH_ALLOW_LEGACY_PLAINTEXT=false`. Run `python manage.py check` with the final configuration, restart the updated processes, and verify one registered host and one scheduled collection before ending the maintenance window.

Keep pre-migration backups protected and restrict their retention. The backfill does not remove plaintext from old backups or database history. The schema migration is irreversible because narrowing the column could truncate ciphertext. Coordinate any rollback with a protected backup and the matching application version and key.

## Connection lifetime

Each caller owns an SSH context. TCP, banner, and authentication timeouts are 10 seconds each. A 20-second budget covers each command channel, including the request and output reads. The client drains both output streams and limits their combined size to 1 MiB. A command succeeds only with exit status zero. Connection and command errors omit raw exception details and stderr.

## Deferred live integration tests

1. Verify an independently pinned OpenSSH host key, including a private-network or WSL destination on a nonstandard port. Reject an unknown key and a deliberately changed test key before authentication. Restore the verified key afterward.
2. Verify password authentication, CLI and dashboard diagnostics, and scheduled collection against supported Linux hosts. Exercise wrong credentials and an unavailable host, then confirm that neither logs nor UI responses expose passwords.
3. On a controlled host, exercise a command with a nonzero exit status and a command that exceeds the time budget. Verify a readable failure, channel closure, and a successful subsequent connection. Observe repeated polling for lingering connections.
4. Rehearse the approved schema and credential rollout on a representative disposable database with synthetic credentials. Verify that the dry run writes nothing, a second backfill changes zero rows, strict mode works, and existing credentials still authenticate after restart.

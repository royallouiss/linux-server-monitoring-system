import ipaddress
import logging
import socket
import threading
import time
from contextlib import suppress

import paramiko
from django.conf import settings
from django.views.decorators.debug import sensitive_variables

TCP_TIMEOUT = 10
BANNER_TIMEOUT = 10
AUTH_TIMEOUT = 10
COMMAND_TIMEOUT = 20
MAX_COMMAND_OUTPUT = 1024 * 1024
_BLOCKED_METADATA_ADDRESSES = {
    ipaddress.ip_address("100.100.100.200"),
    ipaddress.ip_address("fd00:ec2::254"),
}
_TRANSPORT_LOG = "linux_server_monitoring_system.ssh_transport"
_transport_logger = logging.getLogger(_TRANSPORT_LOG)
_transport_logger.addHandler(logging.NullHandler())
_transport_logger.propagate = False


class DestinationError(ValueError):
    pass


def _resolve_destination(hostname, port):
    try:
        ports = {int(value) for value in settings.SSH_ALLOWED_PORTS}
        networks = [ipaddress.ip_network(value) for value in settings.SSH_ALLOWED_CIDRS]
    except ValueError:
        raise DestinationError("SSH destination policy is invalid.") from None
    if port not in ports or not 1 <= port <= 65535:
        raise DestinationError("SSH destination port is not allowed.")
    if not hostname or "%" in hostname or any(
        character.isspace() or character in "/\\@[]"
        for character in hostname
    ):
        raise DestinationError("SSH destination hostname is invalid.")

    addresses = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    if not addresses:
        raise DestinationError("SSH destination could not be resolved.")
    for family, _, _, _, sockaddr in addresses:
        address = ipaddress.ip_address(sockaddr[0])
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        if (
            family not in (socket.AF_INET, socket.AF_INET6)
            or address.is_unspecified
            or address.is_multicast
            or address.is_link_local
            or (address.is_reserved and not address.is_loopback)
            or address in _BLOCKED_METADATA_ADDRESSES
            or not any(address in network for network in networks)
        ):
            raise DestinationError("SSH destination address is not allowed.")
    family, _, _, _, sockaddr = addresses[0]
    return family, sockaddr


@sensitive_variables()
def redact_ssh_password(text: str, password: str) -> str:
    if text and password and password in text:
        marker = "[redacted]"
        return text.replace(password, marker) if password not in marker else ""
    return text


class SSHService:
    """Manage one verified SSH transport and its command channels."""

    def __init__(self):
        self.client = None
        self._socket = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.disconnect()

    @sensitive_variables("password")
    def connect(self, hostname, port, username, password):
        self.disconnect()
        if not password:
            return False, "An SSH password is required."
        host = hostname.rstrip(".").lower()
        self.client = paramiko.SSHClient()
        connected = False
        try:
            self.client.set_log_channel(_TRANSPORT_LOG)
            if not settings.SSH_KNOWN_HOSTS_FILE:
                return False, "SSH host trust file is not configured."
            try:
                self.client.load_host_keys(settings.SSH_KNOWN_HOSTS_FILE)
            except (OSError, ValueError, paramiko.SSHException):
                return False, "SSH host trust file could not be loaded."
            self.client.set_missing_host_key_policy(paramiko.RejectPolicy())
            host_key_name = host if port == 22 else f"[{host}]:{port}"
            if not self.client.get_host_keys().lookup(host_key_name):
                return False, "SSH host key is not registered."

            family, address = _resolve_destination(host, port)
            self._socket = socket.socket(family, socket.SOCK_STREAM)
            self._socket.settimeout(TCP_TIMEOUT)
            self._socket.connect(address)
            self.client.connect(
                hostname=host,
                port=port,
                username=username,
                password=password,
                sock=self._socket,
                timeout=TCP_TIMEOUT,
                banner_timeout=BANNER_TIMEOUT,
                auth_timeout=AUTH_TIMEOUT,
                channel_timeout=COMMAND_TIMEOUT,
                allow_agent=False,
                look_for_keys=False,
            )
            connected = True
            return True, "Connection successful."
        except DestinationError as error:
            return False, str(error)
        except paramiko.BadHostKeyException:
            return False, "SSH host key verification failed."
        except paramiko.AuthenticationException:
            return False, "SSH authentication failed."
        except TimeoutError:
            return False, "SSH connection timed out."
        except (OSError, ValueError, paramiko.SSHException):
            return False, "SSH connection failed."
        finally:
            if not connected:
                self.disconnect()

    def disconnect(self):
        client, self.client = self.client, None
        connection, self._socket = self._socket, None
        try:
            if client is not None:
                with suppress(OSError, paramiko.SSHException):
                    client.close()
        finally:
            if connection is not None:
                with suppress(OSError):
                    connection.close()

    def execute_command(self, command):
        transport = self.client.get_transport() if self.client is not None else None
        if transport is None or not transport.is_active():
            return False, "No active SSH connection."

        connection = self._socket
        expired = threading.Event()

        def abort_command():
            expired.set()
            if connection is not None:
                with suppress(OSError):
                    connection.shutdown(socket.SHUT_RDWR)

        # Paramiko's exec-request acknowledgement does not use the channel read timeout.
        timer = threading.Timer(COMMAND_TIMEOUT, abort_command)
        timer.daemon = True
        deadline = time.monotonic() + COMMAND_TIMEOUT
        timer.start()
        try:
            with transport.open_session(timeout=COMMAND_TIMEOUT) as channel:
                channel.settimeout(COMMAND_TIMEOUT)
                channel.exec_command(command)
                channel.shutdown_write()
                result = self._read_command(channel, deadline)
        except TimeoutError:
            abort_command()
            result = False, "SSH command timed out."
        except (OSError, paramiko.SSHException):
            result = False, "SSH command failed."
        finally:
            timer.cancel()
            timer.join()

        if expired.is_set():
            self.disconnect()
            return False, "SSH command timed out."
        return result

    @staticmethod
    def _read_command(channel, deadline):
        output = bytearray()
        error_bytes = 0
        while time.monotonic() < deadline:
            stdout_ready = channel.recv_ready()
            stderr_ready = channel.recv_stderr_ready()
            if stdout_ready:
                output.extend(channel.recv(32768))
            if stderr_ready:
                error_bytes += len(channel.recv_stderr(32768))
            if len(output) + error_bytes > MAX_COMMAND_OUTPUT:
                return False, "SSH command output exceeded the limit."
            if stdout_ready or stderr_ready:
                continue
            if (channel.eof_received or channel.closed) and channel.exit_status_ready():
                if channel.recv_ready() or channel.recv_stderr_ready():
                    continue
                status = channel.recv_exit_status()
                if status == 0:
                    return True, output.decode("utf-8", errors="replace").strip()
                if status == -1:
                    return False, "SSH command did not return an exit status."
                return False, f"SSH command exited with status {status}."
            time.sleep(0.01)
        raise TimeoutError

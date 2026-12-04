import socket
import threading
from unittest.mock import MagicMock
from unittest.mock import Mock

import paramiko
import pytest

from linux_server_monitoring_system.core import ssh


@pytest.fixture
def ssh_connection(settings, monkeypatch):
    settings.SSH_KNOWN_HOSTS_FILE = "/etc/monitoring/known_hosts"
    settings.SSH_ALLOWED_CIDRS = ["192.168.0.0/16"]
    settings.SSH_ALLOWED_PORTS = ["22"]
    client, connection = Mock(), Mock()
    monkeypatch.setattr(ssh.paramiko, "SSHClient", lambda: client)
    monkeypatch.setattr(ssh.socket, "socket", Mock(return_value=connection))
    monkeypatch.setattr(ssh.socket, "getaddrinfo", Mock(return_value=[
        (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("192.168.1.8", 22)),
    ]))
    return client, connection


def test_pins_resolved_address_and_closes_on_context_exit(ssh_connection):
    client, connection = ssh_connection
    with pytest.raises(RuntimeError), ssh.SSHService() as service:
        assert service.connect("Server.Example.Test", 22, "monitor", "fixture-password")[0]
        raise RuntimeError("Caller failed.")
    client.load_host_keys.assert_called_once()
    assert isinstance(client.set_missing_host_key_policy.call_args.args[0], paramiko.RejectPolicy)
    ssh.socket.getaddrinfo.assert_called_once()
    connection.connect.assert_called_once_with(("192.168.1.8", 22))
    connection.settimeout.assert_called_once_with(ssh.TCP_TIMEOUT)
    kwargs = client.connect.call_args.kwargs
    assert kwargs["hostname"] == "server.example.test"
    assert kwargs["sock"] is connection
    assert kwargs["banner_timeout"] == ssh.BANNER_TIMEOUT
    assert kwargs["auth_timeout"] == ssh.AUTH_TIMEOUT
    assert kwargs["channel_timeout"] == ssh.COMMAND_TIMEOUT
    assert not kwargs["allow_agent"]
    assert not kwargs["look_for_keys"]
    client.close.assert_called_once()
    connection.close.assert_called_once()


def test_unknown_host_key_is_rejected_before_opening_a_socket(ssh_connection):
    client, connection = ssh_connection
    client.get_host_keys.return_value.lookup.return_value = None
    service = ssh.SSHService()
    assert service.connect("unknown.example.test", 22, "monitor", "fixture-password") == (
        False, "SSH host key is not registered.",
    )
    connection.connect.assert_not_called()
    client.connect.assert_not_called()
    client.close.assert_called_once()


def test_changed_host_key_is_rejected_before_password_authentication(tmp_path, settings):
    observed_password_auth = threading.Event()

    class TestServer(paramiko.ServerInterface):
        def check_auth_password(self, username, password):
            observed_password_auth.set()
            return paramiko.AUTH_FAILED

    def handle_connection(listener):
        connection, _ = listener.accept()
        with connection, paramiko.Transport(connection) as transport:
            transport.add_server_key(presented_key)
            negotiation_finished = threading.Event()
            transport.start_server(event=negotiation_finished, server=TestServer())
            negotiation_finished.wait(5)
            connection_finished.wait(5)

    trusted_key = paramiko.RSAKey.generate(2048)
    presented_key = paramiko.RSAKey.generate(2048)
    connection_finished = threading.Event()
    with socket.socket() as listener:
        listener.settimeout(5)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        known_hosts = tmp_path / "known_hosts"
        known_hosts.write_text(
            f"[127.0.0.1]:{port} {trusted_key.get_name()} {trusted_key.get_base64()}\n",
            encoding="ascii",
        )
        settings.SSH_KNOWN_HOSTS_FILE = str(known_hosts)
        settings.SSH_ALLOWED_CIDRS = ["127.0.0.1/32"]
        settings.SSH_ALLOWED_PORTS = [str(port)]
        peer = threading.Thread(target=handle_connection, args=(listener,), daemon=True)
        peer.start()
        try:
            with ssh.SSHService() as service:
                assert service.connect("127.0.0.1", port, "monitor", "fixture-password") == (
                    False, "SSH host key verification failed.",
                )
            assert not observed_password_auth.is_set()
        finally:
            connection_finished.set()
            peer.join(timeout=6)
        assert not peer.is_alive()


@pytest.mark.parametrize("error", [
    paramiko.BadHostKeyException("server.example.test", Mock(), Mock()),
    paramiko.AuthenticationException("fixture-password"),
    TimeoutError("fixture-password"),
])
def test_failed_handshake_closes_both_resources_and_hides_details(ssh_connection, error):
    client, connection = ssh_connection
    client.connect.side_effect = error
    service = ssh.SSHService()
    success, message = service.connect("server.example.test", 22, "monitor", "fixture-password")
    assert not success
    assert "fixture-password" not in message
    if isinstance(error, paramiko.BadHostKeyException):
        assert "host key verification failed" in message
    client.close.assert_called_once()
    connection.close.assert_called_once()
    assert service.client is None


def test_mixed_dns_results_are_rejected_before_dialing(ssh_connection):
    client, connection = ssh_connection
    ssh.socket.getaddrinfo.return_value.append(
        (socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("::ffff:169.254.169.254", 22, 0, 0)),
    )
    success, message = ssh.SSHService().connect("mixed.example.test", 22, "monitor", "fixture-password")
    assert not success
    assert message == "SSH destination address is not allowed."
    client.connect.assert_not_called()
    connection.connect.assert_not_called()


def test_ipv6_metadata_is_blocked_even_inside_an_allowed_cidr(ssh_connection, settings):
    client, connection = ssh_connection
    settings.SSH_ALLOWED_CIDRS = ["fc00::/7"]
    ssh.socket.getaddrinfo.return_value = [
        (socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("fd00:ec2::254", 22, 0, 0)),
    ]
    assert ssh.SSHService().connect("metadata.example.test", 22, "monitor", "fixture-password") == (
        False, "SSH destination address is not allowed.",
    )
    client.connect.assert_not_called()
    connection.connect.assert_not_called()


def test_loopback_requires_explicitly_allowed_cidr(ssh_connection, settings):
    client, connection = ssh_connection
    ssh.socket.getaddrinfo.return_value = [
        (socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("::1", 22, 0, 0)),
    ]
    with ssh.SSHService() as service:
        assert not service.connect("localhost", 22, "monitor", "fixture-password")[0]
        settings.SSH_ALLOWED_CIDRS = ["::1/128"]
        assert service.connect("localhost", 22, "monitor", "fixture-password")[0]
    connection.connect.assert_called_once_with(("::1", 22, 0, 0))


def test_nonstandard_port_uses_bracketed_host_key_name(ssh_connection, settings):
    client, connection = ssh_connection
    with ssh.SSHService() as service:
        assert not service.connect("server.example.test", 2222, "monitor", "fixture-password")[0]
        settings.SSH_ALLOWED_PORTS = ["2222"]
        ssh.socket.getaddrinfo.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("192.168.1.8", 2222)),
        ]
        assert service.connect("server.example.test", 2222, "monitor", "fixture-password")[0]
    client.get_host_keys.return_value.lookup.assert_called_with("[server.example.test]:2222")


@pytest.fixture
def command_channel():
    service = ssh.SSHService()
    service.client = Mock()
    service._socket = Mock()
    transport = service.client.get_transport.return_value
    channel = MagicMock()
    transport.open_session.return_value = MagicMock()
    transport.open_session.return_value.__enter__.return_value = channel
    channel.eof_received = True
    channel.recv_ready.return_value = False
    channel.recv_stderr_ready.return_value = False
    channel.exit_status_ready.return_value = True
    return service, transport, channel


@pytest.mark.parametrize(("status", "expected"), [
    (0, (True, "remote-host")),
    (7, (False, "SSH command exited with status 7.")),
    (-1, (False, "SSH command did not return an exit status.")),
])
def test_drains_both_streams_and_uses_exit_status(command_channel, status, expected):
    service, transport, channel = command_channel
    channel.recv_ready.side_effect = [True, False, False]
    channel.recv_stderr_ready.side_effect = [True, False, False]
    channel.recv.return_value = b"remote-host\n"
    channel.recv_stderr.return_value = b"untrusted diagnostic"
    channel.recv_exit_status.return_value = status
    assert service.execute_command("hostname") == expected
    channel.recv.assert_called_once()
    channel.recv_stderr.assert_called_once()
    channel.shutdown_write.assert_called_once()
    transport.open_session.assert_called_once_with(timeout=ssh.COMMAND_TIMEOUT)
    transport.open_session.return_value.__exit__.assert_called_once()


def test_output_limit_closes_command_channel(command_channel, monkeypatch):
    service, transport, channel = command_channel
    monkeypatch.setattr(ssh, "MAX_COMMAND_OUTPUT", 4)
    channel.recv_stderr_ready.return_value = True
    channel.recv_stderr.return_value = b"too long"
    assert service.execute_command("hostname") == (False, "SSH command output exceeded the limit.")
    transport.open_session.return_value.__exit__.assert_called_once()


def test_command_deadline_interrupts_stalled_exec_acknowledgement(command_channel, monkeypatch):
    service, transport, channel = command_channel
    connection = service._socket
    client = service.client
    interrupted = threading.Event()
    monkeypatch.setattr(ssh, "COMMAND_TIMEOUT", 0.02)
    connection.shutdown.side_effect = lambda _: interrupted.set()

    def exec_request(_):
        assert interrupted.wait(2), "Command watchdog did not interrupt the transport."
        raise paramiko.SSHException("Transport closed.")

    channel.exec_command.side_effect = exec_request
    assert service.execute_command("hostname") == (False, "SSH command timed out.")
    connection.shutdown.assert_called_once_with(socket.SHUT_RDWR)
    client.close.assert_called_once()
    connection.close.assert_called_once()
    transport.open_session.return_value.__exit__.assert_called_once()

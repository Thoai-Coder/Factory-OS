import json
import socket

SOCKET_PATH = "/run/afos-admin.sock"

OPERATIONS = frozenset({
    "identity",
    "memory",
    "disk",
    "uptime",
    "controller-status",
    "telegram-status",
    "executor-status",
})


def request(operation):
    if operation not in OPERATIONS:
        raise ValueError("invalid_admin_operation")

    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(25)
        client.connect(SOCKET_PATH)
        client.sendall(operation.encode("ascii"))

        data = bytearray()

        while True:
            chunk = client.recv(4096)
            if not chunk:
                break
            data.extend(chunk)

            if len(data) > 16384:
                raise ValueError("admin_response_too_large")

    result = json.loads(data)

    if result.get("operation") != operation:
        raise RuntimeError("invalid_admin_response")

    if result.get("uid") != 0:
        raise RuntimeError("admin_root_required")

    if result.get("returncode") != 0:
        raise RuntimeError("admin_operation_failed")

    return result

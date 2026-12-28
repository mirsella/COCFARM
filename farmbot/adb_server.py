"""The adb server's wire protocol, spoken straight over its socket (no
adb.exe per call): shell commands, a device's features, and pushes (the
sync protocol). ``AdbDevice`` (``farmbot/device.py``) uses these, and
falls back to adb.exe when no server is listening (``_NoServer``).

Moved unchanged from ``device.py``, which imports them back.
"""

from __future__ import annotations

import logging
import socket
import struct
import time

from farmbot.platform.base import DeviceError

log = logging.getLogger(__name__)


class _NoServer(Exception):
    """No adb server is listening (yet): adb.exe starts one."""


SERVER_TIMEOUT = 30  # seconds, as adb.exe's calls get
# Connecting to a server on this PC takes milliseconds, and one that isn't there refuses within ~2 s. No answer at
# all (live, 25 Dec: a firewall held back every connection of the bot's process, not those of a new one) made each
# command wait 30 s and a battle last 15 minutes: adb.exe, a process of its own, does the calls meanwhile.
CONNECT_WAIT = 3.0  # s
HELD_BACK = 30.0  # s adb.exe is used before a direct connection is tried again
_held_back: dict[int, float] = {}  # port: (monotonic) not tried before then


def _connect(port: int) -> socket.socket:
    """A connection to the adb server on ``port``; ``_NoServer`` without one."""
    if time.monotonic() < _held_back.get(port, 0.0):
        raise _NoServer()
    try:
        sock = socket.create_connection(("127.0.0.1", port), timeout=CONNECT_WAIT)
    except socket.timeout as exc:
        if port not in _held_back:
            log.warning("This PC isn't letting COCFARM connect to the emulator's adb directly (a firewall?): "
                        "using adb.exe, which is slower")
        _held_back[port] = time.monotonic() + HELD_BACK
        raise _NoServer() from exc
    except OSError as exc:
        raise _NoServer() from exc
    if _held_back.pop(port, None) is not None:
        log.info("Connecting to adb directly works again")
    sock.settimeout(SERVER_TIMEOUT)
    return sock


PROBE_WAIT = 5.0  # s a working server is given to say its version (it takes milliseconds)


def frozen(port: int) -> bool:
    """Is something holding ``port`` that never answers? Not when nothing listens there (adb.exe starts one), nor
    while this PC holds back every local connection (live, 27 Dec): another port wouldn't be answered either."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=PROBE_WAIT) as sock:
            sock.sendall(b"000chost:version")
            sock.recv(4)
    except socket.timeout:
        return _local_connections_work()
    except OSError:
        return False
    return False


def _local_connections_work() -> bool:
    """Does a connection to a port opened just now get through?"""
    try:
        with socket.create_server(("127.0.0.1", 0)) as server:
            socket.create_connection(server.getsockname(), timeout=PROBE_WAIT).close()
    except OSError:
        return False
    return True


MAX_READ = 64 << 20  # bytes: no answer of adb's is bigger; a peer claiming more is not adb


def _read_exact(sock: socket.socket, n: int) -> bytes:
    if n > MAX_READ:  # (the length comes from the peer: don't allocate on its word)
        raise DeviceError(f"adb failed: the server claimed {n} bytes, more than any answer is")
    data = bytearray()
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise DeviceError("adb failed: closed by the adb server")
        data += chunk
    return bytes(data)


def _request(sock: socket.socket, message: str) -> None:
    sock.sendall(f"{len(message):04x}{message}".encode())
    status = _read_exact(sock, 4)
    if status == b"OKAY":
        return
    if status != b"FAIL":
        raise DeviceError(f"adb failed: the server said {status!r}")
    reason = _read_exact(sock, int(_read_exact(sock, 4), 16)).decode(errors="replace")
    raise DeviceError(f"adb failed: {reason}")


def _server_features(port: int, serial: str) -> set[str]:
    """What the device's adbd can do (e.g. "shell_v2"), as the server knows it."""
    with _connect(port) as sock:
        try:
            _request(sock, f"host-serial:{serial}:features")
            text = _read_exact(sock, int(_read_exact(sock, 4), 16)).decode(errors="replace")
        except OSError as exc:
            raise DeviceError(f"adb failed: connection closed ({exc})") from exc
    return set(text.strip().split(","))


def _server_call(port: int, serial: str, service: str, v2: bool = False) -> bytes:
    """Run ``service`` on ``serial`` through the adb server on ``port``:
    its output (raising like adb.exe on a failed command with shell v2)."""
    with _connect(port) as sock:
        try:
            _request(sock, f"host:transport:{serial}")
            _request(sock, service)
            if not v2:
                chunks = []
                while chunk := sock.recv(1 << 20):
                    chunks.append(chunk)
                return b"".join(chunks)
            out, err = bytearray(), bytearray()
            while True:
                head = sock.recv(5)
                if not head:
                    return bytes(out)  # closed without an exit code
                if len(head) < 5:
                    head += _read_exact(sock, 5 - len(head))
                kind, size = head[0], struct.unpack("<I", head[1:])[0]
                data = _read_exact(sock, size)
                if kind == 1:
                    out += data
                elif kind == 2:
                    err += data
                elif kind == 3:
                    code = data[0] if data else 0
                    if code:
                        raise DeviceError(f"adb failed ({code}): {err.decode(errors='replace').strip()}")
                    return bytes(out)
        except socket.timeout as exc:
            raise DeviceError(f"adb timed out: {service}") from exc
        except OSError as exc:
            raise DeviceError(f"adb failed: connection closed ({exc})") from exc


SYNC_CHUNK = 64 * 1024  # the most adb's sync protocol takes in one DATA packet


def _server_push(port: int, serial: str, data: bytes, remote: str, mode: int = 0o644) -> None:
    """``adb push`` of ``data`` to ``remote``, spoken to the adb server (its
    sync protocol: SEND, DATA chunks, DONE, then OKAY or FAIL back)."""
    with _connect(port) as sock:
        try:
            _request(sock, f"host:transport:{serial}")
            _request(sock, "sync:")
            target = f"{remote},{mode}".encode()
            packets = [b"SEND" + struct.pack("<I", len(target)) + target]
            for i in range(0, len(data), SYNC_CHUNK):
                chunk = data[i:i + SYNC_CHUNK]
                packets.append(b"DATA" + struct.pack("<I", len(chunk)) + chunk)
            packets.append(b"DONE" + struct.pack("<I", int(time.time())))
            sock.sendall(b"".join(packets))
            status, size = _read_exact(sock, 4), struct.unpack("<I", _read_exact(sock, 4))[0]
            if status == b"FAIL":
                raise DeviceError(f"adb failed: push {remote}: {_read_exact(sock, size).decode(errors='replace')}")
            if status != b"OKAY":
                raise DeviceError(f"adb failed: push {remote}: the server said {status!r}")
            sock.sendall(b"QUIT" + struct.pack("<I", 0))
        except socket.timeout as exc:
            raise DeviceError(f"adb timed out: push {remote}") from exc
        except OSError as exc:
            raise DeviceError(f"adb failed: connection closed ({exc})") from exc

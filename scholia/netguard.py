"""Process-wide network guard: Scholia may only talk to the loopback interface.

Installed on import of scholia.app. Any attempt by this process (or a library it uses) to connect to, send to, or
resolve a non-loopback host raises PermissionError. This is defence in depth on top of the code, which only ever
contacts the local Ollama endpoint.
"""
import ipaddress
import socket

_LOCAL_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost"}


def is_loopback_host(host) -> bool:
    if isinstance(host, bytes):
        host = host.decode(errors="ignore")
    host = str(host or "").strip().strip("[]").split("%")[0].lower()
    if host in _LOCAL_NAMES:
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return ip.is_loopback


def _check(addr):
    if isinstance(addr, tuple) and addr:           # AF_INET / AF_INET6; AF_UNIX addresses are str/bytes (local)
        if not is_loopback_host(addr[0]):
            raise PermissionError(f"Blocked: this application only communicates with localhost (tried {addr[0]!r}).")


_installed = False


def install():
    global _installed
    if _installed:
        return
    _installed = True
    _connect, _connect_ex, _sendto = socket.socket.connect, socket.socket.connect_ex, socket.socket.sendto
    _gai = socket.getaddrinfo

    def connect(self, addr):
        _check(addr); return _connect(self, addr)

    def connect_ex(self, addr):
        _check(addr); return _connect_ex(self, addr)

    def sendto(self, data, *args):
        _check(args[-1]); return _sendto(self, data, *args)

    def getaddrinfo(host, *a, **k):
        if host not in (None, "") and not is_loopback_host(host):
            raise PermissionError(f"Blocked: name resolution for {host!r} (only localhost is allowed).")
        return _gai(host, *a, **k)

    socket.socket.connect, socket.socket.connect_ex, socket.socket.sendto = connect, connect_ex, sendto
    socket.getaddrinfo = getaddrinfo

"""The single exit of a container: an HTTPS forward proxy for a short list of hosts.

Runs alone in its own container and uses only the standard library.
"""

import asyncio
import contextlib
import ipaddress
import socket
import sys

PORT = 3128
MAX_HEAD = 8 * 1024
HEAD_SECONDS = 10
CONNECT_SECONDS = 15
MAX_CONNECTIONS = 64


class Refused(Exception):
    pass


def check_target(head: bytes, allowed: frozenset[str]) -> str:
    """The host of a CONNECT request, if the request is allowed."""
    parts = head.split(b"\r\n", 1)[0].decode("latin-1").split(" ")

    if len(parts) != 3 or parts[0] != "CONNECT":
        raise Refused("only CONNECT")

    host, _, port = parts[1].rpartition(":")
    host = host.lower().rstrip(".")

    if port != "443":
        raise Refused("only port 443")

    # An IP literal is never on the list, because the list holds names.
    if _is_ip(host) or host not in allowed:
        raise Refused("host is not on the allow-list")

    return host


def check_addresses(addresses: list[str]) -> str:
    """One address to connect to, if every address of the name is a public one."""
    if not addresses or not all(ipaddress.ip_address(a).is_global for a in addresses):
        raise Refused("the name resolves to an address that is not public")

    return addresses[0]


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False

    return True


class Proxy:
    def __init__(self, allowed: frozenset[str]) -> None:
        self._allowed = allowed
        self._slots = asyncio.Semaphore(MAX_CONNECTIONS)

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        async with self._slots:
            try:
                await self._tunnel(reader, writer)
            except Refused as reason:
                print(f"refused: {reason}", file=sys.stderr, flush=True)
                writer.write(f"HTTP/1.1 403 {reason}\r\nContent-Length: 0\r\n\r\n".encode())
            except (OSError, TimeoutError, ValueError, asyncio.IncompleteReadError):
                writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
            finally:
                await _close(writer)

    async def _tunnel(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        async with asyncio.timeout(HEAD_SECONDS):
            head = await reader.readuntil(b"\r\n\r\n")

        host = check_target(head, self._allowed)
        loop = asyncio.get_running_loop()

        async with asyncio.timeout(CONNECT_SECONDS):
            found = await loop.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            # Connects to the checked address, so the name cannot change its mind in between.
            address = check_addresses([str(f[4][0]) for f in found])
            far_reader, far_writer = await asyncio.open_connection(address, 443)

        try:
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            await asyncio.gather(_copy(reader, far_writer), _copy(far_reader, writer))
        finally:
            await _close(far_writer)


async def _copy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    with contextlib.suppress(OSError):
        while chunk := await reader.read(64 * 1024):
            writer.write(chunk)
            await writer.drain()

        writer.write_eof()


async def _close(writer: asyncio.StreamWriter) -> None:
    with contextlib.suppress(OSError):
        await writer.drain()
        writer.close()
        await writer.wait_closed()


async def _main(allowed: frozenset[str]) -> None:
    proxy = Proxy(allowed)
    # Every interface: the proxy is reachable only from the internal networks it was joined to.
    server = await asyncio.start_server(proxy.serve, "0.0.0.0", PORT, limit=MAX_HEAD)  # noqa: S104  # nosec B104
    print("ready", flush=True)

    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(_main(frozenset(h.lower() for h in sys.argv[1:])))

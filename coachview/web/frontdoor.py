"""HTTPS and a redirect from http:// on the same port.

With --https, a link or a Home Screen icon saved as http://… would only show "cannot
open the page". This front door listens on the public port and looks at the first byte
of each connection: a TLS handshake (0x16) is passed through to the real server (uvicorn,
on a loopback socket); anything else is plain HTTP and gets a redirect to https://.
"""

import asyncio
import socket

TLS_HANDSHAKE = 0x16
HEADER_LIMIT = 16 * 1024
CHUNK = 256 * 1024


async def _pipe(reader, writer):
    try:
        while True:
            data = await reader.read(CHUNK)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        try:
            writer.close()
        except (ConnectionError, OSError):
            pass


def redirect_response(request: bytes, default_host: str) -> bytes:
    """301 to the same address with https:// (Host header and path of `request`)."""
    head = request.split(b"\r\n\r\n", 1)[0].decode("latin-1", "replace")
    lines = head.split("\r\n")
    parts = lines[0].split(" ") if lines else []
    path = parts[1] if len(parts) >= 2 and parts[1].startswith("/") else "/"
    host = default_host
    for line in lines[1:]:
        name, _, value = line.partition(":")
        if name.strip().lower() == "host" and value.strip():
            host = value.strip()
    if any(c in host + path for c in "\r\n"):
        host, path = default_host, "/"
    location = f"https://{host}{path}"
    body = f'<a href="{location}">{location}</a>\n'.encode()
    return (f"HTTP/1.1 301 Moved Permanently\r\nLocation: {location}\r\nContent-Type: text/html\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n").encode() + body


class FrontDoor:
    def __init__(self, backend_port: int, default_host: str):
        self.backend_port = backend_port
        self.default_host = default_host

    async def handle(self, reader, writer):
        try:
            first = await asyncio.wait_for(reader.read(1), timeout=30)
        except (asyncio.TimeoutError, ConnectionError, OSError):
            writer.close()
            return
        if not first:
            writer.close()
            return
        if first[0] == TLS_HANDSHAKE:
            try:
                up_reader, up_writer = await asyncio.open_connection("127.0.0.1", self.backend_port)
            except OSError:
                writer.close()
                return
            up_writer.write(first)
            await asyncio.gather(_pipe(reader, up_writer), _pipe(up_reader, writer))
            return
        request = first
        try:
            while b"\r\n\r\n" not in request and len(request) < HEADER_LIMIT:
                chunk = await asyncio.wait_for(reader.read(4096), timeout=5)
                if not chunk:
                    break
                request += chunk
            writer.write(redirect_response(request, self.default_host))
            await writer.drain()
        except (asyncio.TimeoutError, ConnectionError, OSError):
            pass
        finally:
            writer.close()


def serve(app, host: str, port: int, ssl_certfile: str, ssl_keyfile: str, default_host: str, **uvicorn_options):
    """Run uvicorn with TLS on a loopback socket and the front door on host:port (blocks)."""
    import uvicorn

    backend = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    backend.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    backend.bind(("127.0.0.1", 0))
    backend.listen(128)
    backend_port = backend.getsockname()[1]
    config = uvicorn.Config(app, ssl_certfile=ssl_certfile, ssl_keyfile=ssl_keyfile, **uvicorn_options)
    server = uvicorn.Server(config)

    async def main():
        door = FrontDoor(backend_port, default_host)
        front = await asyncio.start_server(door.handle, host, port, reuse_address=True)
        async with front:
            await server.serve(sockets=[backend])
        front.close()

    asyncio.run(main())

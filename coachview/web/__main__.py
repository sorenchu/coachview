"""Run the CoachView web server: `python -m coachview.web --help`."""

import argparse
import os
import socket
import sys
from pathlib import Path


def default_data_dir() -> Path:
    # Same folder as the desktop app on Linux, so both can share libraries.
    base = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(base) / "CoachView"


def lan_addresses() -> list[str]:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # no packet is sent; it only picks the outgoing interface
            return [s.getsockname()[0]]
    except OSError:
        return []


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m coachview.web",
                                     description="Servidor web de CoachView para usarlo desde un iPad.")
    parser.add_argument("--host", default="0.0.0.0", help="interfaz donde escuchar (por defecto, todas)")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--data-dir", type=Path, default=Path(os.environ.get("COACHVIEW_DATA") or default_data_dir()),
                        help="carpeta de datos (biblioteca de vídeos y tableros)")
    parser.add_argument("--media-dir", type=Path, default=os.environ.get("COACHVIEW_MEDIA") or None,
                        help="carpeta donde se guardan los vídeos subidos (por defecto <data-dir>/videos)")
    parser.add_argument("--password", default=os.environ.get("COACHVIEW_PASSWORD", ""),
                        help="contraseña de acceso (también con la variable COACHVIEW_PASSWORD)")
    parser.add_argument("--ffmpeg", default=os.environ.get("COACHVIEW_FFMPEG", ""), help="ruta de ffmpeg")
    args = parser.parse_args(argv)

    try:
        import uvicorn
    except ImportError:
        print("Falta uvicorn: pip install -r requirements-web.txt", file=sys.stderr)
        return 1
    from .app import create_app

    app = create_app(args.data_dir, args.media_dir, args.password, args.ffmpeg)
    server = app.state.server
    print(f"CoachView web · datos en {server.data_dir} · vídeos en {server.media_dir}")
    hosts = lan_addresses() if args.host == "0.0.0.0" else [args.host]
    for host in hosts:
        print(f"Abre en el iPad: http://{host}:{args.port}")
    if not args.password:
        print("Aviso: sin contraseña; cualquiera en tu red puede entrar (usa --password).")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning", timeout_keep_alive=30)
    return 0


if __name__ == "__main__":
    sys.exit(main())

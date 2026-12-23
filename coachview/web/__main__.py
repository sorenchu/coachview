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
    parser.add_argument("--https", action="store_true", default=bool(os.environ.get("COACHVIEW_HTTPS")),
                        help="servir por HTTPS con un certificado propio (lo necesita el dictado por voz en el iPad)")
    parser.add_argument("--cert", default=os.environ.get("COACHVIEW_CERT") or None,
                        help="certificado HTTPS propio (p. ej. de «tailscale cert»); implica --https")
    parser.add_argument("--key", default=os.environ.get("COACHVIEW_KEY") or None, help="clave del certificado --cert")
    args = parser.parse_args(argv)

    try:
        import uvicorn
    except ImportError:
        print("Falta uvicorn: pip install -r requirements-web.txt", file=sys.stderr)
        return 1
    from .app import create_app

    hosts = lan_addresses() if args.host == "0.0.0.0" else [args.host]
    ssl = {}
    ca_path = None
    if args.cert or args.key:
        if not (args.cert and args.key):
            print("--cert y --key van juntos", file=sys.stderr)
            return 1
        ssl = {"ssl_certfile": args.cert, "ssl_keyfile": args.key}
    elif args.https:
        from .tls import TlsError, default_hosts, ensure_certificates
        try:
            ca_path, cert, key = ensure_certificates(args.data_dir / "tls", default_hosts(hosts))
        except TlsError as exc:
            print(f"No se pudo crear el certificado HTTPS: {exc}", file=sys.stderr)
            return 1
        ssl = {"ssl_certfile": str(cert), "ssl_keyfile": str(key)}

    app = create_app(args.data_dir, args.media_dir, args.password, args.ffmpeg, ca_path)
    server = app.state.server
    scheme = "https" if ssl else "http"
    print(f"CoachView web · datos en {server.data_dir} · vídeos en {server.media_dir}")
    for host in hosts:
        print(f"Abre en el iPad: {scheme}://{host}:{args.port}")
    if ca_path:
        print(f"Primera vez en el iPad: descarga {scheme}://{hosts[0] if hosts else 'localhost'}:{args.port}/ca.crt, "
              "instala el perfil y actívalo en Ajustes › General › Información › Ajustes de confianza de certificados.")
    elif not ssl:
        print("El dictado por voz en el iPad necesita HTTPS: arranca con --https.")
    if not args.password:
        print("Aviso: sin contraseña; cualquiera en tu red puede entrar (usa --password).")
    if ssl:
        # Same port: https:// is served, and http:// (old links, Home Screen icons) is redirected to it.
        from .frontdoor import serve
        serve(app, args.host, args.port, default_host=f"{hosts[0] if hosts else 'localhost'}:{args.port}",
              log_level="warning", timeout_keep_alive=30, **ssl)
    else:
        uvicorn.run(app, host=args.host, port=args.port, log_level="warning", timeout_keep_alive=30)
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Entry point for starting the ControlWallet local web application."""

from __future__ import annotations

import argparse
import shutil
import socket
import subprocess
import threading
import time
import webbrowser

from controlwallet.server import create_server, get_local_lan_ips


def _find_available_port(host: str, preferred_port: int) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, preferred_port))
            return preferred_port
        except OSError:
            pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def _open_browser(url: str, app_mode: bool) -> None:
    time.sleep(0.45)
    if app_mode:
        for exe in ("msedge", "chrome", "google-chrome"):
            path = shutil.which(exe)
            if path:
                try:
                    subprocess.Popen([path, f"--app={url}"])
                    return
                except OSError:
                    pass
    webbrowser.open(url)


def main() -> None:
    parser = argparse.ArgumentParser(description="ControlWallet — Finanzas y ahorro local")
    parser.add_argument("--host", default="127.0.0.1", help="Dirección local (por defecto 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Puerto HTTP (por defecto 8765)")
    parser.add_argument("--lan", action="store_true", help="Permitir acceso desde otros dispositivos en tu Wi-Fi local")
    parser.add_argument("--no-browser", action="store_true", help="No abrir el navegador automáticamente")
    parser.add_argument("--app", action="store_true", help="Intentar abrir en modo ventana de aplicación")
    args = parser.parse_args()

    bind_host = "0.0.0.0" if args.lan else args.host
    port = _find_available_port(bind_host, args.port)
    server = create_server(host=bind_host, port=port)
    local_url = f"http://127.0.0.1:{port}"

    if port != args.port:
        print(f"Aviso: el puerto {args.port} ya estaba en uso. Usando el puerto {port}.")
    print(f"ControlWallet iniciado en {local_url}")
    if bind_host == "0.0.0.0":
        lan_ips = get_local_lan_ips()
        if lan_ips:
            for ip in lan_ips:
                print(f"Acceso desde el móvil (misma Wi-Fi): http://{ip}:{port}")
        else:
            print("Modo Wi-Fi activo, pero no se pudo detectar la IP local automáticamente.")
    print("Tus datos se guardan localmente en data/controlwallet.db")
    print("Pulsa Ctrl+C para cerrar el servidor.")

    if not args.no_browser:
        threading.Thread(target=_open_browser, args=(local_url, args.app), daemon=True).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nCerrando ControlWallet...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

"""Obtiene la dirección IP local activa de la máquina en la red actual."""
import socket


def get_local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        # Conexión UDP no envía paquetes reales pero resuelve la IP de interfaz de salida
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


if __name__ == "__main__":
    print(get_local_ip())

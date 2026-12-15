import json
import subprocess
import sys
import threading
import time
import os
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

PYTHON_DIR = Path(__file__).resolve().parent
WEB_ROOT = PYTHON_DIR.parent
REFRESH_INTERVALS_MS = {
	"TMB": 30 * 1000,
	"FGC": 30 * 1000,
	"TRAM": 10 * 1000,
	"Rodalies": 30 * 1000, #Podrien ser 10 segons però s'ha posat 30s perquè es consulta info del trip_updates)
}
API_PORT = int(os.environ.get("PORT", "5501"))

SOURCES = {
	"TMB": {
		"script": PYTHON_DIR / "sources" / "tmb_metro.py",
		"data": PYTHON_DIR / "tmb_metro_vehicles_normalized.json"
	},
	"FGC": {
		"script": PYTHON_DIR / "sources" / "fgc.py",
		"data": PYTHON_DIR / "fgc_vehicles_normalized.json"
	},
	"TRAM": {
		"script": PYTHON_DIR / "sources" / "tram.py",
		"data": PYTHON_DIR / "tram_vehicles_normalized.json"
	},
	"Rodalies": {
		"script": PYTHON_DIR / "sources" / "rodalies.py",
		"data": PYTHON_DIR / "rodalies_vehicles_normalized.json"
	},
}

vehicles_lock = threading.Lock()
vehicles_by_source = {name: [] for name in SOURCES}


def clear_failed_source(name):
	with vehicles_lock:
		vehicles_by_source[name] = []


def normalize_vehicle(vehicle, source_name):
	position = vehicle.get("posicio")
	if not isinstance(position, dict):
		position = None
	else:
		position = {
			"lat": position.get("lat"),
			"lon": position.get("lon")
		}

	estimated_arrival_time = vehicle.get(
		"estimated_arrival_time",
		vehicle.get("arrival_time")
	)

	normalized = {
		"vehicle_id": vehicle.get("vehicle_id"),
		"operador": vehicle.get("operador") or source_name,
		"route_id": vehicle.get("route_id"),
		"route_short_name": vehicle.get("route_short_name"),
		"route_long_name": vehicle.get("route_long_name"),
		"route_color": vehicle.get("route_color"),
		"trip_id": vehicle.get("trip_id"),
		"destinacio": vehicle.get("destinacio"),
		"posicio": position,
		"source": vehicle.get("source"),
		"next_stop_id": vehicle.get("next_stop_id"),
		"next_stop_name": vehicle.get("next_stop_name"),
		"estimated_arrival_time": estimated_arrival_time,
		"delay_minutes": vehicle.get("delay_minutes"),
		"service_status": vehicle.get("service_status"),
		"last_update": vehicle.get("last_update")
	}
	if vehicle.get("network_id") is not None:
		normalized["network_id"] = vehicle["network_id"]
	if vehicle.get("alteracions"):
		normalized["alteracions"] = vehicle["alteracions"]
	if vehicle.get("descripcio"):
		normalized["descripcio"] = vehicle["descripcio"]
	if vehicle.get("descripcio_i18n"):
		normalized["descripcio_i18n"] = vehicle["descripcio_i18n"]
	return normalized


def load_vehicles(path):
	try:
		data = json.loads(path.read_text(encoding="utf-8"))
	except (OSError, json.JSONDecodeError):
		return None

	return data if isinstance(data, list) else None



def refresh_source(name, source):
    try:
        result = subprocess.run(
            [sys.executable, "-u", str(source["script"])],
            cwd=PYTHON_DIR,
            capture_output=True,
            text=True,
            timeout=120
        )

    except subprocess.TimeoutExpired as error:
        stdout = error.stdout or ""
        stderr = error.stderr or ""

        if isinstance(stdout, bytes):
            stdout = stdout.decode("utf-8", errors="replace")

        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", errors="replace")

        print(
            f"[{name}] Timeout después de 120 segundos.",
            flush=True
        )

        details = (stdout + "\n" + stderr).strip()

        if details:
            print(
                f"[{name}] Última salida del script:\n{details[-3000:]}",
                flush=True
            )

        # Conservamos los últimos datos válidos.
        return False

    except OSError as error:
        print(f"[{name}] Error de ejecución: {error}", flush=True)
        return False

    if result.returncode != 0:
        details = (result.stderr or result.stdout).strip()
        print(
            f"[{name}] Error al actualizar:\n{details[-3000:]}",
            flush=True
        )
        return False

    data = load_vehicles(source["data"])

    if data is None:
        print(
            f"[{name}] El archivo generado no contiene una lista JSON válida.",
            flush=True
        )
        return False

    with vehicles_lock:
        vehicles_by_source[name] = data

    print(f"[{name}] Vehículos actualizados: {len(data)}", flush=True)
    return True


def update_source_loop(name, source, interval_ms):
    while True:
        started = time.monotonic()
        success = refresh_source(name, source)

        elapsed = time.monotonic() - started
        remaining = interval_ms / 1000 - elapsed

        # Si falla, esperamos otro intervalo antes de reintentar.
        if not success:
            time.sleep(interval_ms / 1000)
        else:
            time.sleep(max(0, remaining))


class RequestHandler(SimpleHTTPRequestHandler):
	def end_headers(self):
		request_url = urlsplit(self.path)
		origin = self.headers.get("Origin")
		if origin and request_url.path.startswith("/api/"):
			parsed_origin = urlsplit(origin)
			if (
				parsed_origin.scheme in {"http", "https"}
				and parsed_origin.hostname in {"localhost", "127.0.0.1", "::1"}
			):
				self.send_header("Access-Control-Allow-Origin", origin)
				self.send_header("Vary", "Origin")
		super().end_headers()

	def do_GET(self):
		path = urlsplit(self.path).path

		# Redirigir la URL principal al visor
		if path in ("/", "/html"):
			self.send_response(302)
			self.send_header("Location", "/html/")
			self.end_headers()
			return

		# API de vehículos
		if path == "/api/vehicles":
			with vehicles_lock:
				vehicles = [
					normalize_vehicle(vehicle, name)
					for name, source_vehicles in vehicles_by_source.items()
					for vehicle in source_vehicles
					if isinstance(vehicle, dict)
				]

			body = json.dumps(vehicles, ensure_ascii=False).encode("utf-8")
			self.send_response(200)
			self.send_header("Content-Type", "application/json; charset=utf-8")
			self.send_header("Cache-Control", "no-store")
			self.send_header("Content-Length", str(len(body)))
			self.end_headers()
			self.wfile.write(body)
			return

		# Archivos del visor
		if path.startswith((
		    "/html/",
		    "/css/",
		    "/js/",
		    "/icons/",
		    "/shapes/",
		    "/gtfs_tmob/"
		)):
		    super().do_GET()
		    return

		self.send_error(404)

	def list_directory(self, path):
		self.send_error(404)
		return None


if __name__ == "__main__":
	for name, source in SOURCES.items():
		threading.Thread(
			target=update_source_loop,
			args=(name, source, REFRESH_INTERVALS_MS[name]),
			daemon=True
		).start()

	handler = partial(RequestHandler, directory=str(WEB_ROOT))
	server = ThreadingHTTPServer(("0.0.0.0", API_PORT), handler)
	print(f"API escuchando en el puerto {API_PORT}", flush=True)
	server.serve_forever()

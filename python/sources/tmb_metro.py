import csv
import hashlib
import json
import math
import os
import re
import statistics
import tempfile
import time
import unicodedata
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import requests


API_BASE_URL = "https://api.tmb.cat/v1/itransit/metro/estacions"
ALERTS_URL = "https://api.tmb.cat/v1/alerts/metro/channels/WEB"
PROJECT_DIR = Path(__file__).resolve().parents[2]
PYTHON_DIR = Path(__file__).resolve().parents[1]
GTFS_DIR = PROJECT_DIR / "gtfs_tmob"
ENV_FILE = PYTHON_DIR / ".env"
OUTPUT_FILE = PYTHON_DIR / "tmb_metro_vehicles_normalized.json"
REQUEST_TIMEOUT = 15
STATION_ID_PATTERN = re.compile(r"^TMB_1\.(\d+)$")
ROUTE_SHAPE_CACHE_VERSION = 1


def load_dotenv():
    if not ENV_FILE.exists():
        return

    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("\"'")
        if key and value:
            os.environ.setdefault(key, value)


def get_credentials():
    load_dotenv()
    app_id = os.environ.get("TMB_APP_ID", "").strip()
    app_key = os.environ.get("TMB_APP_KEY", "").strip()
    if not app_id or not app_key:
        raise RuntimeError(
            "Falten les credencials de TMB. Copia python/.env.example a "
            "python/.env i introdueix-hi TMB_APP_ID i TMB_APP_KEY."
        )
    return app_id, app_key


def load_stations():
    stations = {}
    with (GTFS_DIR / "stops.txt").open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        for row in csv.DictReader(file):
            match = STATION_ID_PATTERN.fullmatch(row.get("stop_id", ""))
            if not match:
                continue
            station_id = match.group(1)
            stations.setdefault(station_id, row)
    if not stations:
        raise ValueError("No s'han trobat estacions de metro al fitxer GTFS stops.txt.")
    return stations


def load_routes():
    routes = {}
    with (GTFS_DIR / "routes.txt").open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        for row in csv.DictReader(file):
            short_name = row.get("route_short_name")
            if short_name and row.get("route_type") == "1":
                routes[short_name.strip().upper()] = row
    return routes


def fetch_station_prediction(station_id, credentials, session=requests):
    app_id, app_key = credentials
    response = session.get(
        API_BASE_URL,
        params={"estacions": station_id, "app_id": app_id, "app_key": app_key},
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError(f"La previsió de l'estació {station_id} no és un objecte JSON.")
    return payload


def prediction_records(payload, requested_station_id):
    records = []
    lines = payload.get("linies")
    if not isinstance(lines, list):
        raise ValueError("La resposta TMB no conté la llista 'linies'.")

    for line in lines:
        if not isinstance(line, dict):
            continue
        stations = line.get("estacions", [])
        if not isinstance(stations, list):
            continue
        for station in stations:
            if not isinstance(station, dict):
                continue
            station_code = station.get("codi_estacio")
            if (
                station_code is None
                or str(station_code) != str(requested_station_id)
            ):
                continue
            trajectories = station.get("linies_trajectes", [])
            if not isinstance(trajectories, list):
                continue
            for trajectory in trajectories:
                if not isinstance(trajectory, dict):
                    continue
                trains = trajectory.get("propers_trens", [])
                if not isinstance(trains, list):
                    continue
                for train in trains:
                    if isinstance(train, dict):
                        records.append({
                            **line,
                            **station,
                            **trajectory,
                            **train,
                        })
    return records


def get_value(record, *keys):
    for key in keys:
        value = record.get(key)
        if value is not None and value != "":
            return value
    return None


def parse_arrival_timestamp(value):
    if isinstance(value, bool):
        return None
    try:
        timestamp = float(value) / 1000
    except (TypeError, ValueError):
        return None
    if not math.isfinite(timestamp):
        return None
    return timestamp


def parse_wait_minutes(value, now=None):
    arrival_timestamp = parse_arrival_timestamp(value)
    if arrival_timestamp is None:
        return None
    seconds_remaining = arrival_timestamp - (time.time() if now is None else now)
    if seconds_remaining <= 0:
        return None
    return math.ceil(seconds_remaining / 60)


def api_timestamp_to_iso(value, fallback):
    try:
        timestamp = float(value) / 1000
        return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()
    except (TypeError, ValueError, OSError, OverflowError):
        return fallback


def normalize_station_predictions(
    station_id,
    station,
    payload,
    routes,
    last_update,
):
    vehicles = []
    now = time.time()
    for index, record in enumerate(prediction_records(payload, station_id)):
        if not isinstance(record, dict):
            continue
        line = get_value(
            record,
            "codi_linia",
            "nom_linia",
        )
        arrival_timestamp = parse_arrival_timestamp(record.get("temps_arribada"))
        wait = parse_wait_minutes(record.get("temps_arribada"), now)
        try:
            position = {
                "lat": float(station["stop_lat"]),
                "lon": float(station["stop_lon"]),
            }
        except (KeyError, TypeError, ValueError):
            continue
        if not line or wait is None:
            continue

        route_short_name = str(
            get_value(record, "nom_linia") or line
        ).strip().upper()
        route = routes.get(route_short_name, {})
        destination = record.get("desti_trajecte")
        service_id = record.get("codi_servei")
        via = record.get("codi_via")
        vehicles.append({
            "vehicle_id": (
                f"TMB_METRO_{station_id}_{route_short_name}_{via}_"
                f"{service_id if service_id is not None else index}"
            ),
            "operador": "TMB",
            "route_id": route.get("route_id"),
            "route_type": "1",
            "route_short_name": route_short_name,
            "route_long_name": route.get("route_long_name") or route_short_name,
            "route_color": record.get("color_linia") or route.get("route_color"),
            "trip_id": record.get("codi_trajecte"),
            "destinacio": destination,
            "posicio": position,
            "source": "trip updates",
            "next_stop_id": station.get("stop_id"),
            "next_stop_name": station.get("stop_name"),
            "estimated_arrival_time": wait,
            "service_status": "Sense incidències",
            "last_update": last_update,
            "_service_id": str(service_id) if service_id is not None else None,
            "_station_id": station.get("stop_id"),
            "_arrival_timestamp": arrival_timestamp,
        })
    return vehicles


def normalize_name(value):
    text = unicodedata.normalize("NFKD", str(value or ""))
    return " ".join(
        text.encode("ascii", "ignore").decode("ascii").casefold().split()
    )


def distance_m(first, second):
    lat1, lon1 = map(math.radians, first)
    lat2, lon2 = map(math.radians, second)
    delta_lat = lat2 - lat1
    delta_lon = lon2 - lon1
    haversine = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(delta_lon / 2) ** 2
    )
    return 6_371_008.8 * 2 * math.atan2(
        math.sqrt(haversine),
        math.sqrt(1 - haversine),
    )


def cumulative_distances(coordinates):
    distances = [0.0]
    for first, second in zip(coordinates, coordinates[1:]):
        distances.append(distances[-1] + distance_m(
            (first[1], first[0]),
            (second[1], second[0]),
        ))
    return distances


def nearest_distance_on_path(point, coordinates, distances):
    latitude, longitude = point
    scale_x = 111_320 * math.cos(math.radians(latitude))
    scale_y = 110_540
    closest = None

    for index, (first, second) in enumerate(zip(coordinates, coordinates[1:])):
        start_x = (first[0] - longitude) * scale_x
        start_y = (first[1] - latitude) * scale_y
        delta_x = (second[0] - first[0]) * scale_x
        delta_y = (second[1] - first[1]) * scale_y
        segment_length_squared = delta_x * delta_x + delta_y * delta_y
        if segment_length_squared == 0:
            fraction = 0.0
        else:
            fraction = max(
                0.0,
                min(
                    1.0,
                    -(start_x * delta_x + start_y * delta_y)
                    / segment_length_squared,
                ),
            )
        offset_x = start_x + fraction * delta_x
        offset_y = start_y + fraction * delta_y
        distance_squared = offset_x * offset_x + offset_y * offset_y
        if closest is None or distance_squared < closest[0]:
            segment_length = distances[index + 1] - distances[index]
            closest = (
                distance_squared,
                distances[index] + fraction * segment_length,
            )

    if closest is None or closest[0] > 300 ** 2:
        return None
    return closest[1]


def point_at_distance(coordinates, distances, target_distance):
    target_distance = max(0.0, min(target_distance, distances[-1]))
    for index, segment_end in enumerate(distances[1:]):
        if target_distance <= segment_end:
            segment_start = distances[index]
            segment_length = segment_end - segment_start
            fraction = (
                0.0
                if segment_length == 0
                else (target_distance - segment_start) / segment_length
            )
            first = coordinates[index]
            second = coordinates[index + 1]
            return {
                "lat": first[1] + (second[1] - first[1]) * fraction,
                "lon": first[0] + (second[0] - first[0]) * fraction,
            }
    return {"lat": coordinates[-1][1], "lon": coordinates[-1][0]}


def route_shape_cache_path(gtfs_dir):
    identity = hashlib.sha256(
        str(gtfs_dir.resolve()).encode("utf-8")
    ).hexdigest()[:16]
    return Path(tempfile.gettempdir()) / f"tmb-metro-route-shapes-{identity}.json"


def build_route_paths(gtfs_dir, routes, stations):
    route_names_by_id = {
        route["route_id"]: route_name
        for route_name, route in routes.items()
        if route.get("route_id")
    }
    references = {}
    with (gtfs_dir / "trips.txt").open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        for trip in csv.DictReader(file):
            route_name = route_names_by_id.get(trip.get("route_id"))
            destination = trip.get("trip_headsign", "").strip()
            shape_id = trip.get("shape_id")
            key = (route_name, normalize_name(destination))
            if route_name and destination and shape_id and key not in references:
                references[key] = (destination, shape_id)

    shape_ids = {shape_id for _, shape_id in references.values()}
    shape_points = {shape_id: [] for shape_id in shape_ids}
    with (gtfs_dir / "shapes.txt").open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        for point in csv.DictReader(file):
            shape_id = point.get("shape_id")
            if shape_id not in shape_points:
                continue
            try:
                shape_points[shape_id].append((
                    int(point["shape_pt_sequence"]),
                    float(point["shape_pt_lon"]),
                    float(point["shape_pt_lat"]),
                ))
            except (KeyError, TypeError, ValueError):
                continue

    station_points = {}
    for station in stations.values():
        try:
            station_points[station["stop_id"]] = (
                float(station["stop_lat"]),
                float(station["stop_lon"]),
            )
        except (KeyError, TypeError, ValueError):
            continue

    paths = {}
    for (route_name, normalized_destination), (
        destination,
        shape_id,
    ) in references.items():
        points = sorted(shape_points[shape_id])
        coordinates = [[longitude, latitude] for _, longitude, latitude in points]
        if len(coordinates) < 2:
            continue
        distances = cumulative_distances(coordinates)
        station_distances = {}
        for stop_id, point in station_points.items():
            path_distance = nearest_distance_on_path(point, coordinates, distances)
            if path_distance is not None:
                station_distances[stop_id] = path_distance
        if not station_distances:
            continue

        paths.setdefault(route_name, {})[normalized_destination] = {
            "destination": destination,
            "coordinates": coordinates,
            "cumulative_m": distances,
            "station_distances": station_distances,
        }
    return paths


def load_route_paths(gtfs_dir, routes, stations):
    source_files = (
        gtfs_dir / "routes.txt",
        gtfs_dir / "trips.txt",
        gtfs_dir / "shapes.txt",
        gtfs_dir / "stops.txt",
    )
    signature = {
        path.name: [path.stat().st_mtime_ns, path.stat().st_size]
        for path in source_files
    }
    cache_path = route_shape_cache_path(gtfs_dir)
    try:
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        cache = None
    if (
        isinstance(cache, dict)
        and cache.get("version") == ROUTE_SHAPE_CACHE_VERSION
        and cache.get("signature") == signature
        and isinstance(cache.get("paths"), dict)
    ):
        return cache["paths"]

    paths = build_route_paths(gtfs_dir, routes, stations)
    try:
        cache_path.write_text(
            json.dumps({
                "version": ROUTE_SHAPE_CACHE_VERSION,
                "signature": signature,
                "paths": paths,
            }),
            encoding="utf-8",
        )
    except OSError as error:
        print(f"[TMB_METRO] No s'ha pogut desar la memòria cau GTFS: {error}", flush=True)
    return paths


def estimate_vehicle_positions(vehicles, route_paths, now=None):
    now = time.time() if now is None else now
    grouped = {}
    stationary = []
    for vehicle in vehicles:
        route_name = vehicle.get("route_short_name")
        destination = normalize_name(vehicle.get("destinacio"))
        service_id = vehicle.get("_service_id")
        path = route_paths.get(route_name, {}).get(destination)
        station_id = vehicle.get("_station_id")
        station_distance = (
            path.get("station_distances", {}).get(station_id)
            if path
            else None
        )
        if service_id is None or path is None or station_distance is None:
            item = dict(vehicle)
            item["source"] = "trip updates (station position)"
            stationary.append(item)
            continue
        key = (route_name, destination, service_id)
        grouped.setdefault(key, []).append((vehicle, path, station_distance))

    results = stationary
    for (route_name, destination, service_id), entries in grouped.items():
        by_station = {}
        for vehicle, path, station_distance in entries:
            station_id = vehicle.get("_station_id")
            current = by_station.get(station_id)
            if current is None or (
                vehicle["_arrival_timestamp"] < current[0]["_arrival_timestamp"]
            ):
                by_station[station_id] = (vehicle, path, station_distance)

        ordered = sorted(
            by_station.values(),
            key=lambda entry: entry[2],
        )
        speeds = []
        for first, second in zip(ordered, ordered[1:]):
            first_vehicle, _, first_distance = first
            second_vehicle, _, second_distance = second
            elapsed = (
                second_vehicle["_arrival_timestamp"]
                - first_vehicle["_arrival_timestamp"]
            )
            distance = second_distance - first_distance
            if elapsed > 0 and distance > 0:
                speed = distance / elapsed
                if 2 <= speed <= 35:
                    speeds.append(speed)

        first_vehicle, path, first_distance = ordered[0]
        if speeds:
            speed = statistics.median(speeds)
            seconds_to_station = max(
                0.0,
                first_vehicle["_arrival_timestamp"] - now,
            )
            position_distance = first_distance - speed * seconds_to_station
            position = point_at_distance(
                path["coordinates"],
                path["cumulative_m"],
                position_distance,
            )
            source = "estimated position"
        else:
            position = dict(first_vehicle["posicio"])
            source = "trip updates"

        result = dict(first_vehicle)
        result.update({
            "vehicle_id": (
                f"TMB_METRO_{route_name}_{first_vehicle.get('trip_id') or destination}_"
                f"{service_id}"
            ),
            "posicio": position,
            "source": source,
            "estimated_arrival_time": max(
                0,
                math.ceil(
                    (first_vehicle["_arrival_timestamp"] - now) / 60
                ),
            ),
        })
        results.append(result)

    for vehicle in results:
        vehicle.pop("_service_id", None)
        vehicle.pop("_station_id", None)
        vehicle.pop("_arrival_timestamp", None)
    return results


def fetch_metro_alerts(credentials, session=requests):
    app_id, app_key = credentials
    response = session.get(
        ALERTS_URL,
        params={"app_id": app_id, "app_key": app_key},
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("La resposta d'alertes de TMB no és un objecte JSON.")
    data = payload.get("data", {})
    alerts = data.get("alerts", []) if isinstance(data, dict) else []
    return alerts if isinstance(alerts, list) else []


def index_metro_alerts(alerts):
    per_line = defaultdict(list)
    per_station = defaultdict(list)
    for alert in alerts:
        if not isinstance(alert, dict):
            continue
        publications = alert.get("publications") or []
        title_i18n = {}
        description_i18n = {}
        for publication in publications:
            if not isinstance(publication, dict):
                continue
            for language, suffix in (("ca", "Ca"), ("es", "Es"), ("en", "En")):
                title = publication.get(f"header{suffix}")
                description = publication.get(f"text{suffix}")
                if title:
                    title_i18n.setdefault(language, str(title).strip())
                if description:
                    description_i18n.setdefault(language, str(description).strip())
        if not title_i18n and not description_i18n:
            continue
        items = [{
            "title_i18n": title_i18n,
            "description_i18n": description_i18n,
        }]
        for entity in alert.get("entities") or []:
            if not isinstance(entity, dict):
                continue
            line_code = entity.get("line_code")
            line_name = entity.get("line_name")
            station_code = entity.get("station_code")
            for value in (line_code, line_name):
                if value:
                    key = str(value).strip().upper()
                    per_line.setdefault(key, []).extend(items)
                    if key.startswith("L") and key[1:].isdigit():
                        per_line.setdefault(key[1:], []).extend(items)
            if station_code:
                per_station.setdefault(str(station_code).strip(), []).extend(items)
    return per_line, per_station


def add_metro_alert_data(vehicle, per_line, per_station):
    candidates = []
    route_key = str(vehicle.get("route_short_name") or "").strip().upper()
    candidates.extend(per_line.get(route_key, []))
    if route_key.startswith("L"):
        candidates.extend(per_line.get(route_key[1:], []))
    station_id = str(vehicle.get("next_stop_id") or "").strip()
    if station_id.startswith("TMB_1."):
        station_code = station_id.rsplit(".", 1)[-1]
        candidates.extend(per_station.get(station_code, []))

    unique = []
    seen = set()
    for alert in candidates:
        key = (
            repr(alert.get("title_i18n")),
            repr(alert.get("description_i18n")),
        )
        if key not in seen:
            seen.add(key)
            unique.append(alert)
    titles = list(dict.fromkeys(
        alert["title"] for alert in unique if alert.get("title")
    ))
    descriptions = list(dict.fromkeys(
        alert["description"] for alert in unique if alert.get("description")
    ))
    if not unique:
        vehicle["alteracions"] = "none"
        return
    vehicle["alteracions"] = "active"
    combined_i18n = {}
    for language in ("ca", "es", "en"):
        alert_texts = []
        for alert in unique:
            pair = [
                text
                for text in (
                    alert.get("title_i18n", {}).get(language),
                    alert.get("description_i18n", {}).get(language),
                )
                if text
            ]
            if pair:
                alert_texts.append("\n\n".join(dict.fromkeys(pair)))
        if alert_texts:
            combined_i18n[language] = "\n\n".join(dict.fromkeys(alert_texts))
    combined_i18n = {language: text for language, text in combined_i18n.items() if text}
    if combined_i18n:
        vehicle["descripcio_i18n"] = combined_i18n
        vehicle["descripcio"] = (
            combined_i18n.get("ca")
            or combined_i18n.get("es")
            or combined_i18n.get("en")
        )


def fetch_vehicles(stations, credentials, routes, route_paths):
    vehicles = []
    session = requests.Session()
    station_ids = list(stations)
    failed_stations = []
    for station_id in station_ids:
        try:
            payload = fetch_station_prediction(station_id, credentials, session)
        except requests.RequestException as error:
            status_code = (
                error.response.status_code
                if error.response is not None
                else None
            )
            failed_stations.append((station_id, status_code))
            continue
        fallback_update = datetime.now(timezone.utc).isoformat()
        last_update = api_timestamp_to_iso(
            payload.get("timestamp"),
            fallback_update,
        )
        vehicles.extend(
            normalize_station_predictions(
                station_id,
                stations[station_id],
                payload,
                routes,
                last_update,
            )
        )
        time.sleep(0.1)
    if failed_stations:
        if len(failed_stations) == len(station_ids):
            station_id, status_code = failed_stations[0]
            status = f"HTTP {status_code}" if status_code else "error de connexió"
            raise RuntimeError(
                f"No s'ha pogut consultar cap estació de Metro; "
                f"la primera fallada ha estat a l'estació {station_id} ({status})."
            )
        failed_summary = ", ".join(
            f"{station} (HTTP {status})" if status else f"{station} (connexió)"
            for station, status in failed_stations[:5]
        )
        print(
            f"[TMB_METRO] No s'han pogut consultar {len(failed_stations)} "
            f"de {len(station_ids)} estacions: {failed_summary}.",
            flush=True,
        )
    return estimate_vehicle_positions(vehicles, route_paths)


def main():
    credentials = get_credentials()
    stations = load_stations()
    routes = load_routes()
    route_paths = load_route_paths(GTFS_DIR, routes, stations)
    vehicles = fetch_vehicles(stations, credentials, routes, route_paths)
    try:
        metro_alerts = fetch_metro_alerts(credentials)
        per_line, per_station = index_metro_alerts(metro_alerts)
        for vehicle in vehicles:
            add_metro_alert_data(vehicle, per_line, per_station)
    except (requests.RequestException, ValueError) as error:
        print(f"[TMB_METRO] No s'han pogut carregar les alertes: {error}", flush=True)
        for vehicle in vehicles:
            vehicle["alteracions"] = "none"
    OUTPUT_FILE.write_text(
        json.dumps(vehicles, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Previsions de Metro processades: {len(vehicles)}")
    print(f"JSON actualitzat a: {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
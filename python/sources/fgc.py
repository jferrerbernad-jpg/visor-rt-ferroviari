import csv
import os
import sys
import json
import requests
from pathlib import Path
import pandas as pd
from google.transit import gtfs_realtime_pb2
from google.protobuf.message import DecodeError

if __package__:
    from .gtfs_delay import (
        estimate_gtfs_delay_minutes,
        load_operator_schedules,
        service_status_for_delay,
    )
else:
    from gtfs_delay import (
        estimate_gtfs_delay_minutes,
        load_operator_schedules,
        service_status_for_delay,
    )


# ============================================================
# CONFIGURACIÓ
# ============================================================

FGC_API = "https://dadesobertes.fgc.cat/api/explore/v2.1/catalog/datasets"
GTFS_DIR = Path(__file__).resolve().parents[2] / "gtfs_tmob"
schedules = load_operator_schedules(GTFS_DIR, prefixes=("FGC_",), use_cache=True)
if os.environ.get("BUILD_CACHE_ONLY"):
    sys.exit(0)

FGC_COLORS = {
    "L6": "797FBC", "L7": "B2600B", "L8": "E274AA", "L12": "B2AED3",
    "R5": "3DBFC3", "R50": "00738A", "R53": "3DBFC3",
    "R6": "B3B3B3", "R60": "5B5B5B", "R63": "B3B3B3",
    "RL1": "FF8000", "FV": "0A57A3",
    "L1": "000000", "MM": "000000", "BUSBV": "000000",
}


# FGC Vehicle Positions
VEHICLE_POSITIONS_URL = "https://dadesobertes.fgc.cat/api/explore/v2.1/catalog/datasets/vehicle-positions-gtfs_realtime/files/d286964db2d107ecdb1344bf02f7b27b"
TRIP_UPDATES_URL = "https://dadesobertes.fgc.cat/api/explore/v2.1/catalog/datasets/trip-updates-gtfs_realtime/files/735985017f62fd33b2fe46e31ce53829"
ALERTS_URL = "https://dadesobertes.fgc.cat/api/explore/v2.1/catalog/datasets/alerts-gtfs_realtime/files/02f92ddc6d2712788903e54468542936"

def carregar_registres_gtfs(dataset_id):
    registres = []
    limit = 100
    offset = 0

    while True:
        response = requests.get(
            f"{FGC_API}/{dataset_id}/records",
            params={
                "limit": limit,
                "offset": offset
            },
            timeout=30
        )
        data = response.json()
        pagina = data.get("results", [])

        if not pagina:
            break

        registres.extend(pagina)
        offset += limit

        if len(registres) >= data.get("total_count", 0):
            break

    return registres


def carregar_trips_gtfs(trip_ids):
    registres = []

    for inici in range(0, len(trip_ids), 50):
        ids_lot = trip_ids[inici:inici + 50]
        ids_filtre = ", ".join(
            f'"{trip_id}"'
            for trip_id in ids_lot
        )

        response = requests.get(
            f"{FGC_API}/trips/records",
            params={
                "limit": 100,
                "where": f"trip_id IN ({ids_filtre})"
            },
            timeout=30
        )
        response.raise_for_status()
        registres.extend(response.json().get("results", []))

    return registres


stops = carregar_registres_gtfs("gtfs_stops")
routes = carregar_registres_gtfs("gtfs_routes")


# ============================================================
# 2. SEPARAR PREFIX DELS IDS
# ============================================================

def separar_prefix(value):
    if pd.isna(value):
        return None, None

    value = str(value)

    if "_" in value:
        prefix, clean_id = value.split("_", 1)
        return prefix, clean_id

    return None, value


STOPS = {}

for stop in stops:
    prefix, clean_stop_id = separar_prefix(stop.get("stop_id"))
    coordinates = stop.get("stop_coordinates") or {}
    STOPS[(prefix, clean_stop_id)] = {
        "stop_id": stop.get("stop_id"),
        "stop_name": stop.get("stop_name"),
        "lat": coordinates.get("lat"),
        "lon": coordinates.get("lon")
    }


# ============================================================
# 6. PREPARAR ROUTES
# ============================================================

ROUTES = {
    str(route.get("route_id")): route
    for route in routes
    if route.get("route_id") is not None
}

def _norm_route_id(value):
    return str(value or "").strip().removeprefix("FGC_")


ROUTES_NORM = {_norm_route_id(k): v for k, v in ROUTES.items()}

STATIC_ROUTES = {}
with (GTFS_DIR / "routes.txt").open(encoding="utf-8-sig", newline="") as f:
    for row in csv.DictReader(f):
        if row.get("route_id", "").startswith("FGC_"):
            STATIC_ROUTES[_norm_route_id(row["route_id"])] = row
            STATIC_ROUTES[(row.get("route_short_name") or "").strip().upper()] = row

# ============================================================
# 7. DESCARGAR TRIP UPDATES FGC
# ============================================================

response = requests.get(
    VEHICLE_POSITIONS_URL,
    timeout=30
)

response.raise_for_status()


print(
    f"Status VehiclePositions FGC: "
    f"{response.status_code}"
)

print(
    f"Bytes rebuts: "
    f"{len(response.content)}"
)


# ============================================================
# 8. PARSEJAR PROTOBUF
# ============================================================

feed = gtfs_realtime_pb2.FeedMessage()

feed.ParseFromString(
    response.content
)

vehicle_positions = [
    entity.vehicle
    for entity in feed.entity
    if entity.HasField("vehicle")
]

trip_updates_response = requests.get(
    TRIP_UPDATES_URL,
    timeout=30
)
trip_updates_response.raise_for_status()

trip_updates_feed = gtfs_realtime_pb2.FeedMessage()
trip_updates_feed.ParseFromString(trip_updates_response.content)

alerts_feed = gtfs_realtime_pb2.FeedMessage()
try:
    alerts_response = requests.get(ALERTS_URL, timeout=30)
    alerts_response.raise_for_status()
    alerts_feed.ParseFromString(alerts_response.content)
except (requests.RequestException, DecodeError) as error:
    print(f"[FGC] No s'han pogut carregar les alertes: {error}", flush=True)

TRIP_UPDATES = {
    entity.trip_update.trip.trip_id: entity.trip_update
    for entity in trip_updates_feed.entity
    if entity.HasField("trip_update")
    and entity.trip_update.HasField("trip")
    and entity.trip_update.trip.trip_id
}

trip_ids = list(dict.fromkeys(
    vehicle_position.trip.trip_id
    for vehicle_position in vehicle_positions
    if vehicle_position.HasField("trip")
    and vehicle_position.trip.trip_id
))

TRIPS = {
    str(trip.get("trip_id")): trip
    for trip in carregar_trips_gtfs(trip_ids)
    if trip.get("trip_id") is not None
}

LOCAL_TRIPS = {}
with (GTFS_DIR / "trips.txt").open(encoding="utf-8-sig", newline="") as f:
    for row in csv.DictReader(f):
        if row.get("route_id", "").startswith("FGC_"):
            tid = row["trip_id"]
            LOCAL_TRIPS[tid] = row
            LOCAL_TRIPS[tid.removeprefix("FGC_")] = row

print(
    f"Entitats rebudes: "
    f"{len(feed.entity)}"
)
print(f"Vehicle positions FGC: {len(vehicle_positions)}")
print(f"TripUpdates FGC: {len(TRIP_UPDATES)}")


# ============================================================
# 9. NORMALITZAR
# ============================================================

def localized_text(translated_text):
    for language in ("ca", "es", "en"):
        for translation in translated_text.translation:
            if translation.language == language and translation.text:
                return translation.text.strip()
    for translation in translated_text.translation:
        if translation.text:
            return translation.text.strip()
    return None


def index_alerts(feed):
    per_trip = {}
    per_route = {}
    per_stop = {}
    for entity in feed.entity:
        if not entity.HasField("alert"):
            continue
        alert = entity.alert
        title = localized_text(alert.header_text)
        description = localized_text(alert.description_text)
        if not title and not description:
            continue
        title_i18n = {
            translation.language: translation.text.strip()
            for translation in alert.header_text.translation
            if translation.language in ("ca", "es", "en") and translation.text
        }
        description_i18n = {
            translation.language: translation.text.strip()
            for translation in alert.description_text.translation
            if translation.language in ("ca", "es", "en") and translation.text
        }
        item = {
            "title": title,
            "description": description,
            "title_i18n": title_i18n,
            "description_i18n": description_i18n,
        }
        for informed in alert.informed_entity:
            trip_id = (
                informed.trip.trip_id
                if informed.HasField("trip") and informed.trip.trip_id
                else None
            )
            if trip_id:
                per_trip.setdefault(str(trip_id), []).append(item)
            if informed.route_id:
                per_route.setdefault(str(informed.route_id).upper(), []).append(item)
            if informed.stop_id:
                per_stop.setdefault(str(informed.stop_id), []).append(item)
    return per_trip, per_route, per_stop


def add_alert_data(vehicle, trip_id, route_short_name, next_stop_id,
                   per_trip, per_route, per_stop):
    candidates = []
    candidates.extend(per_trip.get(str(trip_id), []))
    route_key = str(route_short_name or "").upper()
    candidates.extend(per_route.get(route_key, []))
    if next_stop_id:
        candidates.extend(per_stop.get(str(next_stop_id), []))

    unique = []
    seen = set()
    for alert in candidates:
        key = (alert.get("title"), alert.get("description"))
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
    combined_i18n = {k: v for k, v in combined_i18n.items() if v}
    if combined_i18n:
        vehicle["descripcio_i18n"] = combined_i18n
        vehicle["descripcio"] = (
            combined_i18n.get("ca")
            or combined_i18n.get("es")
            or combined_i18n.get("en")
        )


ALERTS_PER_TRIP, ALERTS_PER_ROUTE, ALERTS_PER_STOP = index_alerts(alerts_feed)


def eliminar_nulls(valor):
    if isinstance(valor, dict):
        return {
            clau: eliminar_nulls(contingut)
            for clau, contingut in valor.items()
            if contingut is not None and contingut != ""
        }

    if isinstance(valor, list):
        return [
            eliminar_nulls(element)
            for element in valor
            if element is not None and element != ""
        ]

    return valor


vehicles = []


for entity in feed.entity:

    if not entity.HasField("vehicle"):
        continue

    vehicle_position = entity.vehicle
    if not vehicle_position.HasField("trip"):
        continue

    # --------------------------------------------------------
    # TRIP
    # --------------------------------------------------------

    trip = vehicle_position.trip

    trip_id = trip.trip_id

    if not trip_id:
        continue


    route_id = trip.route_id or None


    # --------------------------------------------------------
    # VEHICLE
    # --------------------------------------------------------

    vehicle = (
        vehicle_position.vehicle
        if vehicle_position.HasField("vehicle")
        else None
    )
    vehicle_id = vehicle.id if vehicle and vehicle.id else entity.id


    # --------------------------------------------------------
    # INFORMACIÓ DEL TRIP
    # --------------------------------------------------------

    trip_info = (
        TRIPS.get(str(trip_id))
        or LOCAL_TRIPS.get(str(trip_id))
        or LOCAL_TRIPS.get(str(trip_id).removeprefix("FGC_"))
        or {}
    )

    if not route_id:

        route_id = trip_info.get(
            "route_id"
        )


    destinacio = trip_info.get(
        "trip_headsign"
    )


    # --------------------------------------------------------
    # INFORMACIÓ DE LA RUTA
    # --------------------------------------------------------
    
    route_info = ROUTES.get(str(route_id)) or {}
    route_code = str(
        route_info.get("route_short_name")
        or str(route_id or "").removeprefix("FGC_")
    ).upper()
    route_short_name = route_info.get("route_short_name") or (
        route_code if route_code in FGC_COLORS else None
    )
    route_long_name = route_info.get("route_long_name")
    route_color = FGC_COLORS.get(route_code) or route_info.get("route_color")

    # --------------------------------------------------------
    # NEXT STOP FROM TRIP UPDATES
    # --------------------------------------------------------

    trip_update = TRIP_UPDATES.get(str(trip_id))
    next_stop_id = None
    next_stop_name = None
    arrival_time = None
    arrival_timestamp = None
    next_stop_info = {}

    if trip_update:
        now_timestamp = int(pd.Timestamp.now(tz="UTC").timestamp())
        future_stops = []

        for stop in trip_update.stop_time_update:
            arrival_timestamp = None
            if stop.HasField("arrival") and stop.arrival.time:
                arrival_timestamp = stop.arrival.time
            elif stop.HasField("departure") and stop.departure.time:
                arrival_timestamp = stop.departure.time

            if arrival_timestamp is None or arrival_timestamp < now_timestamp:
                continue

            future_stops.append({
                "stop_id": stop.stop_id,
                "arrival_timestamp": arrival_timestamp
            })

        future_stops.sort(key=lambda stop: stop["arrival_timestamp"])
        if future_stops:
            next_stop = future_stops[0]
            next_stop_id = next_stop["stop_id"]
            arrival_timestamp = next_stop["arrival_timestamp"]
            arrival_time = max(
                0,
                round((arrival_timestamp - now_timestamp) / 60)
            )

            prefix, clean_stop_id = separar_prefix(next_stop_id)
            next_stop_info = STOPS.get((prefix, clean_stop_id), {})
            if not next_stop_info:
                next_stop_info = next(
                    (
                        info for info in STOPS.values()
                        if info.get("stop_id") == next_stop_id
                    ),
                    {}
                )
            next_stop_name = next_stop_info.get("stop_name")

    delay_minutes = estimate_gtfs_delay_minutes(
        schedules,
        route_short_name,
        destinacio,
        next_stop_id,
        arrival_timestamp,
    )

    # --------------------------------------------------------
    # POSICIÓ DEL VEHICLE
    # --------------------------------------------------------

    position = (
        vehicle_position.position
        if vehicle_position.HasField("position")
        else None
    )
    if (
        position
        and position.HasField("latitude")
        and position.HasField("longitude")
    ):
        posicio = {"lat": position.latitude, "lon": position.longitude}
    else:
        posicio = None
    source = "vehicle position" if posicio else None

    if vehicle_position.HasField("timestamp"):
        timestamp = vehicle_position.timestamp
    elif feed.header.HasField("timestamp"):
        timestamp = feed.header.timestamp
    else:
        timestamp = int(pd.Timestamp.now(tz="UTC").timestamp())

    last_update = pd.Timestamp(
        timestamp,
        unit="s",
        tz="UTC"
    ).isoformat()

    # --------------------------------------------------------
    # RESULTAT
    # --------------------------------------------------------

    vehicle = eliminar_nulls({

        "vehicle_id": vehicle_id,

        "operador": "FGC",

        "route_id": route_id,

        "route_short_name": route_short_name,

        "route_long_name": route_long_name,

        "route_color": route_color,

        "trip_id": trip_id,

        "destinacio": destinacio,

        "posicio": posicio,

        "source": source,

        "next_stop_id": (
            next_stop_info.get(
                "stop_id"
            )
            if next_stop_info
            else next_stop_id
        ),

        "next_stop_name": (
            next_stop_info.get(
                "stop_name"
            )
            if next_stop_info
            else next_stop_name
        ),

        # MINUTES FINS A LA PROPERA PARADA
        "arrival_time": arrival_time,

        "delay_minutes": delay_minutes,

        "service_status": service_status_for_delay(delay_minutes),

        "last_update": last_update

    })
    add_alert_data(
        vehicle,
        trip_id,
        route_short_name,
        next_stop_id,
        ALERTS_PER_TRIP,
        ALERTS_PER_ROUTE,
        ALERTS_PER_STOP,
    )
    vehicles.append(vehicle)


# ============================================================
# 10. RESULTAT
# ============================================================

print(
    "\n========== RESULTAT FGC =========="
)

print(
    f"Vehicles processats: "
    f"{len(vehicles)}"
)

print(
    "Vehicle ID:",
    sum(
        v.get("vehicle_id") is not None
        for v in vehicles
    )
)

print(
    "Route ID:",
    sum(
        v.get("route_id") is not None
        for v in vehicles
    )
)

print(
    "Route short name:",
    sum(
        v.get("route_short_name") is not None
        for v in vehicles
    )
)

print(
    "Route long name:",
    sum(
        v.get("route_long_name") is not None
        for v in vehicles
    )
)

print(
    "Route color:",
    sum(
        v.get("route_color") is not None
        for v in vehicles
    )
)

print(
    "Destinació:",
    sum(
        v.get("destinacio") is not None
        for v in vehicles
    )
)

print(
    "Next stop:",
    sum(
        v.get("next_stop_id") is not None
        for v in vehicles
    )
)

print(
    "Next stop name:",
    sum(
        v.get("next_stop_name") is not None
        for v in vehicles
    )
)

print(
    "ETA:",
    sum(
        v.get("arrival_time") is not None
        for v in vehicles
    )
)

print(
    "Posició estimada:",
    sum(
        v.get("posicio") is not None
        for v in vehicles
    )
)


# ============================================================
# 11. GUARDAR
# ============================================================

OUTPUT_FILE = Path(__file__).resolve().parents[1] / "fgc_vehicles_normalized.json"

with open(
    OUTPUT_FILE,
    "w",
    encoding="utf-8"
) as f:
    json.dump(vehicles, f, ensure_ascii=False, indent=2)

print(f"JSON actualitzat a: {OUTPUT_FILE}")


# ============================================================
# 12. MOSTRAR PRIMER VEHICLE
# ============================================================

if vehicles:

    print(
        "\n========== PRIMER VEHICLE =========="
    )

    print(
        json.dumps(
            vehicles[0],
            indent=2,
            ensure_ascii=False
        )
    )

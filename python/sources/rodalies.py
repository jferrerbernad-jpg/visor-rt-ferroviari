from collections import defaultdict
import json
import re
import os
import pickle
import sys
from pathlib import Path

import pandas as pd
import requests

if __package__:
    from .gtfs_delay import (
        delay_minutes_from_seconds,
        service_status_for_delay,
    )
else:
    from gtfs_delay import (
        delay_minutes_from_seconds,
        service_status_for_delay,
    )

# ============================================================
# CONFIGURACIÓ
# ============================================================

VEHICLE_POSITIONS_URL = "https://gtfsrt.renfe.com/vehicle_positions.json"
TRIP_UPDATES_URL      = "https://gtfsrt.renfe.com/trip_updates.json"
ALERTS_URL            = "https://gtfsrt.renfe.com/alerts.json"

# GTFS estàtic de Rodalies (stops, routes, trips, stop_times)
PROJECT_DIR = Path(__file__).resolve().parents[2]
GTFS_DIR = PROJECT_DIR / "gtfs_tmob"
print(f"[Rodalies] GTFS_DIR: {GTFS_DIR}")
print(f"[Rodalies] Carpeta existe: {GTFS_DIR.exists()}")
print(f"[Rodalies] stops.txt existe: {(GTFS_DIR / 'stops.txt').is_file()}")

OUTPUT_FILE = Path(__file__).resolve().parents[1] / "rodalies_vehicles_normalized.json"
TZ = "Europe/Madrid"
RODALIES_AGENCY_IDS = {"ROD_1071"}


# ============================================================
# UTILITATS
# ============================================================

def g(d, *keys):
    """Primer camp present (tolera camelCase / snake_case)."""
    for k in keys:
        if isinstance(d, dict) and d.get(k) is not None:
            return d[k]
    return None


def eliminar_nulls(valor):
    if isinstance(valor, dict):
        return {k: eliminar_nulls(v) for k, v in valor.items()
                if v is not None and v != ""}
    if isinstance(valor, list):
        return [eliminar_nulls(e) for e in valor if e is not None and e != ""]
    return valor


def descarregar_json(url):
    r = requests.get(url, timeout=30)
    r.raise_for_status()
    return r.json()


def text_rodalies(translated_text):
    if not isinstance(translated_text, dict):
        return None
    translations = translated_text.get("translation") or []
    for language in ("ca", "es", "en"):
        for translation in translations:
            if (
                isinstance(translation, dict)
                and translation.get("language") == language
                and translation.get("text")
            ):
                return str(translation["text"]).strip()
    for translation in translations:
        if isinstance(translation, dict) and translation.get("text"):
            return str(translation["text"]).strip()
    return None


ROUTE_CODE_RE = re.compile(
    r"(?<![A-Z])(R(?:G|L|T)?\d+[A-Z]?)(?![A-Z])",
    re.IGNORECASE,
)


def re_route_code(route_id):
    value = str(route_id or "").upper()
    matches = re.findall(
        r"(?:RG|RL|RT)\d+|R\d+[NS]?",
        value,
    )
    if not matches:
        return None
    code = matches[-1]
    if code.startswith("R2"):
        return "R2"
    return code


def re_mentioned_route_codes(alert):
    text = "\n".join(
        str(alert.get(field) or "")
        for field in ("title", "description")
    )
    text += "\n" + "\n".join(
        str(text_value or "")
        for translations in (
            alert.get("title_i18n", {}),
            alert.get("description_i18n", {}),
        )
        for text_value in translations.values()
    )
    codes = set()
    for match in ROUTE_CODE_RE.findall(text.upper()):
        code = str(match).upper()
        if code.startswith("R2"):
            code = "R2"
        codes.add(code)
    return codes


def indexar_alertes_rodalies(feed):
    per_route = defaultdict(list)
    per_stop = defaultdict(list)
    for entity in feed.get("entity", []):
        alert = entity.get("alert")
        if not isinstance(alert, dict):
            continue
        title = text_rodalies(alert.get("headerText"))
        description = text_rodalies(alert.get("descriptionText"))
        text = title or description
        if not text:
            continue
        title_i18n = {}
        if isinstance(alert.get("headerText"), dict):
            for translation in alert["headerText"].get("translation") or []:
                language = translation.get("language")
                text = str(translation.get("text") or "").strip()
                if language in ("ca", "es", "en") and text:
                    title_i18n[language] = text
        if not title_i18n and title:
            title_i18n["es"] = title
            title_i18n["ca"] = title
            title_i18n["en"] = title
        description_i18n = {}
        if isinstance(alert.get("descriptionText"), dict):
            for translation in alert["descriptionText"].get("translation") or []:
                language = translation.get("language")
                text = str(translation.get("text") or "").strip()
                if language in ("ca", "es", "en") and text:
                    description_i18n[language] = text
        if not description_i18n and description:
            description_i18n["es"] = description
            description_i18n["ca"] = description
            description_i18n["en"] = description
        item = {
            "title": title,
            "description": description,
            "title_i18n": title_i18n,
            "description_i18n": description_i18n,
        }
        for informed in alert.get("informedEntity") or []:
            route_id = informed.get("routeId")
            stop_id = informed.get("stopId")
            if route_id:
                per_route[str(route_id).strip().upper()].append(item)
            if stop_id:
                per_stop[str(stop_id).strip()].append(item)
    return per_route, per_stop


def afegir_alertes_rodalies(vehicle, route_id, stop_id, per_route, per_stop):
    candidates = []
    route_short_name = str(vehicle.get("route_short_name") or "").strip().upper()
    route_code = route_short_name
    if route_code.endswith("N") or route_code.endswith("S"):
        if route_code.startswith("R2"):
            route_code = "R2"

    for alert_route_id, alerts in per_route.items():
        alert_route_code = re_route_code(alert_route_id)
        if alert_route_code == route_code:
            for alert in alerts:
                mentioned_lines = re_mentioned_route_codes(alert)
                if not mentioned_lines or route_code in mentioned_lines:
                    candidates.append(alert)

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


# ============================================================
# 1. GTFS ESTÀTIC
# ============================================================

def llegir(nom, **kw):
    return pd.read_csv(GTFS_DIR / nom, dtype=str, keep_default_na=False, **kw)

CACHE_FILE = Path(__file__).resolve().parents[1] / "cache" / "rodalies_stop_times.pkl"
CACHE_NAMES = (
    "SCHEDULED", "ROUTE_STOP_SCHEDULES", "TRIP_LAST_STOPS", "TRIP_LAST_SEQUENCES",
)


def cache_signature():
    return [
        (n, (GTFS_DIR / n).stat().st_size)
        for n in ("routes.txt", "trips.txt", "stop_times.txt")
    ]


def carregar_cache():
    try:
        with CACHE_FILE.open("rb") as f:
            data = pickle.load(f)
        if data.get("signature") == cache_signature():
            return data["values"]
    except Exception:
        pass
    return None


def desar_cache(values):
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CACHE_FILE.with_suffix(".tmp")
        with tmp.open("wb") as f:
            pickle.dump(
                {"signature": cache_signature(), "values": values},
                f, protocol=pickle.HIGHEST_PROTOCOL,
            )
        os.replace(tmp, CACHE_FILE)
    except OSError as error:
        print(f"[Rodalies] No s'ha pogut desar la cache: {error}", flush=True)


def llegir_stop_times(trips):
    """Llegeix stop_times.txt per blocs i només retorna les files dels trips de Rodalies."""
    keys = set(trips)
    cols = ["trip_id", "stop_id", "arrival_time", "departure_time", "stop_sequence"]
    for chunk in pd.read_csv(
        GTFS_DIR / "stop_times.txt", dtype=str, keep_default_na=False,
        usecols=cols, chunksize=200_000,
    ):
        yield from chunk[chunk["trip_id"].isin(keys)].itertuples()


def segons_gtfs(value):
    if not value:
        return None
    hours, minutes, seconds = map(int, value.split(":"))
    return hours * 3600 + minutes * 60 + seconds


STOPS = defaultdict(list)
for r in llegir("stops.txt").itertuples():
    agency_prefix, _, stop_code = r.stop_id.partition("_")
    if agency_prefix != "ROD":
        continue
    STOPS[stop_code].append({
        "stop_id": r.stop_id,
        "stop_name": r.stop_name,
        "lat": float(r.stop_lat) if r.stop_lat else None,
        "lon": float(r.stop_lon) if r.stop_lon else None,
    })

ROUTES = {
    r["route_id"]: r
    for r in llegir("routes.txt").to_dict("records")
    if r.get("agency_id") in RODALIES_AGENCY_IDS
}
ROUTES_BY_SHORT_NAME = sorted(
    (route for route in ROUTES.values() if route.get("route_short_name")),
    key=lambda route: len(route["route_short_name"]),
    reverse=True,
)
TRIPS = {
    r["trip_id"]: r
    for r in llegir("trips.txt").to_dict("records")
    if r.get("route_id") in ROUTES
}

# Horari programat per (trip_id, stop_id), per al fallback amb delay
_cache = carregar_cache()
if _cache:
    SCHEDULED = _cache["SCHEDULED"]
    ROUTE_STOP_SCHEDULES = _cache["ROUTE_STOP_SCHEDULES"]
    TRIP_LAST_STOPS = _cache["TRIP_LAST_STOPS"]
    TRIP_LAST_SEQUENCES = _cache["TRIP_LAST_SEQUENCES"]
    print("[Rodalies] stop_times carregat des de la cache", flush=True)
else:
    SCHEDULED = {}
    ROUTE_STOP_SCHEDULES = defaultdict(list)
    TRIP_LAST_STOPS = {}
    TRIP_LAST_SEQUENCES = {}
    for r in llegir_stop_times(TRIPS):
        scheduled_time = r.arrival_time or r.departure_time
        SCHEDULED[(r.trip_id, r.stop_id)] = scheduled_time
        scheduled_seconds = segons_gtfs(scheduled_time)
        if scheduled_seconds is not None:
            route_id = TRIPS[r.trip_id]["route_id"]
            stop_code = r.stop_id.partition("_")[2]
            ROUTE_STOP_SCHEDULES[(route_id, stop_code)].append(
                (scheduled_seconds, r.trip_id)
            )
        sequence = int(r.stop_sequence or 0)
        if sequence > TRIP_LAST_SEQUENCES.get(r.trip_id, -1):
            TRIP_LAST_SEQUENCES[r.trip_id] = sequence
            TRIP_LAST_STOPS[r.trip_id] = r.stop_id
    desar_cache({name: globals()[name] for name in CACHE_NAMES})

if os.environ.get("BUILD_CACHE_ONLY"):
    sys.exit(0)

TRIP_DESTINATIONS = {}
STATIC_DESTINATIONS_BY_FEED_ID = defaultdict(set)
STATIC_TRIPS_BY_FEED_ID = defaultdict(set)
for trip_id, trip in TRIPS.items():
    static_trip_code = trip_id.partition("_")[2]
    feed_trip_suffix = static_trip_code[4:]
    STATIC_TRIPS_BY_FEED_ID[(trip["route_id"], feed_trip_suffix)].add(trip_id)

    destination = trip.get("trip_headsign")
    if not destination:
        terminal_stop_code = TRIP_LAST_STOPS.get(trip_id, "").partition("_")[2]
        terminal_stops = STOPS.get(terminal_stop_code, [])
        if terminal_stops:
            destination = terminal_stops[0]["stop_name"]
    if not destination:
        continue

    TRIP_DESTINATIONS[trip_id] = destination
    STATIC_DESTINATIONS_BY_FEED_ID[
        (trip["route_id"], feed_trip_suffix)
    ].add(destination)


def destination_for_vehicle(route_id, trip_id, stop_id, arrival_timestamp):
    feed_trip_suffix = trip_id[4:]
    exact_destinations = STATIC_DESTINATIONS_BY_FEED_ID.get(
        (route_id, feed_trip_suffix), set()
    )
    if len(exact_destinations) == 1:
        return next(iter(exact_destinations))

    if stop_id is None:
        return None

    target_timestamp = arrival_timestamp if arrival_timestamp is not None else now_ts
    target = pd.Timestamp(target_timestamp, unit="s", tz="UTC").tz_convert(TZ)
    target_seconds = target.hour * 3600 + target.minute * 60 + target.second
    closest_by_destination = {}
    for scheduled_seconds, static_trip_id in ROUTE_STOP_SCHEDULES.get(
        (route_id, str(stop_id)), ()
    ):
        destination = TRIP_DESTINATIONS.get(static_trip_id)
        if not destination:
            continue
        difference = abs(scheduled_seconds % 86400 - target_seconds)
        difference = min(difference, 86400 - difference)
        closest_by_destination[destination] = min(
            difference,
            closest_by_destination.get(destination, float("inf")),
        )

    closest = sorted(
        (difference, destination)
        for destination, difference in closest_by_destination.items()
    )
    if not closest or closest[0][0] > 30 * 60:
        return None
    if len(closest) > 1 and closest[1][0] - closest[0][0] < 60:
        return None
    return closest[0][1]


def hora_programada(route_id, trip_id, stop_id, start_date):
    """Timestamp UTC (s) de l'horari programat, o None."""
    if not start_date:
        return None

    static_trip_ids = STATIC_TRIPS_BY_FEED_ID.get((route_id, trip_id[4:]), ())
    stop_ids = [str(stop_id)]
    if not str(stop_id).startswith("ROD_"):
        stop_ids.append(f"ROD_{stop_id}")
    scheduled_times = {
        SCHEDULED[(static_trip_id, static_stop_id)]
        for static_trip_id in static_trip_ids
        for static_stop_id in stop_ids
        if (static_trip_id, static_stop_id) in SCHEDULED
    }
    if len(scheduled_times) != 1:
        return None

    hhmmss = next(iter(scheduled_times))
    h, m, s = map(int, hhmmss.split(":"))   # pot ser >= 24h
    base = pd.Timestamp(start_date, tz=TZ)
    return int((base + pd.Timedelta(hours=h, minutes=m, seconds=s)).timestamp())


# ============================================================
# 2. TEMPS REAL
# ============================================================

vp_feed = descarregar_json(VEHICLE_POSITIONS_URL)
tu_feed = descarregar_json(TRIP_UPDATES_URL)
try:
    alerts_feed = descarregar_json(ALERTS_URL)
except requests.RequestException as error:
    print(f"[RODALIES] No s'han pogut carregar les alertes: {error}", flush=True)
    alerts_feed = {"entity": []}
ALERTES_PER_ROUTE, ALERTES_PER_STOP = indexar_alertes_rodalies(alerts_feed)

print("Entitats vehicle positions:", len(vp_feed.get("entity", [])))
print("Entitats trip updates:     ", len(tu_feed.get("entity", [])))

now_ts = int(pd.Timestamp.now(tz="UTC").timestamp())

# --- posicions reals, indexades per trip_id (només trips de Rodalies)
POSICIONS = {}
for e in vp_feed.get("entity", []):
    v = e.get("vehicle")
    if not v:
        continue
    trip_id = g(g(v, "trip"), "tripId", "trip_id")
    pos = g(v, "position")
    if not trip_id or not pos:
        continue
    POSICIONS[trip_id] = {
        "vehicle_id": g(g(v, "vehicle"), "id") or g(g(v, "vehicle"), "label") or e.get("id"),
        "lat": g(pos, "latitude"),
        "lon": g(pos, "longitude"),
        "stop_id": g(v, "stopId", "stop_id"),
    }

# --- propera parada, des dels trip updates
def timestamp_estimat(route_id, trip_id, stop_id, start_date, event):
    delay = g(event, "delay")
    scheduled = hora_programada(route_id, trip_id, stop_id, start_date)
    if delay is not None:
        if scheduled is not None:
            return scheduled + int(delay), int(delay)

    timestamp = g(event, "time")
    if timestamp is None:
        return None, int(delay) if delay is not None else None
    timestamp = int(timestamp)
    if delay is not None:
        return timestamp, int(delay)
    if scheduled is not None:
        return timestamp, timestamp - scheduled
    return timestamp, None


def propera_parada(trip_update, route_id):
    trip = g(trip_update, "trip") or {}
    trip_id = g(trip, "tripId", "trip_id")
    start_date = g(trip, "startDate", "start_date")
    futures = []
    for s in g(trip_update, "stopTimeUpdate", "stop_time_update") or []:
        stop_id = g(s, "stopId", "stop_id")
        if stop_id is None:
            continue

        for event in (g(s, "arrival"), g(s, "departure")):
            if not event:
                continue
            timestamp, delay_seconds = timestamp_estimat(
                route_id, trip_id, stop_id, start_date, event
            )
            if timestamp is None or timestamp < now_ts:
                continue
            futures.append((timestamp, stop_id, delay_seconds))
            break
    return min(futures, key=lambda future: future[0]) if futures else (
        None,
        None,
        None,
    )


PROPERES = {}
ENTITY_ID = {}
for e in tu_feed.get("entity", []):
    tu = g(e, "tripUpdate", "trip_update")
    if not tu:
        continue
    trip_id = g(g(tu, "trip"), "tripId", "trip_id")
    if not trip_id:
        continue
    route_info = next(
        (route for route in ROUTES_BY_SHORT_NAME
         if trip_id.endswith(route["route_short_name"])),
        None,
    )
    if not route_info:
        continue
    PROPERES[trip_id] = propera_parada(tu, route_info["route_id"])
    ENTITY_ID[trip_id] = e.get("id")


# ============================================================
# 3. NORMALITZAR 
# ============================================================

ara_iso = pd.Timestamp.now(tz="UTC").isoformat()
vehicles = []

for trip_id in dict.fromkeys([*POSICIONS, *PROPERES]):
    route_info = next(
        (route for route in ROUTES_BY_SHORT_NAME
         if trip_id.endswith(route["route_short_name"])),
        {},
    )
    if not route_info:
        continue
    route_id = route_info["route_id"].removeprefix("ROD_")

    pos_real = POSICIONS.get(trip_id)
    arr_ts, next_stop_id, delay_seconds = PROPERES.get(
        trip_id,
        (None, None, None),
    )
    delay_minutes = delay_minutes_from_seconds(delay_seconds)

    stop_info = STOPS.get(str(next_stop_id), []) if next_stop_id is not None else []
    if not stop_info:
        next_stop_id = (pos_real or {}).get("stop_id")
        stop_info = STOPS.get(str(next_stop_id), []) if next_stop_id is not None else []
    if not stop_info:
        continue

    position = (pos_real or {}).get("lat"), (pos_real or {}).get("lon")
    if all(value is not None for value in position):
        latitude, longitude = map(float, position)
        stop_info = min(
            stop_info,
            key=lambda stop: float("inf")
            if stop["lat"] is None or stop["lon"] is None
            else (stop["lat"] - latitude) ** 2 + (stop["lon"] - longitude) ** 2,
        )
    else:
        stop_info = stop_info[0]

    if pos_real and pos_real["lat"] is not None:
        posicio, source = {"lat": pos_real["lat"], "lon": pos_real["lon"]}, "vehicle position"
    elif stop_info.get("lat") is not None:
        posicio, source = {"lat": stop_info["lat"], "lon": stop_info["lon"]}, "trip update"
    else:
        posicio, source = None, None

    vehicle = eliminar_nulls({
        "vehicle_id":       (pos_real or {}).get("vehicle_id") or ENTITY_ID.get(trip_id),
        "operador":         "Rodalies",
        "route_id":         route_id,
        "route_short_name": route_info.get("route_short_name"),
        "route_long_name":  route_info.get("route_long_name"),
        "route_color":      route_info.get("route_color"),
        "trip_id":          trip_id,
        "destinacio":       destination_for_vehicle(
            route_info["route_id"],
            trip_id,
            next_stop_id,
            arr_ts,
        ),
        "posicio":          posicio,
        "source":           source,
        "next_stop_id":     next_stop_id,
        "next_stop_name":   stop_info.get("stop_name"),
        "arrival_time":     max(0, round((arr_ts - now_ts) / 60)) if arr_ts else None,
        "delay_minutes":    delay_minutes,
        "service_status":   service_status_for_delay(delay_minutes),
        "last_update":      ara_iso,
    })
    afegir_alertes_rodalies(
        vehicle,
        route_info["route_id"],
        next_stop_id,
        ALERTES_PER_ROUTE,
        ALERTES_PER_STOP,
    )
    vehicles.append(vehicle)


# ============================================================
# 4. RESULTAT
# ============================================================

print(f"\nVehicles processats: {len(vehicles)}")
for camp in ("vehicle_id", "route_short_name", "destinacio",
             "posicio", "next_stop_name", "arrival_time"):
    print(f"{camp}: {sum(v.get(camp) is not None for v in vehicles)}")

with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
    json.dump(vehicles, f, ensure_ascii=False, indent=2)
print("JSON actualitzat a:", OUTPUT_FILE)

if vehicles:
    print(json.dumps(vehicles[0], indent=2, ensure_ascii=True))

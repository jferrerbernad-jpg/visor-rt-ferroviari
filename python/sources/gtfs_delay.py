import csv
import math
import unicodedata
import os
import pickle
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo


SERVICE_TIMEZONE = ZoneInfo("Europe/Madrid")


def normalize_label(value):
    normalized = unicodedata.normalize("NFKD", str(value or ""))
    return " ".join(
        normalized.encode("ascii", "ignore").decode("ascii").casefold().split()
    )


def normalize_stop_id(value):
    value = str(value or "")
    return value.split("_", 1)[1] if "_" in value else value


def delay_minutes_from_seconds(value):
    if isinstance(value, bool):
        return None
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(seconds):
        return None
    return math.ceil(seconds / 60) if seconds > 0 else 0


def service_status_for_delay(delay_minutes):
    if delay_minutes is not None and delay_minutes > 0:
        return "Retards en el servei"
    return "Sense incidències"


CACHE_DIR = Path(__file__).resolve().parents[1] / "cache"


def _iter_stop_times(path, trips):
    """Genera (trip_id, hora, stop_id) només dels trips demanats."""
    prefixes = tuple({t.partition("_")[0] + "_" for t in trips})
    with path.open(encoding="utf-8-sig", newline="") as file:
        header_line = file.readline()
        header = next(csv.reader([header_line]))
        col = {name.strip(): i for i, name in enumerate(header)}
        i_trip, i_stop = col["trip_id"], col["stop_id"]
        i_arr, i_dep = col["arrival_time"], col["departure_time"]
        last = max(i_trip, i_stop, i_arr, i_dep)
        # Filtre ràpid sobre el text cru (sense parsejar CSV) si trip_id és la 1a columna
        fast = (
            i_trip == 0
            and not header_line.startswith('"')
            and all("_" in t for t in trips)
        )
        for line in file:
            if fast and not line.startswith(prefixes):
                continue
            row = next(csv.reader([line]))
            if len(row) <= last or row[i_trip] not in trips:
                continue
            yield row[i_trip], row[i_arr] or row[i_dep], row[i_stop]


def _build_operator_schedules(gtfs_dir, prefixes):
    routes = {}
    with (gtfs_dir / "routes.txt").open(encoding="utf-8-sig", newline="") as file:
        for row in csv.DictReader(file):
            route_id = row.get("route_id", "")
            if route_id.startswith(prefixes):
                routes[route_id] = normalize_label(row.get("route_short_name"))

    trips = {}
    with (gtfs_dir / "trips.txt").open(encoding="utf-8-sig", newline="") as file:
        for row in csv.DictReader(file):
            route_name = routes.get(row.get("route_id", ""))
            if route_name:
                trips[row["trip_id"]] = (
                    route_name,
                    normalize_label(row.get("trip_headsign")),
                    row.get("service_id", ""),
                )

    arrivals = defaultdict(list)
    for trip_id, scheduled_time, stop_id in _iter_stop_times(
        gtfs_dir / "stop_times.txt", trips
    ):
        if not scheduled_time:
            continue
        hours, minutes, seconds = (int(p) for p in scheduled_time.split(":"))
        trip = trips[trip_id]
        arrivals[(trip[0], trip[1], normalize_stop_id(stop_id))].append(
            (trip[2], hours * 3600 + minutes * 60 + seconds)
        )

    calendars = {}
    with (gtfs_dir / "calendar.txt").open(encoding="utf-8-sig", newline="") as file:
        for row in csv.DictReader(file):
            calendars[row["service_id"]] = row

    service_ids = {sid for lst in arrivals.values() for sid, _ in lst}
    exceptions = {}  # sense filtre de dates: així la cache val per a qualsevol dia
    with (gtfs_dir / "calendar_dates.txt").open(
        encoding="utf-8-sig", newline=""
    ) as file:
        for row in csv.DictReader(file):
            service_id = row.get("service_id", "")
            if service_id in service_ids:
                exceptions[(service_id, row.get("date", ""))] = row["exception_type"]

    return {"arrivals": dict(arrivals), "calendars": calendars, "exceptions": exceptions}


def _signature(gtfs_dir, prefixes):
    names = ("routes.txt", "trips.txt", "stop_times.txt", "calendar.txt", "calendar_dates.txt")
    return (prefixes, tuple((n, (gtfs_dir / n).stat().st_size) for n in names))


def load_operator_schedules(
    gtfs_dir,
    reference_date=None,          # es manté per compatibilitat; ja no cal
    prefixes=("TMB_", "FGC_"),
    use_cache=False,
):
    gtfs_dir = Path(gtfs_dir)
    prefixes = tuple(prefixes)
    if not use_cache:
        return _build_operator_schedules(gtfs_dir, prefixes)

    name = "_".join(p.strip("_").lower() for p in prefixes)
    cache_file = CACHE_DIR / f"schedules_{name}.pkl"
    signature = _signature(gtfs_dir, prefixes)
    try:
        with cache_file.open("rb") as f:
            cached = pickle.load(f)
        if cached.get("signature") == signature:
            return cached["schedules"]
    except Exception:
        pass

    schedules = _build_operator_schedules(gtfs_dir, prefixes)
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = cache_file.with_suffix(".tmp")
        with tmp.open("wb") as f:
            pickle.dump({"signature": signature, "schedules": schedules}, f,
                        protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(tmp, cache_file)
    except OSError as error:
        print(f"[gtfs_delay] No s'ha pogut desar la cache: {error}", flush=True)
    return schedules

def _service_runs_on(calendar, exception, service_date):
    date_text = service_date.strftime("%Y%m%d")
    if exception is not None:
        return exception == "1"
    if (
        not calendar
        or not calendar["start_date"] <= date_text <= calendar["end_date"]
    ):
        return False
    weekday = service_date.strftime("%A").lower()
    return calendar.get(weekday) == "1"


def estimate_gtfs_delay_minutes(
    schedules,
    route_short_name,
    destination,
    stop_id,
    estimated_arrival_timestamp,
):
    if estimated_arrival_timestamp is None:
        return None

    key = (
        normalize_label(route_short_name),
        normalize_label(destination),
        normalize_stop_id(stop_id),
    )
    scheduled_arrivals = schedules["arrivals"].get(key, ())
    if not scheduled_arrivals:
        return None

    estimated_arrival = datetime.fromtimestamp(
        float(estimated_arrival_timestamp),
        timezone.utc,
    ).astimezone(SERVICE_TIMEZONE)
    service_dates = (
        estimated_arrival.date(),
        estimated_arrival.date() - timedelta(days=1),
    )
    candidates = []

    for service_date in service_dates:
        midnight = datetime.combine(service_date, time.min, tzinfo=SERVICE_TIMEZONE)
        for service_id, seconds_after_midnight in scheduled_arrivals:
            if not _service_runs_on(
                schedules["calendars"].get(service_id),
                schedules["exceptions"].get(
                    (service_id, service_date.strftime("%Y%m%d"))
                ),
                service_date,
            ):
                continue
            scheduled_arrival = midnight + timedelta(seconds=seconds_after_midnight)
            difference = (estimated_arrival - scheduled_arrival).total_seconds()
            candidates.append((abs(difference), difference))

    if not candidates:
        return None

    closest_difference = min(candidates)[1]
    return delay_minutes_from_seconds(closest_difference)

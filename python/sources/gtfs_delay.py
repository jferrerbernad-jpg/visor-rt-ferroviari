import csv
import math
import unicodedata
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


def load_operator_schedules(gtfs_dir, reference_date=None):
    gtfs_dir = Path(gtfs_dir)
    if reference_date is None:
        reference_date = datetime.now(SERVICE_TIMEZONE).date()
    routes = {}
    with (gtfs_dir / "routes.txt").open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        for row in csv.DictReader(file):
            route_id = row.get("route_id", "")
            if route_id.startswith(("TMB_", "FGC_")):
                routes[route_id] = normalize_label(row.get("route_short_name"))

    trips = {}
    with (gtfs_dir / "trips.txt").open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        for row in csv.DictReader(file):
            route_name = routes.get(row.get("route_id", ""))
            if route_name:
                trips[row["trip_id"]] = (
                    route_name,
                    normalize_label(row.get("trip_headsign")),
                    row.get("service_id", ""),
                )

    arrivals = defaultdict(list)
    with (gtfs_dir / "stop_times.txt").open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        for row in csv.DictReader(file):
            trip = trips.get(row.get("trip_id", ""))
            scheduled_time = row.get("arrival_time") or row.get("departure_time")
            if not trip or not scheduled_time:
                continue
            hours, minutes, seconds = (
                int(part) for part in scheduled_time.split(":")
            )
            arrivals[
                (trip[0], trip[1], normalize_stop_id(row.get("stop_id")))
            ].append((trip[2], hours * 3600 + minutes * 60 + seconds))

    calendars = {}
    with (gtfs_dir / "calendar.txt").open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        for row in csv.DictReader(file):
            calendars[row["service_id"]] = row

    service_ids = {
        service_id
        for scheduled_arrivals in arrivals.values()
        for service_id, _ in scheduled_arrivals
    }
    service_dates = {
        (reference_date + timedelta(days=offset)).strftime("%Y%m%d")
        for offset in (-1, 0, 1)
    }
    exceptions = {}
    with (gtfs_dir / "calendar_dates.txt").open(
        encoding="utf-8-sig",
        newline="",
    ) as file:
        for row in csv.DictReader(file):
            service_id = row.get("service_id", "")
            service_date = row.get("date", "")
            if service_id in service_ids and service_date in service_dates:
                exceptions[(service_id, service_date)] = row["exception_type"]

    return {
        "arrivals": arrivals,
        "calendars": calendars,
        "exceptions": exceptions,
    }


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

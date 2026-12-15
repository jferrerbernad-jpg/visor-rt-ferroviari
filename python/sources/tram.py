import csv
import difflib
import json
import os
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from google.transit import gtfs_realtime_pb2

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

BASE_URL = "https://opendata.tram.cat"
TOKEN_URL = f"{BASE_URL}/connect/token"
API_URL = f"{BASE_URL}/api/v1"

AQUI = Path(__file__).resolve().parent
GTFS_DIR = Path(os.environ.get("TRAM_GTFS_DIR", AQUI.parents[1] / "gtfs_tmob"))
OUTPUT_FILE = AQUI.parent / "tram_vehicles_normalized.json"

TZ_SERVEI = ZoneInfo("Europe/Madrid")
TOLERANCIA_PASSADA_S = 300   # arribades passades fins a 5 min es mostren com a 0
MAX_ETA_MIN = 180            # per sobre d'això es considera un error de dia/parada

ROUTE_COLOR = "#008076"      # color únic per a totes les línies de TRAM

# Prefix dels identificadors del GTFS estàtic per xarxa (ID de l'API -> prefix)
PREFIX_XARXA = {1: "TBX", 2: "TBS"}
LINIES_PER_XARXA = {
    1: {"T1", "T2", "T3"},
    2: {"T4", "T5", "T6"},
}

# Noms de l'API que no s'arriben a casar sols: nom API -> nom a stops.txt
ALIAS_NOMS = {
    "Hospital SJD|TV3": "Hospital Sant Joan Despí | TV3",
}

ABREVIATURES = {"st": "sant", "z": "zona"}
PARAULES_BUIDES = {"de", "del", "la", "les", "el", "els", "l", "d", "i"}


# ============================================================
# API
# ============================================================

def carregar_credencials(nom=".env.tbs"):

    # 1. Intentar obtener credenciales de Render
    client_id = os.environ.get("CLIENT_ID", "").strip()
    client_secret = os.environ.get("CLIENT_SECRET", "").strip()

    if client_id and client_secret:
        return client_id, client_secret

    # 2. Si no existen, utilizar el archivo local
    fitxer = AQUI / nom

    if fitxer.exists():
        config = {}

        for linia in fitxer.read_text(encoding="utf-8").splitlines():
            linia = linia.strip()

            if linia and not linia.startswith("#") and "=" in linia:
                clau, valor = linia.split("=", 1)
                config[clau.strip()] = valor.strip().strip("\"'")

        client_id = config.get("CLIENT_ID", "").strip()
        client_secret = config.get("CLIENT_SECRET", "").strip()

        if client_id and client_secret:
            return client_id, client_secret

    raise RuntimeError(
        "Falten les credencials TRAM: CLIENT_ID i CLIENT_SECRET."
    )


def obtenir_token(client_id, client_secret):
    r = requests.post(
        TOKEN_URL,
        data={"grant_type": "client_credentials",
              "client_id": client_id, "client_secret": client_secret},
        timeout=30,
    )
    r.raise_for_status()
    return r.json()["access_token"]


def api_get(token, cami, params=None):
    r = requests.get(f"{API_URL}/{cami}",
                     headers={"Authorization": f"Bearer {token}"},
                     params=params, timeout=30)
    r.raise_for_status()
    return r


def api_llista(token, cami, params=None):
    params = {"page": 0, "pageSize": 100, **(params or {})}
    dades = api_get(token, cami, params).json()
    if isinstance(dades, list):
        return dades
    for clau in ("data", "items", "results"):
        if isinstance(dades.get(clau), list):
            return dades[clau]
    return []


def text_localitzat(valor):
    if isinstance(valor, dict):
        valor = valor.get("ca") or valor.get("es") or valor.get("en")
    if not isinstance(valor, str):
        return None
    return valor.strip() or None


def text_localitzat_i18n(valor):
    if not isinstance(valor, dict):
        return {}
    result = {}
    for language in ("ca", "es", "en"):
        text = valor.get(language)
        if isinstance(text, str) and text.strip():
            result[language] = text.strip()
    if not result:
        text = text_localitzat(valor)
        if text:
            result = {"ca": text, "es": text, "en": text}
    return result


def indexar_alteracions(alteracions):
    per_linia = defaultdict(list)
    for alteracio in alteracions:
        if not isinstance(alteracio, dict):
            continue
        titol = text_localitzat(alteracio.get("title"))
        if not titol:
            continue
        for linia in set(alteracio.get("lines") or []):
            clau = str(linia).strip().upper()
            if clau:
                per_linia[clau].append(alteracio)
    return per_linia


def afegir_dades_alteracio(
    registre,
    nom_linia,
    alteracions_per_linia,
    network_id=None,
):
    clau = str(nom_linia or "").strip().upper()
    linies_per_xarxa = LINIES_PER_XARXA.get(network_id)
    if linies_per_xarxa is not None and clau not in linies_per_xarxa:
        registre["alteracions"] = "none"
        return
    alteracions = alteracions_per_linia.get(clau, ())
    if not alteracions:
        registre["alteracions"] = "none"
        return

    registre["alteracions"] = "active"
    description_i18n = {language: [] for language in ("ca", "es", "en")}
    for alteracio in alteracions:
        title_i18n = text_localitzat_i18n(alteracio.get("title"))
        description_i18n_values = text_localitzat_i18n(
            alteracio.get("description")
        )
        for language in ("ca", "es", "en"):
            texts = (
                title_i18n.get(language),
                description_i18n_values.get(language),
            )
            for text in texts:
                if text and text not in description_i18n[language]:
                    description_i18n[language].append(text)

    joined = {
        language: "\n\n".join(texts)
        for language, texts in description_i18n.items()
        if texts
    }
    if joined:
        registre["descripcio_i18n"] = joined
        registre["descripcio"] = (
            joined.get("ca") or joined.get("es") or joined.get("en")
        )


def llegir_posicions(token, network_id):
    """VehiclePosition amb GPS: única font de la posició."""
    feed = gtfs_realtime_pb2.FeedMessage()
    feed.ParseFromString(
        api_get(token, "gtfsrealtime/vehicleUpdate",
                {"networkId": network_id}).content)

    for e in feed.entity:
        if e.HasField("vehicle") and e.vehicle.HasField("position"):
            v = e.vehicle
            yield {
                "vehicle_id": v.vehicle.id or e.id,
                "route_id": v.trip.route_id,
                "trip_id": v.trip.trip_id,
                "start_date": v.trip.start_date,
                "lat": v.position.latitude,
                "lon": v.position.longitude,
                "timestamp": v.timestamp,
            }


def carregar_actius(token, nom_xarxa, network_id):
    """{vehicle_id: registre d'activevehicles}, només de la línia on circula."""
    actius = {}
    for linia in api_llista(token, "lines", {"network": nom_xarxa}):
        resposta = api_get(token, "activevehicles",
                           {"networkId": network_id, "lineId": linia["id"]}).json()
        for v in resposta:
            if str(v.get("lineId")) == str(linia["id"]):   # descarta lineId=0
                actius[str(v["vehicleId"])] = v
    return actius


# ============================================================
# GTFS ESTÀTIC
# ============================================================

def llegir_csv(cami):
    with open(cami, encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


def segons(text):
    """'25:10:00' -> segons. El GTFS admet hores >= 24 passada la mitjanit."""
    h, m, s = (int(x) for x in text.strip().split(":"))
    return h * 3600 + m * 60 + s


def carregar_estatic(gtfs_dir, trip_ids):
    """
    Retorna:
      noms:    {stop_id: stop_name}
      viatges: {trip_id: [(stop_id, segons)]} ordenat per stop_sequence,
               només dels viatges demanats.
    """
    noms, viatges = {}, defaultdict(list)
    stops_txt, times_txt = gtfs_dir / "stops.txt", gtfs_dir / "stop_times.txt"
    if not (stops_txt.exists() and times_txt.exists()):
        return noms, {}

    for r in llegir_csv(stops_txt):
        noms[r["stop_id"]] = r.get("stop_name") or ""

    for r in llegir_csv(times_txt):
        if r["trip_id"] not in trip_ids:
            continue
        valor = (r.get("arrival_time") or r.get("departure_time") or "").strip()
        if valor:
            viatges[r["trip_id"]].append(
                (int(r["stop_sequence"]), r["stop_id"], segons(valor)))

    return noms, {t: [(sid, s) for _, sid, s in sorted(v)] for t, v in viatges.items()}


def resoldre_trip(viatges, trip_id, prefix):
    """Troba el trip_id estàtic: amb el prefix de la xarxa primer, i tal qual com a recurs."""
    for candidat in (f"{prefix}_{trip_id}" if prefix else None, trip_id):
        if candidat and candidat in viatges:
            return candidat
    return None


# ============================================================
# CASAR PARADES PER NOM (dins de les parades del viatge)
# ============================================================

def tokens_nom(nom):
    text = unicodedata.normalize("NFKD", nom or "").encode("ascii", "ignore").decode().lower()
    return [ABREVIATURES.get(t, t)
            for t in re.sub(r"[^a-z0-9]+", " ", text).split()
            if t not in PARAULES_BUIDES]


def trobar_parada(parades, nom_api, noms):
    """
    Busca nom_api entre les parades d'un viatge.
    Retorna (stop_id, segons, mètode) o None.
    """
    objectiu = tokens_nom(ALIAS_NOMS.get(nom_api, nom_api))
    if not objectiu:
        return None

    candidats = [(sid, secs, tokens_nom(noms.get(sid, ""))) for sid, secs in parades]

    # 1. Nom normalitzat idèntic
    for sid, secs, t in candidats:
        if t == objectiu:
            return sid, secs, "exacte"

    # 2. Mateix nombre de paraules, cadascuna prefix de l'estàtica (V.O. -> Vila Olímpica)
    for sid, secs, t in candidats:
        if len(t) == len(objectiu) and all(s.startswith(a) for a, s in zip(objectiu, t)):
            return sid, secs, "prefix"

    # 3. Semblança textual, només si guanya amb marge
    text = " ".join(objectiu)
    puntuats = sorted(
        ((difflib.SequenceMatcher(None, text, " ".join(t)).ratio(), sid, secs)
         for sid, secs, t in candidats), reverse=True)
    if puntuats and puntuats[0][0] >= 0.75 and (
            len(puntuats) == 1 or puntuats[0][0] - puntuats[1][0] >= 0.05):
        return puntuats[0][1], puntuats[0][2], "aproximat"

    return None


# ============================================================
# ETA
# ============================================================

def inici_dia_servei(dia):
    """Instant UTC d'origen de les hores GTFS: migdia menys 12 h (robust a canvis d'hora)."""
    migdia = datetime(dia.year, dia.month, dia.day, 12, tzinfo=TZ_SERVEI)
    return migdia.astimezone(timezone.utc) - timedelta(hours=12)


def dies_candidats(start_date, ara):
    try:
        return [datetime.strptime(start_date, "%Y%m%d").date()]
    except (TypeError, ValueError):
        avui = ara.astimezone(TZ_SERVEI).date()
        return [avui, avui - timedelta(days=1)]


def calcular_eta(segons_prog, start_date, delay_s, ara):
    """ETA (minuts) = hora programada + retard - ara."""
    retard = timedelta(seconds=delay_s or 0)
    programades = [inici_dia_servei(d) + timedelta(seconds=segons_prog)
                   for d in dies_candidats(start_date, ara)]
    # Sense start_date, tria el dia de servei més coherent amb l'hora actual
    programada = min(programades, key=lambda p: abs(p + retard - ara))

    falten = (programada + retard - ara).total_seconds()
    if falten < -TOLERANCIA_PASSADA_S:
        return {"estat": "arribada_passada"}
    if falten > MAX_ETA_MIN * 60:
        return {"estat": "eta_massa_llunyana"}

    return {
        "estat": "ok" if delay_s is not None else "ok_sense_retard",
        "minuts": max(0, round(falten / 60)),
    }


# ============================================================
# NORMALITZACIÓ
# ============================================================

def normalitzar(
    p,
    actiu,
    prefix,
    ctx,
    ara,
    stats,
    alteracions_per_linia=None,
    network_id=None,
):
    if actiu and str(actiu.get("lineId")) != str(p["route_id"]):
        stats["linia_diferent"] += 1
        actiu = None
    if not actiu:
        stats["sense_actiu"] += 1
        actiu = {}

    next_code = actiu.get("nextStopCode") or None   # 0 = sense dada
    next_name = actiu.get("nextStopName") or None
    delay_minutes = delay_minutes_from_seconds(actiu.get("delay"))

    # ---- ETA: trip_id -> parades del viatge -> parada pel nom ----
    eta = {}
    if next_name and p["trip_id"] and ctx["viatges"]:
        trip_est = resoldre_trip(ctx["viatges"], p["trip_id"], prefix)
        if not trip_est:
            stats["trip_estatic_no_trobat"] += 1
            ctx["exemples"]["trip"].add(p["trip_id"])
        else:
            parada = trobar_parada(ctx["viatges"][trip_est], next_name, ctx["noms"])
            if not parada:
                stats["parada_no_trobada"] += 1
                ctx["exemples"]["nom"].add(next_name)
            else:
                sid, segons_prog, metode = parada

                if prefix and not sid.startswith(f"{prefix}_"):
                    stats["parada_d_una_altra_xarxa"] += 1
                else:
                    stats[f"parada_{metode}"] += 1
                    # Comprovació: el codi de l'API amb prefix coincideix amb la parada trobada pel nom?
                    stats["codi_coincideix_amb_nom"
                          if f"{prefix}_{next_code}" == sid
                          else "codi_no_coincideix_amb_nom"] += 1
                    eta = calcular_eta(segons_prog, p["start_date"],
                                       actiu.get("delay"), ara)
                    stats[f"eta_{eta['estat']}"] += 1

    registre = {
        "vehicle_id": p["vehicle_id"],
        "operador": "TRAM",
        "network_id": network_id,
        "route_id": p["route_id"],
        "route_short_name": actiu.get("lineName"),
        "route_color": ROUTE_COLOR,
        "trip_id": p["trip_id"],
        "destinacio": actiu.get("destinationStopName"),
        "posicio": {"lat": p["lat"], "lon": p["lon"]},
        "source": "vehicle position",
        "next_stop_id": next_code,
        "next_stop_name": next_name,
        # Minuts fins a la propera parada (com a FGC)
        "arrival_time": eta.get("minuts"),
        "delay_minutes": delay_minutes,
        "service_status": service_status_for_delay(delay_minutes),
        "last_update": datetime.fromtimestamp(
            p["timestamp"] or ara.timestamp(), timezone.utc).isoformat(),
    }
    afegir_dades_alteracio(
        registre,
        actiu.get("lineName"),
        alteracions_per_linia or {},
        network_id,
    )
    # Només s'eliminen None i "": un arrival_time de 0 és vàlid
    return {k: v for k, v in registre.items() if v is not None and v != ""}


# ============================================================
# MAIN
# ============================================================

def main():
    token = obtenir_token(*carregar_credencials())
    ara = datetime.now(timezone.utc)
    stats = Counter()
    alteracions_per_linia = indexar_alteracions(
        api_llista(token, "Alterations")
    )

    # 1. Posicions i vehicles actius de totes les xarxes
    dades = []
    for xarxa in api_llista(token, "networks"):
        nid, nom = xarxa["id"], xarxa["name"]
        prefix = PREFIX_XARXA.get(nid, "")
        posicions = list(llegir_posicions(token, nid))
        actius = carregar_actius(token, nom, nid)
        print(f"{nom}: {len(posicions)} posicions | {len(actius)} vehicles actius")
        dades.append((nid, prefix, posicions, actius))

    # 2. GTFS estàtic: només els viatges que circulen ara (amb prefix i tal qual)
    trip_ids = {
        t for _, prefix, posicions, _ in dades for p in posicions if p["trip_id"]
        for t in (f"{prefix}_{p['trip_id']}", p["trip_id"])
    }
    noms, viatges = carregar_estatic(GTFS_DIR, trip_ids)
    ctx = {
        "noms": noms,
        "viatges": viatges,
        "exemples": {"trip": set(), "nom": set()},
    }
    n_trips = sum(1 for _, _, ps, _ in dades for p in ps if p["trip_id"])
    print(f"\nGTFS ({GTFS_DIR}): {len(noms)} parades | "
          f"{len(viatges)} viatges carregats per a {n_trips} vehicles")

    # 3. Normalitzar
    vehicles = [
        normalitzar(
            p,
            actius.get(str(p["vehicle_id"])),
            prefix,
            ctx,
            ara,
            stats,
            alteracions_per_linia,
            network_id,
        )
        for network_id, prefix, posicions, actius in dades for p in posicions
    ]

    # 4. Diagnòstic
    print(f"\nVehicles: {len(vehicles)}")
    for camp in ("route_short_name", "destinacio", "next_stop_name", "arrival_time"):
        print(f"{camp}: {sum(camp in v for v in vehicles)}")
    for clau, n in sorted(stats.items()):
        print(f"  {clau}: {n}")
    for trip in sorted(ctx["exemples"]["trip"])[:8]:
        print(f"  [trip sense horari estàtic] {trip}")
    for nom in sorted(ctx["exemples"]["nom"]):
        print(f"  [parada no casada] {nom!r} -> afegeix-la a ALIAS_NOMS")

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_FILE.write_text(json.dumps(vehicles, ensure_ascii=False, indent=2),
                           encoding="utf-8")
    print(f"JSON desat a: {OUTPUT_FILE}")


if __name__ == "__main__":
    main()

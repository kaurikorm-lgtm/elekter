"""Fetch Nord Pool REMIT UMM messages (production and transmission outages) for the zones on the
transfer map into umm.json. Public API, no key needed: https://ummapi.nordpoolgroup.com/messages

Output: {"fetched": ts, "items": [{id, url, kind: "prod"|"trans", planned, name, zone | from+to,
          periods: [[start, stop, unavailableMW], ...]}], "error": str|None}
Only messages with at least MIN_MW unavailable that overlap [now - 24 h, now + 48 h] are kept.
"""
import json, datetime as dt, urllib.parse, urllib.request

EIC = {
    "10Y1001A1001A44P": "se1", "10Y1001A1001A45N": "se2", "10Y1001A1001A46L": "se3", "10Y1001A1001A47J": "se4",
    "10YFI-1--------U": "fi", "10Y1001A1001A39I": "ee", "10YLV-1001A00074": "lv", "10YLT-1001A0008Q": "lt",
    "10YPL-AREA-----S": "pl",
}
NAMES = {"SE1": "se1", "SE2": "se2", "SE3": "se3", "SE4": "se4", "FI": "fi", "EE": "ee", "LV": "lv", "LT": "lt", "PL": "pl"}
MIN_MW = 50
now = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0)
w0, w1 = now - dt.timedelta(hours=24), now + dt.timedelta(hours=48)
iso = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")
out = {"fetched": int(now.timestamp()), "source": "Nord Pool REMIT UMM", "items": [], "error": None}


def ts(s):
    if not s:
        return None
    try:
        return int(dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None


def zone(v):
    """Area may come as an EIC string, a name ("SE3") or an object with code/eic/name."""
    if isinstance(v, dict):
        for k in ("eic", "code", "areaEic", "name", "areaName"):
            z = zone(v.get(k))
            if z:
                return z
        return None
    if not v:
        return None
    v = str(v).strip()
    return EIC.get(v) or NAMES.get(v.upper())


def pick(d, *keys):
    for k in keys:
        if d.get(k) not in (None, ""):
            return d[k]
    return None


def is_active(m):
    st = m.get("eventStatus")
    if m.get("isOutdated"):
        return False
    return st in (None, 1, "1", "Active", "active")


def planned(m):
    u = m.get("unavailabilityType")
    return u in (1, "1", "Planned", "planned")


def periods(unit):
    res = []
    for p in unit.get("timePeriods") or []:
        a, b = ts(p.get("eventStart")), ts(p.get("eventStop"))
        mw = p.get("unavailableCapacity")
        if a is None or mw is None:
            continue
        b = b or int(w1.timestamp())
        if b <= w0.timestamp() or a >= w1.timestamp() or float(mw) < MIN_MW:
            continue
        res.append([a, b, round(float(mw))])
    return res


def get(params):
    url = "https://ummapi.nordpoolgroup.com/messages?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "korm-ee-price-page", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


try:
    base = {"eventStartDate": iso(w0), "eventStopDate": iso(w1), "IncludeOutdated": "false", "limit": 2000}
    msgs = []
    for mt in (1, 3):  # 1 = tootmise, 3 = ülekande katkestus
        skip = 0
        while True:
            r = get({**base, "messageTypes": mt, "skip": skip})
            items = r.get("items") if isinstance(r, dict) else r
            items = items or []
            msgs += items
            skip += len(items)
            if not items or not isinstance(r, dict) or skip >= (r.get("total") or 0) or skip >= 8000:
                break
    seen = set()
    for m in msgs:
        mid, ver = m.get("messageId"), m.get("version")
        if not mid or mid in seen or not is_active(m):
            continue
        seen.add(mid)
        base_item = {"id": mid, "url": f"https://umm.nordpoolgroup.com/#/messages/{mid}/{ver}" if ver else "https://umm.nordpoolgroup.com/",
                     "planned": planned(m)}
        for u in (m.get("productionUnits") or []) + (m.get("generationUnits") or []):
            z = zone(pick(u, "areaEic", "area", "biddingZone")) or next(
                (zone(a) for a in (m.get("areas") or []) if zone(a)), None)
            ps = periods(u)
            if z and ps:
                out["items"].append({**base_item, "kind": "prod", "name": u.get("name") or "tootmisüksus", "zone": z, "periods": ps})
        for u in m.get("transmissionUnits") or []:
            a = zone(pick(u, "outAreaEic", "outArea", "outAreaName"))
            b = zone(pick(u, "inAreaEic", "inArea", "inAreaName"))
            ps = periods(u)
            if (a or b) and ps:
                out["items"].append({**base_item, "kind": "trans", "name": u.get("name") or "liin",
                                     "from": a or b, "to": b or a, "periods": ps})
except Exception as e:  # keep the page working even if the API is down
    out["error"] = str(e)

with open("umm.json", "w") as f:
    json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
print(len(out["items"]), "UMM items", out["error"] or "")

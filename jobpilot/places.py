"""Open places data: the mledoze/countries world dataset (MIT/CC0 sources,
no API key) — https://github.com/mledoze/countries
Cached to data/countries.json for 30 days; built-in fallback when offline.
(The old restcountries.com v3 API was deprecated upstream in favour of a
keyed v5, so this keyless open dataset is used instead.)
Provides country names/aliases/codes/capitals + regions for scope matching
and the Profile country picker. No data leaves the machine except the
(one-time, cached) fetch of this public dataset."""
import json, re, threading, time, urllib.request
from pathlib import Path

from . import db

API_URL = "https://raw.githubusercontent.com/mledoze/countries/master/dist/countries.json"
CACHE = None  # set from db.DATA_DIR at call time (tests may relocate DATA_DIR)
TTL = 30 * 24 * 3600

def _cache_path():
    return Path(db.DATA_DIR) / "countries.json"

def cache_stale():
    p = _cache_path()
    if not p.exists(): return True
    try: return (time.time() - p.stat().st_mtime) > TTL
    except Exception: return True

def fetch_countries(timeout=12):
    req = urllib.request.Request(API_URL, headers={"User-Agent": "JobPilotAI/1.0 places"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8", "ignore"))
    if not isinstance(data, list):
        raise ValueError(f"unexpected places payload: {str(data)[:160]}")
    rows = []
    for c in data:
        name = ((c.get("name") or {}).get("common") or "").strip()
        if not name or (c.get("region") or "") == "Antarctic": continue
        rows.append({
            "name": name,
            "official": ((c.get("name") or {}).get("official") or "").strip(),
            "code2": c.get("cca2", ""), "code3": c.get("cca3", ""),
            "capital": (c.get("capital") or []),
            "region": c.get("region", ""), "subregion": c.get("subregion", ""),
            "alt": c.get("altSpellings") or [],
        })
    rows.sort(key=lambda x: x["name"])
    return rows

def refresh():
    rows = fetch_countries()
    p = _cache_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)
    return rows

def refresh_async():
    def _run():
        try: refresh()
        except Exception: pass
    threading.Thread(target=_run, daemon=True, name="places-refresh").start()

def load_countries():
    """Cached rows if present, else []. Never raises."""
    p = _cache_path()
    if p.exists():
        try: return json.loads(p.read_text(encoding="utf-8"))
        except Exception: return []
    return []

def list_countries():
    """For the UI picker: API data when cached, else built-in names."""
    rows = load_countries()
    if rows: return rows
    from .matching import COUNTRIES
    return [{"name": k.title(), "code2": "", "code3": "", "capital": [], "region": "", "subregion": "", "alt": []}
            for k in sorted(COUNTRIES)]

def _region_key(region, subregion):
    r = (region or "").lower(); s = (subregion or "").lower()
    if r == "africa": return "africa"
    if r == "europe": return "europe"
    if r == "americas":
        return "north-america" if "north" in s else "latin-america"
    if r == "asia":
        return "middle-east" if ("western asia" in s or "middle" in s) else "apac"
    if r == "oceania": return "apac"
    return ""

def build_token_map(rows):
    """{country_key(lower common name): {tokens:[...], region:str}}"""
    out = {}
    for c in rows:
        key = (c.get("name") or "").strip().lower()
        if not key: continue
        toks = set()
        for v in [c.get("name"), c.get("official"), c.get("code2"), c.get("code3")] + list(c.get("alt") or []):
            v = (v or "").strip().lower()
            if v: toks.add(v)
        for cap in c.get("capital") or []:
            cap = (cap or "").strip().lower()
            if cap: toks.add(cap)
        out[key] = {"tokens": sorted(toks), "region": _region_key(c.get("region"), c.get("subregion"))}
    return out

def load_token_map():
    return build_token_map(load_countries())

# Major cities/towns for the Local / International mode city selector.
# The mledoze dataset gives capitals; this adds key hiring cities/towns
# (especially Kenya) so local searches can target a specific city offline.
MAJOR_CITIES = {
    "kenya": [
        "Nairobi", "Mombasa", "Kisumu", "Nakuru", "Eldoret", "Thika", "Nyeri",
        "Machakos", "Kitui", "Meru", "Malindi", "Kitale", "Garissa", "Naivasha",
        "Embu", "Kericho", "Voi", "Kakamega", "Bungoma", "Busia", "Homa Bay",
        "Migori", "Kisii", "Narok", "Nanyuki", "Isiolo", "Lamu", "Lodwar",
        "Marsabit", "Wajir", "Mandera", "Kerugoya", "Bomet", "Kabarnet",
    ],
    "uganda": ["Kampala", "Entebbe", "Jinja", "Gulu", "Mbarara", "Mukono"],
    "tanzania": ["Dar es Salaam", "Dodoma", "Arusha", "Mwanza", "Mbeya", "Zanzibar"],
    "rwanda": ["Kigali", "Butare", "Gisenyi"],
    "united kingdom": ["London", "Manchester", "Birmingham", "Leeds", "Edinburgh",
                       "Glasgow", "Bristol", "Liverpool", "Oxford", "Cambridge"],
    "united states": ["New York", "San Francisco", "Austin", "Seattle", "Boston",
                      "Chicago", "Los Angeles", "Atlanta", "Washington", "Denver"],
    "canada": ["Toronto", "Vancouver", "Montreal", "Calgary", "Ottawa"],
    "united arab emirates": ["Dubai", "Abu Dhabi", "Sharjah"],
    "germany": ["Berlin", "Munich", "Hamburg", "Frankfurt", "Cologne", "Stuttgart", "Böblingen"],
    "netherlands": ["Amsterdam", "Rotterdam", "The Hague", "Utrecht"],
    "france": ["Paris", "Lyon", "Marseille", "Toulouse"],
    "australia": ["Sydney", "Melbourne", "Brisbane", "Perth", "Adelaide"],
    "india": ["Bangalore", "Mumbai", "Delhi", "Hyderabad", "Pune", "Chennai"],
    "south africa": ["Johannesburg", "Cape Town", "Durban", "Pretoria"],
    "nigeria": ["Lagos", "Abuja", "Port Harcourt"],
    "ireland": ["Dublin", "Cork", "Galway"],
    "switzerland": ["Zurich", "Geneva", "Basel"],
    "singapore": ["Singapore"],
    "japan": ["Tokyo", "Osaka", "Kyoto"],
    "brazil": ["São Paulo", "Rio de Janeiro", "Brasília"],
    "mexico": ["Mexico City", "Guadalajara", "Monterrey"],
    "spain": ["Madrid", "Barcelona", "Valencia"],
    "italy": ["Milan", "Rome", "Turin"],
    "poland": ["Warsaw", "Kraków", "Wrocław"],
    "sweden": ["Stockholm", "Gothenburg", "Malmö"],
    "portugal": ["Lisbon", "Porto"],
    "qatar": ["Doha"],
    "saudi arabia": ["Riyadh", "Jeddah", "Dammam"],
}

INTERNATIONAL_CITIES = [
    "London", "Manchester", "Dublin", "Berlin", "Munich", "Frankfurt", "Amsterdam",
    "Paris", "Zurich", "Geneva", "Stockholm", "Madrid", "Barcelona", "Milan",
    "Warsaw", "Dubai", "Abu Dhabi", "Doha", "Riyadh", "Johannesburg", "Cape Town",
    "Lagos", "Nairobi", "Kampala", "Kigali", "Dar es Salaam", "Toronto", "Vancouver",
    "New York", "San Francisco", "Austin", "Seattle", "Boston", "Chicago",
    "Sydney", "Melbourne", "Singapore", "Tokyo", "Bangalore", "Mumbai",
    "São Paulo", "Mexico City",
]


def _norm_country_key(name):
    return re.sub(r"[^a-z]+", " ", (name or "").lower()).strip()


def cities_for(country, rows=None):
    """City choices for a country: curated major cities + dataset capitals.
    Never raises; falls back to the built-in map when the cache is missing."""
    key = _norm_country_key(country)
    out, seen = [], set()
    def add(c):
        c = (c or "").strip()
        if c and c.lower() not in seen:
            seen.add(c.lower()); out.append(c)
    for city in MAJOR_CITIES.get(key, []):
        add(city)
    if rows is None:
        rows = load_countries() or []
    for r in rows:
        names = {_norm_country_key(r.get("name")), _norm_country_key(r.get("official"))}
        if key and key in names:
            for cap in (r.get("capital") or []):
                add(cap)
            break
    if key and not out:
        # try resolving aliases/codes through the matching country map
        try:
            from .matching import _place_map
            for ckey, info in _place_map().items():
                if key == ckey or key in (info.get("tokens") or []):
                    for city in MAJOR_CITIES.get(ckey, []):
                        add(city)
                    break
        except Exception:
            pass
    return out


def international_cities(exclude_country=""):
    out, seen = [], set()
    if exclude_country:
        # Don't offer the candidate's own country's towns as "international".
        for c in cities_for(exclude_country):
            seen.add(str(c or "").strip().lower())
    for c in INTERNATIONAL_CITIES:
        if c and c.lower() not in seen:
            seen.add(c.lower()); out.append(c)
    # include capitals of the cached country dataset too
    for r in load_countries() or []:
        for cap in (r.get("capital") or []):
            cap = (cap or "").strip()
            if cap and cap.lower() not in seen:
                seen.add(cap.lower()); out.append(cap)
    return out

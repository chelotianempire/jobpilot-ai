"""Open places data: the mledoze/countries world dataset (MIT/CC0 sources,
no API key) — https://github.com/mledoze/countries
Cached to data/countries.json for 30 days; built-in fallback when offline.
(The old restcountries.com v3 API was deprecated upstream in favour of a
keyed v5, so this keyless open dataset is used instead.)
Provides country names/aliases/codes/capitals + regions for scope matching
and the Profile country picker. No data leaves the machine except the
(one-time, cached) fetch of this public dataset."""
import json, threading, time, urllib.request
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

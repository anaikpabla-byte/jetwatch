"""jetwatch - a Telegram alert a few minutes before a private jet flies over you.

WHERE THE AIRCRAFT COME FROM. Not Flightradar24: its API is paid, and it hides the very aircraft you want (owners
ask to be blocked). The community receiver networks adsb.fi and adsb.lol publish every aircraft their volunteers'
antennas hear, free and without a key, in the same format - position, height, speed, heading and the aircraft
type, refreshed every second or two. One request every 15 s for the 25 nautical miles around you.

WHAT COUNTS AS A PRIVATE JET. The aircraft TYPE (BIZJETS below): Gulfstream, Global, Challenger, Learjet, Citation,
Falcon, Phenom, Hawker, PC-24, HondaJet and the rest of the business-jet families. An airliner in private hands
(a BBJ) looks like any 737 and is missed; an aircraft flying under a privacy address has no type and is missed.

WHAT COUNTS AS "OVER ME". Each aircraft's path is run forward in a straight line to the moment it is closest to
you. You are told when that moment is within `lead_min` minutes AND it will be worth looking up for: at least
`min_elev` degrees above the horizon at that point, or within `near_km` on the ground - and below `ceiling_ft`
(a jet cruising at 41,000 ft is a dot; the ones worth going outside for are the low ones). One alert per aircraft
per pass. A jet that turns after the alert is a false alarm; that is the price of a few minutes' warning.

WHERE "ME" IS. Two places are kept. HOME: a pin you send the bot on Telegram, or this PC's own Windows location.
LIVE: while you share your live location with the bot on Telegram, the watch follows you; when that stops it goes
back to home. Only a rounded position (about 1 km) is sent to the aircraft services.

Telegram: /jets (status), /jets on | off, /jets all | low, /jets hours 7 22, /jets home, /jets test.
State: data/jetwatch.json. Nothing here calls you - a jet is a Telegram message, never a phone call.
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
import time
from datetime import datetime

import httpx

from pathlib import Path

import tg


class config:  # noqa - stand-in for the host app's settings
    DATA_DIR = Path(os.environ.get("JETWATCH_DATA", Path(__file__).resolve().parent / "data"))


class db:  # noqa - stand-in for the host app's event log
    @staticmethod
    def event(level, source, text):
        print(f"[{level}] {source}: {text}", flush=True)


config.DATA_DIR.mkdir(parents=True, exist_ok=True)

STATE = config.DATA_DIR / "jetwatch.json"
SOURCES = (("adsb.fi", "https://opendata.adsb.fi/api/v2/lat/{lat}/lon/{lon}/dist/{nm}", "aircraft"),
           ("adsb.lol", "https://api.adsb.lol/v2/point/{lat}/{lon}/{nm}", "ac"))
TRACK_URL = "https://globe.adsb.fi/?icao={hex}"
POLL_SECS = 15
QUERY_NM = {"low": 25, "all": 40}     # how far out to look: 4 minutes of a low jet, or of one at cruise
REALERT_SECS = 1800                   # the same aircraft again within half an hour is the same pass
DEFAULTS = {"enabled": True, "mode": "low", "ceiling_ft": 18000, "min_elev": 25, "near_km": 3.0, "lead_min": 4,
            "hours": [7, 22], "home": None, "live": None,
            "clouds": True, "always_km": 8.0, "always_lead_min": 6, "always_elev": 15, "min_elev_near": 8}
# see ALWAYS, worth_it_big() and hidden()
RATE_HORIZON_MIN = 3.0                 # how far ahead a climb or descent is projected (see assess)
HTTP = httpx.Client(timeout=httpx.Timeout(8.0, connect=4.0), headers={"User-Agent": "jetwatch/1"})

BIZJETS = {
    "GLF2": "Gulfstream II", "GLF3": "Gulfstream III", "GLF4": "Gulfstream IV / G450", "GLF5": "Gulfstream V / G550",
    "GLF6": "Gulfstream G650", "GA4C": "Gulfstream G400", "GA5C": "Gulfstream G500", "GA6C": "Gulfstream G600",
    "GA7C": "Gulfstream G700", "GA8C": "Gulfstream G800", "G280": "Gulfstream G280", "G150": "Gulfstream G150",
    "GALX": "Gulfstream G200", "ASTR": "Gulfstream G100 / Astra",
    "GLEX": "Bombardier Global Express / 6000", "GL5T": "Bombardier Global 5000 / 5500", "GL6T": "Bombardier Global 6500",
    "GL7T": "Bombardier Global 7500", "GL8T": "Bombardier Global 8000", "CL30": "Bombardier Challenger 300",
    "CL35": "Bombardier Challenger 350 / 3500", "CL60": "Bombardier Challenger 600-series",
    "LJ23": "Learjet 23", "LJ24": "Learjet 24", "LJ25": "Learjet 25", "LJ28": "Learjet 28", "LJ31": "Learjet 31",
    "LJ35": "Learjet 35", "LJ36": "Learjet 36", "LJ40": "Learjet 40", "LJ45": "Learjet 45", "LJ55": "Learjet 55",
    "LJ60": "Learjet 60", "LJ70": "Learjet 70", "LJ75": "Learjet 75",
    "C500": "Cessna Citation I", "C501": "Cessna Citation I/SP", "C510": "Cessna Citation Mustang",
    "C525": "Cessna CitationJet / CJ1", "C25M": "Cessna Citation M2", "C25A": "Cessna Citation CJ2",
    "C25B": "Cessna Citation CJ3", "C25C": "Cessna Citation CJ4", "C550": "Cessna Citation II / Bravo",
    "C551": "Cessna Citation II/SP", "C55B": "Cessna Citation Bravo", "C560": "Cessna Citation V / Ultra / Encore",
    "C56X": "Cessna Citation Excel / XLS", "C650": "Cessna Citation III / VI / VII", "C680": "Cessna Citation Sovereign",
    "C68A": "Cessna Citation Latitude", "C700": "Cessna Citation Longitude", "C750": "Cessna Citation X",
    "E50P": "Embraer Phenom 100", "E55P": "Embraer Phenom 300", "E545": "Embraer Praetor 500 / Legacy 450",
    "E550": "Embraer Praetor 600 / Legacy 500", "E35L": "Embraer Legacy 600 / 650",
    "FA10": "Dassault Falcon 10", "FA20": "Dassault Falcon 20", "FA50": "Dassault Falcon 50", "F900": "Dassault Falcon 900",
    "F2TH": "Dassault Falcon 2000", "FA6X": "Dassault Falcon 6X", "FA7X": "Dassault Falcon 7X", "FA8X": "Dassault Falcon 8X",
    "H25A": "Hawker 125", "H25B": "Hawker 800 / 900", "H25C": "Hawker 1000", "HA4T": "Hawker 4000",
    "BE40": "Beechjet / Hawker 400", "PRM1": "Beechcraft Premier I", "MU30": "Mitsubishi Diamond",
    "PC24": "Pilatus PC-24", "HDJT": "HondaJet", "SF50": "Cirrus Vision Jet", "EA50": "Eclipse 500",
    "SJ30": "SyberJet SJ30", "WW24": "IAI Westwind", "SBR1": "Sabreliner", "SBR2": "Sabreliner",
}
# Callsign prefixes of companies that fly business jets for other people - worth a word in the alert.
OPERATORS = {"EJA": "NetJets", "NJE": "NetJets Europe", "LXJ": "Flexjet", "VJT": "VistaJet", "XOJ": "XO",
             "WUP": "Wheels Up", "EJM": "Executive Jet Management", "JTL": "Jet Linx", "ASP": "AirSprint",
             "TWY": "Solairus Aviation"}
COMPASS = ("north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west")

_lock = threading.Lock()
_alerted: dict = {}                    # hex -> when we last told you about it
_owners: dict = {}                     # hex -> registered owner ("" when the lookup found nothing)
_last = {"at": 0.0, "ok": False, "source": "", "aircraft": 0, "jets": 0, "error": "", "alerts": 0, "hidden": 0}


# ---- settings and place --------------------------------------------------------------------------------------
def load() -> dict:
    try:
        return {**DEFAULTS, **json.loads(STATE.read_text(encoding="utf-8"))}
    except Exception:  # noqa
        return dict(DEFAULTS)


def save(**kv) -> dict:
    with _lock:
        st = load()
        st.update(kv)
        tmp = STATE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(st, indent=1), encoding="utf-8")
        os.replace(tmp, STATE)
        return st


def where(st: dict | None = None, now: float | None = None) -> tuple[float, float, str] | None:
    """(lat, lon, 'live' | 'home') - your live location while you are sharing one, otherwise home."""
    st, now = st or load(), now or time.time()
    live = st.get("live") or {}
    if live.get("lat") is not None and now < float(live.get("until") or 0):
        return float(live["lat"]), float(live["lon"]), "live"
    home = st.get("home") or {}
    if home.get("lat") is not None:
        return float(home["lat"]), float(home["lon"]), "home"
    return None


def on_location(loc: dict, edited: bool = False, date: float | None = None) -> str | None:
    """A location arrived on Telegram. A plain pin becomes HOME. A live share is followed until it ends; its
    position updates arrive as edits, many a minute, and those are taken in silently. Returns what to reply, or
    None for nothing."""
    try:
        lat, lon = float(loc["latitude"]), float(loc["longitude"])
    except (KeyError, TypeError, ValueError):
        return None
    period = loc.get("live_period")
    if period:
        # Telegram's "until I turn it off" is a period of 2^31-1 seconds; any other is counted from the message.
        until = time.time() + 86400 * 365 if int(period) >= 0x7FFFFFFF else float(date or time.time()) + int(period)
        was = where()
        save(live={"lat": lat, "lon": lon, "at": time.time(), "until": until})
        if edited or (was and was[2] == "live"):
            return None
        till = "until you stop sharing" if until - time.time() > 86400 else "until " + datetime.fromtimestamp(until).strftime("%H:%M")
        return f"Following you for private jets {till}. When that ends I go back to watching home."
    if edited:                                               # the edit that ends a live share carries no period
        if (load().get("live") or {}).get("lat") is not None:
            save(live=None)
            return "Live location stopped - I'm back to watching " + ("home." if where() else "nothing: send me a pin for home.")
        return None
    save(home={"lat": lat, "lon": lon, "at": time.time(), "from": "telegram"})
    return ("Got it - that pin is now home for the jet watch. " + ("Alerts are ON." if load().get("enabled") else "Alerts are OFF (/jets on)."))


# ---- which aircraft, and will it come over ---------------------------------------------------------------------
def jet_name(ac: dict) -> str | None:
    """The business-jet model this aircraft is, or None if it is not one (or its type is unknown)."""
    return BIZJETS.get(str(ac.get("t") or "").strip().upper())


# THE BIG ONES: the jets worth a look even through cloud. These are told
# whatever the clouds and whatever the height, and sooner (ALWAYS_LEAD_MIN) and from further off (ALWAYS_KM).
# Every Bombardier-badged business jet (Challenger, Global) and the Gulfstream G500 family and up.
ALWAYS = {"GLEX", "GL5T", "GL6T", "GL7T", "GL8T", "CL30", "CL35", "CL60",
          "GA5C", "GLF5", "GA6C", "GLF6", "GA7C", "GA8C"}


def big_one(ac: dict) -> bool:
    return str(ac.get("t") or "").strip().upper() in ALWAYS


# ---- can you SEE it: the clouds -----------------------------------------------------------------------------------
# A jet behind cloud cannot be seen, so it is not announced - except the big ones. Where the clouds are comes from the nearest airports' own weather reports
# (METAR, aviationweather.gov, free, no key): each cloud layer with its cover and height, and the visibility. A
# layer that is BROKEN or OVERCAST (5/8 of the sky or more) below the jet hides it; FEW or SCATTERED does not (you
# can look between them). Haze or rain also hides a jet further away than the visibility. If no report can be
# had, the alert goes out anyway and says the sky could not be checked - a missed jet is worse than a wasted look.
METAR_URL = "https://aviationweather.gov/api/data/metar?bbox={s},{w},{n},{e}&format=json"
WX_SECS = 600                          # reports are hourly; ask at most every 10 minutes
WX_MAX_AGE_H = 2.5                     # an older report says nothing about now
HIDES = {"BKN", "OVC", "OVX", "VV"}
COVER_WORDS = {"FEW": "a few clouds", "SCT": "scattered clouds", "BKN": "broken cloud", "OVC": "overcast",
               "OVX": "fog", "VV": "fog"}
_wx: dict = {"at": 0.0, "where": None, "sky": None}


def parse_sky(reports: list, lat0: float, lon0: float, now: float | None = None) -> dict | None:
    """The nearest usable report: {station, km, age_min, layers: [(cover, base_ft_msl)], vis_km}. None if none."""
    now = now or time.time()
    best = None
    for m in reports or []:
        clouds = m.get("clouds")
        if clouds is None or m.get("lat") is None:           # this station does not report the sky
            continue
        age_h = (now - float(m.get("obsTime") or 0)) / 3600.0
        if age_h > WX_MAX_AGE_H:
            continue
        dx = math.radians(float(m["lon"]) - lon0) * 6371.0 * math.cos(math.radians(lat0))
        km = math.hypot(dx, math.radians(float(m["lat"]) - lat0) * 6371.0)
        if best is None or km < best[0]:
            best = (km, m, age_h)
    if best is None:
        return None
    km, m, age_h = best
    elev_ft = float(m.get("elev") or 0) * 3.28084            # cloud bases are above the airfield; jets are above the sea
    layers = [(str(c.get("cover") or "").upper(), float(c.get("base") or 0) + elev_ft)
              for c in m["clouds"] if isinstance(c, dict) and c.get("base") is not None]
    vis = m.get("visib")
    try:
        vis_km = 16.0 if vis is None or str(vis).endswith("+") else float(vis) * 1.609
    except (TypeError, ValueError):
        vis_km = 16.0
    return {"station": m.get("icaoId") or "", "km": round(km, 1), "age_min": round(age_h * 60),
            "layers": sorted(layers, key=lambda x: x[1]), "vis_km": round(vis_km, 1)}


def weather(lat0: float, lon0: float) -> dict | None:
    """The sky near you now (cached WX_SECS). None when no airport report could be had."""
    key = (round(lat0, 1), round(lon0, 1))
    if _wx["sky"] is not None and _wx["where"] == key and time.time() - _wx["at"] < WX_SECS:
        return _wx["sky"]
    sky = None
    try:
        r = HTTP.get(METAR_URL.format(s=round(lat0 - 0.6, 2), n=round(lat0 + 0.6, 2), w=round(lon0 - 0.8, 2),
                                      e=round(lon0 + 0.8, 2)), timeout=8.0)
        if r.status_code == 200:
            sky = parse_sky(r.json() or [], lat0, lon0)
    except Exception:  # noqa
        sky = None
    _wx.update(at=time.time(), where=key, sky=sky)
    return sky


def hidden(a: dict, sky: dict | None) -> str:
    """Why you could NOT see this pass ("" = you could, or the sky is unknown)."""
    if not sky:
        return ""
    alt = a["alt_then_ft"]
    for cover, base in sky["layers"]:
        if cover in HIDES and base < alt - 200:
            return f"{COVER_WORDS.get(cover, cover.lower())} at {round(base, -2):,.0f} ft - it will be above the clouds"
    slant_km = math.hypot(a["d_km"], alt * 0.0003048)
    if slant_km > sky["vis_km"]:
        return f"visibility only {sky['vis_km']:.0f} km - it will be {slant_km:.0f} km away"
    return ""


def sky_words(sky: dict | None) -> str:
    """The sky in a few words, for the alert."""
    if not sky:
        return "couldn't check the clouds"
    if not sky["layers"]:
        return "clear sky"
    cover, base = sky["layers"][0]
    return f"{COVER_WORDS.get(cover, cover.lower())} at {round(base, -2):,.0f} ft"


def compass(bearing: float) -> str:
    return COMPASS[int((bearing % 360) / 45 + 0.5) % 8]


def assess(ac: dict, lat0: float, lon0: float) -> dict | None:
    """Run this aircraft's path forward in a straight line: when is it closest to (lat0, lon0), how far off on the
    ground, how high, and how far above the horizon will it be then. None if it is on the ground or has no position."""
    lat, lon = ac.get("lat"), ac.get("lon")
    alt = ac.get("alt_geom") if isinstance(ac.get("alt_geom"), (int, float)) else ac.get("alt_baro")
    if lat is None or lon is None or not isinstance(alt, (int, float)):
        return None                                          # alt_baro is the word "ground" for an aircraft on the ground
    x = math.radians(lon - lon0) * 6371.0 * math.cos(math.radians(lat0))    # km east of you
    y = math.radians(lat - lat0) * 6371.0                                   # km north of you
    gs, trk = ac.get("gs"), ac.get("track")
    vx = vy = 0.0
    if isinstance(gs, (int, float)) and isinstance(trk, (int, float)) and gs >= 60:
        v = gs * 1.852 / 60.0                                # km a minute
        vx, vy = v * math.sin(math.radians(trk)), v * math.cos(math.radians(trk))
        age = min(float(ac.get("seen_pos") or 0), 30.0) / 60.0
        x, y = x + vx * age, y + vy * age                    # the position is a few seconds old: bring it up to now
    now_d = math.hypot(x, y)
    speed2 = vx * vx + vy * vy
    t = -(x * vx + y * vy) / speed2 if speed2 else 0.0       # minutes until it is closest; negative = already going away
    past = t <= 0
    t = max(t, 0.0)
    cx, cy = x + vx * t, y + vy * t
    d = math.hypot(cx, cy)
    rate = next((float(ac[k]) for k in ("baro_rate", "geom_rate") if isinstance(ac.get(k), (int, float))), 0.0)   # ft a minute
    # A climb or descent is projected at most RATE_HORIZON_MIN ahead: a jet descending into an airport levels off and
    # lands, it does not keep going down for seven minutes (an early version projected a landing Challenger
    # down to 300 ft and called it visible under an overcast it was really flying above).
    alt_then = max(300.0, alt + rate * min(t, RATE_HORIZON_MIN))

    def up(height_ft: float, ground_km: float) -> float:
        return math.degrees(math.atan2(height_ft * 0.0003048, max(ground_km, 0.05)))
    return {"t_min": t, "past": past, "d_km": d, "alt_ft": float(alt), "alt_then_ft": alt_then, "elev": up(alt_then, d),
            "now_km": now_d, "elev_now": up(alt, now_d), "from": math.degrees(math.atan2(x, y)) % 360,
            "side": math.degrees(math.atan2(cx, cy)) % 360, "gs": gs, "track": trk, "rate": rate}


def worth_it(a: dict, st: dict) -> bool:
    """Is this pass one to go outside for, and is it time to say so? High enough in YOUR sky to see over houses and
    trees: min_elev degrees, or within near_km and still min_elev_near degrees up (a jet 300 ft up 3 km away is
    2 degrees - behind the neighbour's roof)."""
    if st.get("mode") != "all" and a["alt_then_ft"] > float(st.get("ceiling_ft") or 1e9):
        return False
    if a["t_min"] > float(st.get("lead_min") or 4):
        return False
    return a["elev"] >= float(st.get("min_elev") or 25) or (
        a["d_km"] <= float(st.get("near_km") or 3) and a["elev"] >= float(st.get("min_elev_near") or 8))


def worth_it_big(a: dict, st: dict) -> bool:
    """A big one (ALWAYS): told whatever the clouds and whatever the height - but only a pass you could actually look
    up at: within always_km and at least always_elev degrees above your horizon, a little earlier than the rest.
    (The first version - 15 km, 10 min, no height check - announced jets sitting 1-2 degrees above the horizon.)"""
    return (a["t_min"] <= float(st.get("always_lead_min") or 6) and a["d_km"] <= float(st.get("always_km") or 8)
            and a["elev"] >= float(st.get("always_elev") or 15))


def evaluate(aircraft: list, lat0: float, lon0: float, st: dict, now: float | None = None, seen: dict | None = None,
             sky_fn=None) -> list:
    """The private jets in this list you should be told about right now: [{ac, a (assess), name, big, sky}]. `seen` is
    the record of who has already been announced (hex -> time); it is updated here. `sky_fn(lat, lon)` gives the
    clouds (default: weather()) and is only asked when a smaller jet would otherwise be announced."""
    now = now or time.time()
    seen = _alerted if seen is None else seen
    sky_fn = sky_fn or weather
    out = []
    for ac in aircraft:
        name = jet_name(ac)
        hexid = str(ac.get("hex") or "").strip().lower()
        if not name or not hexid or (hexid in seen and now - seen[hexid] < REALERT_SECS):
            continue
        a = assess(ac, lat0, lon0)
        if not a:
            continue
        big = big_one(ac)
        if big and worth_it_big(a, st):
            sky = sky_fn(lat0, lon0)
        elif worth_it(a, st):
            sky = sky_fn(lat0, lon0) if st.get("clouds", True) else None
            why = hidden(a, sky) if st.get("clouds", True) else ""
            if why:
                # Not told: you could not see it. Remembered as told, so the next look does not weigh it again.
                seen[hexid] = now
                _last["hidden"] = _last.get("hidden", 0) + 1
                try:
                    db.event("info", "jetwatch", f"not told - {name} {str(ac.get('r') or '').strip()}: {why}")
                except Exception:  # noqa
                    pass
                continue
        else:
            continue
        seen[hexid] = now
        out.append({"ac": ac, "a": a, "name": name, "big": big, "sky": sky})
    for h in [h for h, t in seen.items() if now - t > 6 * 3600]:
        seen.pop(h, None)
    return out


# ---- telling you -------------------------------------------------------------------------------------------------
def owner(hexid: str) -> str:
    """Who the aircraft is registered to, from the free adsbdb register. Empty when it is not known; never raises."""
    if hexid in _owners:
        return _owners[hexid]
    name = ""
    try:
        r = HTTP.get(f"https://api.adsbdb.com/v0/aircraft/{hexid}", timeout=3.0)
        if r.status_code == 200:
            name = str((((r.json() or {}).get("response") or {}).get("aircraft") or {}).get("registered_owner") or "").strip()
    except Exception:  # noqa
        pass
    _owners[hexid] = name
    return name


def describe(hit: dict, now: float | None = None, test: bool = False) -> tuple[str, str]:
    """(the message, the live-tracking link) for one jet."""
    ac, a, now = hit["ac"], hit["a"], now or time.time()
    reg = str(ac.get("r") or "").strip()
    call = str(ac.get("flight") or "").strip()
    who = OPERATORS.get(call[:3]) if len(call) > 3 and call[:3].isalpha() and call[3:4].isdigit() else None
    mins = a["t_min"]
    big = hit.get("big", big_one(ac))
    what = "BIG private jet" if big else "Private jet"
    near = a["d_km"] < 3.0
    if test:
        head = "TEST - this is what an alert looks like (this jet is NOT over you)"
    elif a["past"] or mins < 0.4:
        head = f"{what} {'overhead' if near else 'passing'} NOW"
    else:
        head = f"{what} {'overhead' if near else 'passing'} in about {max(1, round(mins))} min"
    if big and not test:
        head = "⭐ " + head
    vert = "climbing" if a["rate"] > 300 else "descending" if a["rate"] < -300 else "level"
    lines = [f"✈️ {head}",
             " · ".join(x for x in (hit["name"], reg or call, who) if x),
             f"{a['alt_ft']:,.0f} ft, {vert}" + (f", {a['gs']:.0f} kt" if isinstance(a["gs"], (int, float)) else "")
             + f" - coming from the {compass(a['from'])}"]
    at = datetime.fromtimestamp(now + mins * 60).strftime("%H:%M")
    if a["d_km"] < 0.6:
        lines.append(f"Closest at {at}: straight over you, {a['alt_then_ft']:,.0f} ft up")
    else:
        lines.append(f"Closest at {at}: {a['d_km']:.1f} km to your {compass(a['side'])}, about {a['elev']:.0f}° above the horizon")
    if "sky" in hit:
        sky = hit.get("sky")
        why = hidden(a, sky)
        if why:                                              # only a big one gets here behind cloud
            lines.append(f"Sky: {why} - you probably won't see it, telling you because it's a big one")
        else:
            lines.append(f"Sky: {sky_words(sky)}" + (" - you should see it" if sky else ""))
    own = owner(str(ac.get("hex") or "").lower())
    if own:
        lines.append(f"Registered to: {own}")
    if ac.get("dbFlags") and int(ac.get("dbFlags") or 0) & 1:
        lines.append("Flagged military / government")
    return "\n".join(lines), TRACK_URL.format(hex=str(ac.get("hex") or "").lower())


def notify(hit: dict) -> bool:
    telegram_bot = tg
    text, url = describe(hit)
    ok = bool(telegram_bot.send_link(text, "Track it live", url))
    _last["alerts"] += 1
    try:
        db.event("info", "jetwatch", f"alert {'sent' if ok else 'NOT delivered'}: " + text.replace("\n", " | ")[:300])
    except Exception:  # noqa
        pass
    return ok


# ---- the watch ---------------------------------------------------------------------------------------------------
def fetch(lat: float, lon: float, nm: int) -> tuple[list, str]:
    """Every aircraft within `nm` nautical miles, and which service answered. Raises when none does. The position
    sent is rounded to two decimals (about a kilometre): nobody else needs your address."""
    err = ""
    for name, url, key in SOURCES:
        try:
            r = HTTP.get(url.format(lat=round(lat, 2), lon=round(lon, 2), nm=nm))
            if r.status_code == 200:
                return list((r.json() or {}).get(key) or []), name
            err = f"{name} http {r.status_code}"
        except Exception as e:  # noqa
            err = f"{name} {type(e).__name__}"
    raise RuntimeError(err or "no source answered")


def awake(st: dict, now: datetime | None = None) -> bool:
    h0, h1 = (st.get("hours") or [0, 24])[:2]
    h = (now or datetime.now()).hour
    return (h0 <= h < h1) if h0 <= h1 else (h >= h0 or h < h1)


_sky: dict = {"at": 0.0, "range_km": 0.0, "planes": []}


def _keep_sky(aircraft: list, lat0: float, lon0: float) -> None:
    """The last look, RELATIVE to you only (km east/north, rounded) for the radar page (static/jets.html). No
    latitude/longitude leaves this module, so a screen recording never reveals the location."""
    planes = []
    for ac in aircraft:
        a = assess(ac, lat0, lon0)
        if not a:
            continue
        ang = math.radians(a["from"])
        name = jet_name(ac)
        planes.append({"x": round(a["now_km"] * math.sin(ang), 1), "y": round(a["now_km"] * math.cos(ang), 1),
                       "trk": a["track"], "alt": round(a["alt_ft"] / 100) * 100, "jet": bool(name), "name": name or "",
                       "t_min": None if a["past"] else round(a["t_min"], 1), "d_km": round(a["d_km"], 1),
                       "elev": round(a["elev"])})
    _sky.update(at=time.time(), range_km=round(QUERY_NM.get(str(load().get("mode")), 25) * 1.852, 1), planes=planes)


def sky() -> dict:
    return {**_sky, "age_s": round(time.time() - _sky["at"], 1) if _sky["at"] else None, "alerts": _last["alerts"]}


def tick(send=notify) -> int:
    """One look at the sky. Returns how many alerts went out."""
    st = load()
    at = where(st)
    if not st.get("enabled") or at is None or not awake(st):
        return 0
    aircraft, src = fetch(at[0], at[1], QUERY_NM.get(str(st.get("mode")), 25))
    _last.update(at=time.time(), ok=True, source=src, aircraft=len(aircraft), jets=sum(1 for ac in aircraft if jet_name(ac)), error="")
    _keep_sky(aircraft, at[0], at[1])
    hits = evaluate(aircraft, at[0], at[1], st)
    for hit in hits:
        send(hit)
    return len(hits)


PC_HOME_EVERY = 6 * 3600
_PS_WHERE = ("Add-Type -AssemblyName System.Device; $w = New-Object System.Device.Location.GeoCoordinateWatcher("
             "[System.Device.Location.GeoPositionAccuracy]::High); $null = $w.TryStart($false, [TimeSpan]::FromSeconds(8)); "
             "$t = Get-Date; while ($w.Status -ne 'Ready' -and ((Get-Date) - $t).TotalSeconds -lt 12) { Start-Sleep -Milliseconds 300 }; "
             "$c = $w.Position.Location; if ($w.Status -eq 'Ready' -and -not $c.IsUnknown) { '{0},{1},{2}' -f $c.Latitude, "
             "$c.Longitude, $c.HorizontalAccuracy }; $w.Stop()")


def pc_location() -> tuple[float, float, float] | None:
    """(lat, lon, accuracy in metres) from Windows' own location service on this PC, or None. Nothing is switched
    on to get it: if location is off for this account, it simply is not known."""
    import subprocess
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_WHERE], capture_output=True,
                           text=True, timeout=30, creationflags=0x08000000)       # CREATE_NO_WINDOW
        lat, lon, acc = (float(x) for x in r.stdout.strip().splitlines()[-1].split(",")[:3])
        return (lat, lon, acc) if (lat or lon) and acc < 5000 else None
    except Exception:  # noqa
        return None


def refresh_pc_home() -> str:
    """Home follows the PC - it travels with you - unless you have pinned a home yourself on
    Telegram. Moves home only when the PC is more than 2 km from where home was. Returns what happened."""
    got = pc_location()
    if got is not None:
        save(pc={"lat": got[0], "lon": got[1], "at": time.time()})
    home = load().get("home") or {}
    if home.get("from") == "telegram":
        return "kept: you pinned home yourself"
    if got is None:
        return "kept: Windows gave no location"
    lat, lon, acc = got
    if home.get("lat") is not None:
        dx = math.radians(lon - home["lon"]) * 6371 * math.cos(math.radians(lat))
        if math.hypot(dx, math.radians(lat - home["lat"]) * 6371) < 2.0:
            return "kept: the PC has not moved"
    save(home={"lat": lat, "lon": lon, "at": time.time(), "from": "pc", "accuracy_m": round(acc)})
    try:
        db.event("info", "jetwatch", f"home is now where the PC is ({lat:.2f}, {lon:.2f}, within {acc:.0f} m)")
    except Exception:  # noqa
        pass
    return "moved"


def start_daemon() -> None:
    def _loop():
        time.sleep(25)                                       # let the app settle
        fails, asked = 0, 0.0
        while True:
            if time.time() - asked > PC_HOME_EVERY:
                asked = time.time()
                try:
                    refresh_pc_home()
                except Exception:  # noqa
                    pass
            try:
                tick()
                fails = 0
            except Exception as e:  # noqa
                fails += 1
                _last.update(ok=False, error=str(e)[:120])
                if fails in (3, 40):                         # say so once it is clearly not a blip, and once more later
                    try:
                        db.event("warn", "jetwatch", f"cannot read the sky: {str(e)[:100]} ({fails} in a row)")
                    except Exception:  # noqa
                        pass
            time.sleep(POLL_SECS if fails < 5 else 60)
    threading.Thread(target=_loop, daemon=True, name="jetwatch").start()


# ---- what you can say to it ---------------------------------------------------------------------------------------
_CMD = re.compile(r"^\s*/jets?(?:@\w+)?(?:\s+(.*?))?\s*$", re.I | re.S)


def status() -> str:
    st, at = load(), where()
    h = st.get("hours") or [0, 24]
    if at is None:
        place = "I don't know where you are yet. Send me a location pin (the paperclip, then Location) and that becomes home."
    else:
        place = (f"Watching {'YOU (live location)' if at[2] == 'live' else 'home'}: "
                 f"https://maps.google.com/?q={at[0]:.5f},{at[1]:.5f}")
    age = time.time() - _last["at"]
    if not st.get("enabled"):
        sky = "Not looking (alerts are off)."
    elif not awake(st):
        sky = f"Asleep until {h[0]:02d}:00."
    elif _last["ok"] and age < 120:
        sky = (f"Last look {age:.0f} s ago via {_last['source']}: {_last['aircraft']} aircraft within "
               f"{QUERY_NM.get(str(st.get('mode')), 25)} nautical miles, {_last['jets']} of them business jets.")
    else:
        sky = "No good look at the sky yet" + (f" ({_last['error']})." if _last["error"] else ".")
    what = ("any height" if st.get("mode") == "all" else f"below {int(st.get('ceiling_ft') or 0):,} ft")
    wx = _wx.get("sky")
    clouds = (("only when you could see them (clouds checked" + (f" - now {sky_words(wx)} at {wx['station']}" if wx else "")
               + ")") if st.get("clouds", True) else "clouds NOT checked")
    return (f"Jet alerts are {'ON' if st.get('enabled') else 'OFF'} - private jets {what}, {int(st.get('lead_min') or 4)} min "
            f"ahead, {clouds}, between {h[0]:02d}:00 and {h[1]:02d}:00.\n"
            f"Every Bombardier (Challenger, Global) and Gulfstream G500 and up: always told, clouds or not, up to "
            f"{int(st.get('always_lead_min') or 10)} min ahead and {st.get('always_km') or 15:.0f} km off.\n{place}\n{sky}\n"
            f"Alerts sent since I started: {_last['alerts']}; not told because of cloud: {_last.get('hidden', 0)}.\n"
            "/jets on | off | all | low | clouds on | clouds off | hours 7 22 | home | test")


def command(text: str) -> str | None:
    """Answer a /jets message, or None if this is not one."""
    m = _CMD.match(text or "")
    if not m:
        return None
    arg = (m.group(1) or "").strip().lower()
    if arg in ("on", "start"):
        save(enabled=True)
    elif arg in ("off", "stop"):
        save(enabled=False)
    elif arg in ("all", "high", "any"):
        save(mode="all")
    elif arg in ("low", "normal"):
        save(mode="low")
    elif arg == "home":
        save(live=None)
    elif arg in ("clouds on", "cloud on", "clouds"):
        save(clouds=True)
    elif arg in ("clouds off", "cloud off"):
        save(clouds=False)
    elif arg.startswith("hours"):
        n = [int(x) for x in re.findall(r"\d+", arg)]
        if len(n) != 2 or not (0 <= n[0] <= 23 and 1 <= n[1] <= 24):
            return "Say it like: /jets hours 7 22 (from 07:00 to 22:00). /jets hours 0 24 is all day and night."
        save(hours=n)
    elif arg == "test":
        return test_alert()
    elif arg:
        return ("I know: /jets, /jets on, /jets off, /jets all, /jets low, /jets clouds on, /jets clouds off, "
                "/jets hours 7 22, /jets home, /jets test")
    return status()


def test_alert() -> str:
    """Send one sample alert built from the nearest real business jet in the air right now, so you can see exactly
    what a real one will look like. Marked as a test."""
    at = where()
    if at is None:
        return "Send me a location pin first, so I know where 'over you' is."
    try:
        aircraft, _ = fetch(at[0], at[1], 250)
    except Exception as e:  # noqa
        return f"I couldn't read the sky just now ({str(e)[:80]}). Try again in a minute."
    hits = []
    for ac in aircraft:
        a = assess(ac, at[0], at[1]) if jet_name(ac) else None
        if a:
            hits.append({"ac": ac, "a": a, "name": jet_name(ac)})
    if not hits:
        return f"No business jets in the air within 250 nautical miles right now ({len(aircraft)} other aircraft)."
    hit = min(hits, key=lambda h: h["a"]["now_km"])
    telegram_bot = tg
    text, url = describe(hit, test=True)
    telegram_bot.send_link(text + f"\n(It is {hit['a']['now_km']:.0f} km from you right now.)", "Track it live", url)
    return f"Sent. {len(hits)} business jets are in the air within 250 nautical miles of you right now."


if __name__ == "__main__":
    import argparse
    import sys
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # alerts carry emoji; Windows consoles default to cp1252
    ap = argparse.ArgumentParser(description="Watch the sky over a spot and alert on private jets.")
    ap.add_argument("--home", nargs=2, type=float, metavar=("LAT", "LON"), help="set home (otherwise kept from last time)")
    ap.add_argument("--status", action="store_true", help="print the settings and exit")
    ap.add_argument("--test", action="store_true", help="send one sample alert built from the nearest real jet")
    a = ap.parse_args()
    if a.home:
        save(home={"lat": a.home[0], "lon": a.home[1], "at": time.time(), "from": "cli"})
    if a.test:
        print(test_alert())
    elif a.status:
        print(status())
    else:
        print(status(), flush=True)
        while True:
            try:
                n = tick()
                if n:
                    print(f"{n} alert(s) sent", flush=True)
            except Exception as e:  # noqa
                print("cannot read the sky:", str(e)[:120], flush=True)
            time.sleep(POLL_SECS)

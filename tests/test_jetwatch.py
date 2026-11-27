"""jetwatch: which aircraft count, when one is 'coming over you', where
'you' are, and what you are told. No network: the sky is a list handed in."""
import time
from datetime import datetime

import pytest

import jetwatch as j

HOME = (43.64, -79.39)
KM_LAT = 1 / 111.19                      # degrees of latitude in a kilometre
KM_LON = 1 / (111.19 * 0.7237)           # degrees of longitude in a kilometre at 43.64 N


def plane(east_km=0.0, north_km=0.0, alt=3000, gs=240, track=90, t="GLF6", hexid="c0ffee", **kw):
    return {"hex": hexid, "t": t, "r": "C-GJET", "flight": "CGJET   ", "lat": HOME[0] + north_km * KM_LAT,
            "lon": HOME[1] + east_km * KM_LON, "alt_baro": alt, "gs": gs, "track": track, "baro_rate": 0, "seen_pos": 0, **kw}


@pytest.fixture
def jw(tmp_path, monkeypatch):
    monkeypatch.setattr(j, "STATE", tmp_path / "jetwatch.json")
    monkeypatch.setattr(j, "owner", lambda hexid: "")
    monkeypatch.setattr(j, "weather", lambda lat, lon: None)      # no network: the sky is unknown unless a test says
    j._alerted.clear()
    return j


def test_only_business_jet_types_count():
    assert j.jet_name({"t": "GLF6"}) == "Gulfstream G650" and j.jet_name({"t": "c68a"}) == "Cessna Citation Latitude"
    for not_one in ("B738", "A320", "C172", "PC12", "DH8D", "", None):
        assert j.jet_name({"t": not_one}) is None
    assert j.jet_name({}) is None                      # no type on record (a privacy address): cannot be called a jet


def test_a_jet_flying_straight_at_him_is_timed_and_placed():
    a = j.assess(plane(east_km=-20, track=90, gs=240, alt=3000), *HOME)        # 20 km west, flying east
    assert a["t_min"] == pytest.approx(20 / (240 * 1.852 / 60), abs=0.05)       # 2.7 minutes
    assert a["d_km"] < 0.2 and a["elev"] > 75 and not a["past"]
    assert j.compass(a["from"]) == "west"


def test_a_jet_passing_to_one_side_gets_its_distance_and_angle():
    a = j.assess(plane(east_km=-20, north_km=5, track=90, alt=10000), *HOME)   # will pass 5 km north, 3 km up
    assert a["d_km"] == pytest.approx(5, abs=0.15) and j.compass(a["side"]) == "north"
    assert a["elev"] == pytest.approx(31.4, abs=1.5)


def test_one_going_away_or_on_the_ground_or_without_a_position():
    away = j.assess(plane(east_km=10, track=90), *HOME)                         # already east of you, still going east
    assert away["past"] and away["t_min"] == 0 and away["d_km"] == pytest.approx(10, abs=0.2)
    assert j.assess({**plane(), "alt_baro": "ground"}, *HOME) is None
    assert j.assess({"hex": "abc123", "t": "GLF6"}, *HOME) is None


def test_a_descending_jet_is_judged_at_the_height_it_will_have_then_and_an_old_position_is_brought_forward():
    a = j.assess(plane(east_km=-30, alt=9000, gs=240, baro_rate=-1500), *HOME)  # 4 min out, down 1,500 ft a minute
    # projected at most RATE_HORIZON_MIN ahead (a descent levels off / lands; it does not go on for 7 minutes)
    assert a["alt_then_ft"] == pytest.approx(9000 - 1500 * j.RATE_HORIZON_MIN, abs=5)
    old = j.assess(plane(east_km=-20, seen_pos=30), *HOME)                      # the fix is 30 s old: it is 3.7 km closer now
    assert old["now_km"] == pytest.approx(20 - 240 * 1.852 / 60 / 2, abs=0.1)


def test_what_is_worth_going_outside_for(jw):
    st = jw.load()
    overhead = jw.assess(plane(east_km=-20), *HOME)                             # 2.7 min, straight over, 3,000 ft
    assert jw.worth_it(overhead, st)
    assert not jw.worth_it(jw.assess(plane(east_km=-45), *HOME), st)            # 6 min away: not yet
    assert not jw.worth_it(jw.assess(plane(east_km=-20, north_km=12), *HOME), st)   # low, but 12 km off to the side
    assert jw.worth_it(jw.assess(plane(east_km=-20, north_km=2.5, alt=1500), *HOME), st)   # low and close: yes
    high = jw.assess(plane(east_km=-25, alt=41000, gs=450), *HOME)              # a cruising jet right overhead
    assert not jw.worth_it(high, st) and jw.worth_it(high, {**st, "mode": "all"})


def test_he_is_told_once_per_pass_and_only_about_jets(jw):
    st, seen = jw.load(), {}
    sky = [plane(east_km=-20), plane(east_km=-20, t="B738", hexid="aaaaaa"), plane(east_km=-20, t=None, hexid="bbbbbb")]
    first = jw.evaluate(sky, *HOME, st, now=1000.0, seen=seen)
    assert [h["ac"]["hex"] for h in first] == ["c0ffee"] and first[0]["name"] == "Gulfstream G650"
    assert jw.evaluate(sky, *HOME, st, now=1015.0, seen=seen) == []            # the next look: already told
    assert jw.evaluate(sky, *HOME, st, now=1000.0 + 29 * 60, seen=seen) == []  # still the same pass
    assert len(jw.evaluate(sky, *HOME, st, now=1000.0 + 31 * 60, seen=seen)) == 1   # it came back half an hour later


def test_where_he_is_live_while_sharing_then_home(jw):
    assert jw.where() is None
    jw.save(home={"lat": 43.64, "lon": -79.39})
    assert jw.where()[2] == "home"
    jw.save(live={"lat": 45.42, "lon": -75.70, "until": time.time() + 600})
    assert jw.where() == (45.42, -75.70, "live")
    assert jw.where(now=time.time() + 601)[2] == "home"                         # the share ran out


def test_telegram_pins_and_live_shares(jw):
    r = jw.on_location({"latitude": 43.64, "longitude": -79.39})
    assert "home" in r and jw.load()["home"]["from"] == "telegram" and jw.where()[2] == "home"
    r = jw.on_location({"latitude": 43.70, "longitude": -79.40, "live_period": 3600}, date=time.time())
    assert r.startswith("Following you") and jw.where()[:2] == (43.70, -79.40)
    assert jw.on_location({"latitude": 43.71, "longitude": -79.41, "live_period": 3600}, edited=True, date=time.time()) is None
    assert jw.where()[:2] == (43.71, -79.41)                                    # the update was taken in, silently
    r = jw.on_location({"latitude": 43.71, "longitude": -79.41}, edited=True)   # you stopped sharing
    assert "back to watching home" in r and jw.where()[2] == "home" and jw.load()["home"]["lat"] == 43.64
    r = jw.on_location({"latitude": 43.70, "longitude": -79.40, "live_period": 0x7FFFFFFF}, date=time.time())
    assert "until you stop sharing" in r
    assert jw.on_location({"latitude": "x"}) is None


def test_the_jets_commands(jw):
    assert jw.command("what's the weather") is None and jw.command("/jetsam") is None
    assert "ON" in jw.command("/jets") and "Send me a location pin" in jw.command("/jets")
    assert "OFF" in jw.command("/jets off") and jw.load()["enabled"] is False
    assert "ON" in jw.command("/jets on") and jw.load()["enabled"] is True
    assert "any height" in jw.command("/jets all") and "below 18,000 ft" in jw.command("/jets low")
    assert "06:00 and 23:00" in jw.command("/jets hours 6 23") and jw.load()["hours"] == [6, 23]
    assert "Say it like" in jw.command("/jets hours banana") and jw.load()["hours"] == [6, 23]
    jw.save(home={"lat": 1.0, "lon": 2.0}, live={"lat": 3.0, "lon": 4.0, "until": time.time() + 99})
    jw.command("/jets home")
    assert jw.where()[2] == "home"
    assert jw.command("/jets dance").startswith("I know:")


def test_asleep_outside_his_hours(jw):
    st = {"hours": [7, 22]}
    assert jw.awake(st, datetime(2026, 10, 9, 7, 0)) and jw.awake(st, datetime(2026, 10, 9, 21, 59))
    assert not jw.awake(st, datetime(2026, 10, 9, 22, 0)) and not jw.awake(st, datetime(2026, 10, 9, 3, 0))
    late = {"hours": [20, 2]}                                                   # a window that runs past midnight
    assert jw.awake(late, datetime(2026, 10, 9, 23, 0)) and jw.awake(late, datetime(2026, 10, 9, 1, 0))
    assert not jw.awake(late, datetime(2026, 10, 9, 12, 0))


def test_what_the_alert_says(jw, monkeypatch):
    monkeypatch.setattr(jw, "owner", lambda hexid: "Maple Leaf Air Ltd")
    now = datetime(2026, 10, 9, 14, 0, 0).timestamp()
    hit = jw.evaluate([plane(east_km=-20, north_km=2.5, alt=6000, baro_rate=-800, flight="EJA512  ", r="N512QS", t="C68A")],
                      *HOME, jw.load(), seen={})[0]
    text, url = jw.describe(hit, now=now)
    lines = text.splitlines()
    assert lines[0].endswith("Private jet overhead in about 3 min") and "BIG" not in lines[0]
    assert lines[1] == "Cessna Citation Latitude · N512QS · NetJets"
    assert "6,000 ft, descending, 240 kt - coming from the west" in lines[2]
    assert lines[3].startswith("Closest at 14:02: 2.5 km to your north, about ")
    assert lines[4] == "Sky: couldn't check the clouds"
    assert lines[5] == "Registered to: Maple Leaf Air Ltd" and url == "https://globe.adsb.fi/?icao=c0ffee"
    over = jw.evaluate([plane(east_km=1.5, track=90, alt=4000)], *HOME, jw.load(), seen={})[0]    # just went over
    assert "overhead NOW" in jw.describe(over, now=now)[0]


def test_the_sky_is_asked_politely_and_falls_back(jw, monkeypatch):
    asked = []

    class R:
        def __init__(self, code, body):
            self.status_code, self._b = code, body

        def json(self):
            return self._b

    def get(url, **kw):
        asked.append(url)
        return R(503, {}) if "adsb.fi" in url else R(200, {"ac": [plane()]})
    monkeypatch.setattr(jw.HTTP, "get", get)
    aircraft, src = jw.fetch(43.641234, -79.388765, 25)
    assert src == "adsb.lol" and len(aircraft) == 1                             # the first service was down
    assert "43.64/" in asked[0] and "-79.39" in asked[0] and "641234" not in "".join(asked)   # only a rounded place leaves
    monkeypatch.setattr(jw.HTTP, "get", lambda url, **kw: R(500, {}))
    with pytest.raises(RuntimeError):
        jw.fetch(43.64, -79.39, 25)


def test_a_look_at_the_sky_only_happens_when_it_should(jw, monkeypatch):
    looks, sent = [], []
    monkeypatch.setattr(jw, "fetch", lambda lat, lon, nm: (looks.append(nm), ([plane(east_km=-20)], "test"))[1])
    monkeypatch.setattr(jw, "awake", lambda st, now=None: True)
    assert jw.tick(sent.append) == 0 and not looks                              # no place known: nothing is asked
    jw.save(home={"lat": HOME[0], "lon": HOME[1]}, enabled=False)
    assert jw.tick(sent.append) == 0 and not looks                              # switched off
    jw.save(enabled=True)
    assert jw.tick(sent.append) == 1 and looks == [25] and sent[0]["name"] == "Gulfstream G650"
    assert jw.tick(sent.append) == 0 and looks == [25, 25]                      # same jet, next look: not again
    monkeypatch.setattr(jw, "awake", lambda st, now=None: False)
    j._alerted.clear()
    assert jw.tick(sent.append) == 0 and looks == [25, 25]                      # outside your hours: not even asked
    jw.save(mode="all")
    monkeypatch.setattr(jw, "awake", lambda st, now=None: True)
    jw.tick(sent.append)
    assert looks[-1] == 40                                                      # any-height mode looks further out


def test_home_follows_the_pc_unless_he_pinned_it(jw, monkeypatch):
    monkeypatch.setattr(jw, "pc_location", lambda: (43.64, -79.39, 96.0))
    assert jw.refresh_pc_home() == "moved" and jw.load()["home"]["from"] == "pc"
    assert jw.refresh_pc_home().startswith("kept: the PC has not moved")
    monkeypatch.setattr(jw, "pc_location", lambda: (45.42, -75.70, 80.0))       # the laptop travelled
    assert jw.refresh_pc_home() == "moved" and jw.load()["home"]["lat"] == 45.42
    jw.on_location({"latitude": 43.5, "longitude": -79.5})                      # you pin a home yourself
    assert jw.refresh_pc_home().startswith("kept: you pinned") and jw.load()["home"]["lat"] == 43.5
    jw.save(home=None)
    monkeypatch.setattr(jw, "pc_location", lambda: None)
    assert jw.refresh_pc_home().startswith("kept: Windows gave no location") and jw.where() is None


# ---- clouds, and the big ones -------------------------------------------------------------------------
NOW = 1_792_083_600.0


def metar(icao, km_north, clouds, visib="10+", age_min=10, elev=170):
    return {"icaoId": icao, "lat": HOME[0] + km_north * KM_LAT, "lon": HOME[1], "elev": elev, "clouds": clouds,
            "visib": visib, "obsTime": NOW - age_min * 60}


def test_the_nearest_fresh_airport_report_is_the_sky():
    reports = [metar("CYYZ", 25, [{"cover": "OVC", "base": 2300}]),
               metar("CXTO", 3, None),                                   # reports no sky: skipped
               metar("CYKZ", 12, [{"cover": "SCT", "base": 4000}, {"cover": "BKN", "base": 9000}], visib=6),
               metar("CYOO", 2, [{"cover": "OVC", "base": 500}], age_min=200)]   # nearest, but 3 h old: skipped
    sky = j.parse_sky(reports, *HOME, now=NOW)
    assert sky["station"] == "CYKZ" and sky["km"] == pytest.approx(12, abs=0.2) and sky["vis_km"] == pytest.approx(9.7, abs=0.1)
    assert sky["layers"] == [("SCT", pytest.approx(4558, abs=1)), ("BKN", pytest.approx(9558, abs=1))]   # bases above the sea
    assert j.parse_sky([metar("CYYZ", 5, [])], *HOME, now=NOW)["layers"] == []                          # CLR
    assert j.parse_sky([], *HOME, now=NOW) is None and j.parse_sky([metar("X", 1, None)], *HOME, now=NOW) is None


def test_a_cessna_he_could_not_see_is_not_told_and_one_he_could_see_is(jw):
    over_cloud = {"station": "CYYZ", "km": 20, "age_min": 5, "layers": [("OVC", 2858.0)], "vis_km": 16.0}
    clear = {"station": "CYYZ", "km": 20, "age_min": 5, "layers": [], "vis_km": 16.0}
    gaps = {"station": "CYYZ", "km": 20, "age_min": 5, "layers": [("SCT", 2000.0), ("FEW", 8000.0)], "vis_km": 16.0}
    hazy = {"station": "CYYZ", "km": 20, "age_min": 5, "layers": [], "vis_km": 1.0}
    cessna = [plane(east_km=-20, alt=6000, t="C56X", hexid="ce5501")]
    st = jw.load()
    assert jw.evaluate(cessna, *HOME, st, seen={}, sky_fn=lambda *_: over_cloud) == [], "above an overcast at 2,900 ft"
    for sky in (clear, gaps):
        hits = jw.evaluate(cessna, *HOME, st, seen={}, sky_fn=lambda *_: sky)
        assert len(hits) == 1 and "you should see it" in jw.describe(hits[0])[0]
    assert jw.evaluate(cessna, *HOME, st, seen={}, sky_fn=lambda *_: hazy) == [], "6,000 ft up (1.8 km) is further than 1 km of fog"
    low = [plane(east_km=-20, alt=1500, t="C56X", hexid="ce5502")]
    assert len(jw.evaluate(low, *HOME, st, seen={}, sky_fn=lambda *_: over_cloud)) == 1, "BELOW the cloud: you can see it"
    assert len(jw.evaluate(cessna, *HOME, {**st, "clouds": False}, seen={}, sky_fn=lambda *_: over_cloud)) == 1
    unknown = jw.evaluate(cessna, *HOME, st, seen={}, sky_fn=lambda *_: None)
    assert len(unknown) == 1 and "couldn't check the clouds" in jw.describe(unknown[0])[0], "no report: told anyway"


def test_the_big_ones_are_told_whatever_the_clouds_or_the_height(jw):
    over_cloud = {"station": "CYYZ", "km": 20, "age_min": 5, "layers": [("OVC", 2858.0)], "vis_km": 16.0}
    st = jw.load()
    for t in ("GL7T", "GLEX", "GL5T", "CL35", "CL30", "CL60", "GA5C", "GLF5", "GA6C", "GLF6", "GA7C", "GA8C"):
        hits = jw.evaluate([plane(east_km=-50, north_km=5, alt=39000, gs=450, t=t, hexid="b19" + t.lower())], *HOME, st,
                           seen={}, sky_fn=lambda *_: over_cloud)
        assert len(hits) == 1 and hits[0]["big"], t                           # 3.6 min out, 5 km off, at 39,000 ft, above cloud
        text = jw.describe(hits[0])[0]
        assert "BIG private jet" in text.splitlines()[0] and "telling you because it's a big one" in text, t
    for t in ("GLF4", "G280", "C68A", "LJ75", "E55P"):                         # not on your list: the normal rules
        assert jw.evaluate([plane(east_km=-50, north_km=5, alt=39000, gs=450, t=t, hexid="5a1" + t.lower())], *HOME, st,
                           seen={}, sky_fn=lambda *_: None) == [], t
    far = jw.evaluate([plane(east_km=-50, north_km=25, alt=39000, gs=450, t="GL7T", hexid="faaaa1")], *HOME, st, seen={})
    assert far == [], "a big one passing 25 km away is not over you"
    early = jw.evaluate([plane(east_km=-75, alt=20000, gs=450, t="GL7T", hexid="faaaa2")], *HOME, st, seen={})
    assert len(early) == 1 and 4 < early[0]["a"]["t_min"] < 6, "told up to 6 minutes ahead, not 4"
    late = jw.evaluate([plane(east_km=-110, alt=20000, gs=450, t="GL7T", hexid="faaaa3")], *HOME, st, seen={})
    assert late == [], "8 minutes out is too early to go outside"


def test_the_jets_commands_for_clouds(jw):
    assert "clouds NOT checked" in jw.command("/jets clouds off") and jw.load()["clouds"] is False
    assert "only when you could see them" in jw.command("/jets clouds on") and jw.load()["clouds"] is True
    assert "Every Bombardier (Challenger, Global) and Gulfstream G500 and up" in jw.command("/jets")



def test_the_two_challengers_of_low_angle_are_not_told(jw):
    """Two far-off, low-angle passes. Both matched the first big-one rule
    (15 km, 10 min, any height) and both would have sat 1-2 degrees above your horizon."""
    over_cloud = {"station": "CYYZ", "km": 23, "age_min": 5, "layers": [("OVC", 3761.0)], "vis_km": 16.0}
    st = jw.load()
    # Challenger 300: 4,225 ft, descending to land, from the south-west, passing 3.5 km to your south-east in 7 min
    cl30 = plane(east_km=-36.5, north_km=-38, alt=4225, gs=223, track=45, t="CL30", hexid="a1b2c3", baro_rate=-900)
    # Challenger 350: 10,700 ft, descending, from the south, passing 8.5 km to your west in 5 min
    cl35 = plane(east_km=-8.5, north_km=-43.9, alt=10700, gs=284, track=0, t="CL35", hexid="a1b2c4", baro_rate=-1500)
    assert jw.evaluate([cl30, cl35], *HOME, st, seen={}, sky_fn=lambda *_: over_cloud) == []
    for ac in (cl30, cl35):
        a = jw.assess(ac, *HOME)
        assert not jw.worth_it_big(a, st), (ac["t"], round(a["d_km"], 1), round(a["elev"], 1), round(a["t_min"], 1))
    # the same Challenger 300 coming straight over you, 3,000 ft up, in 3 minutes: told (a big one, clouds or not)
    over = plane(east_km=-20, alt=3000, gs=223, track=90, t="CL30", hexid="a1b2c5")
    assert len(jw.evaluate([over], *HOME, st, seen={}, sky_fn=lambda *_: over_cloud)) == 1


def test_a_low_jet_near_but_on_the_horizon_is_not_worth_it(jw):
    st = jw.load()
    roofline = jw.assess(plane(east_km=-20, north_km=2.8, alt=400, t="C56X"), *HOME)    # 2.8 km off, 400 ft up = 2.5 degrees
    assert roofline["elev"] < 5 and not jw.worth_it(roofline, st)
    close_low = jw.assess(plane(east_km=-20, north_km=1.0, alt=1500, t="C56X"), *HOME)  # 1 km off, 1,500 ft = 24 degrees
    assert jw.worth_it(close_low, st)

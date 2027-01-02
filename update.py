"""Daily date check for the show schedule. Standard library only.

Shows with a date ("dated" in data.json), from AniList and TVmaze:
  - if a database moves an episode, the date on the page moves too
  - once a show is running, its next episode is added
With the secret TMDB_KEY also:
  - a show without a date gets one when TMDB and a second database list the same day
    (a day in the show's own list "skip" is never used)
  - a movie that waits for streaming (window "N/A", field "movie") changes once it can be streamed in Germany
Everything else is left alone.
"python3 update.py --report" changes nothing and only prints.
"""
import datetime as dt, json, os, re, sys, time, unicodedata, urllib.error, urllib.parse, urllib.request
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo("Europe/Berlin")
UA = {"User-Agent": "show-schedule (https://github.com/gmn3e/show-schedule)", "Accept": "application/json", "Content-Type": "application/json"}
NEAR = 14        # a database entry counts as the same release only this many days from our date
MAX_MOVE = 120   # a larger jump is reported, not applied
MAX_SHOWS = 6    # more changed shows than this in one run looks like a fault: nothing is saved
QUERY = """query($s:String){Page(perPage:15){media(search:$s,type:ANIME,status_in:[NOT_YET_RELEASED,RELEASING]){
id title{romaji english} startDate{year month day} airingSchedule(notYetAired:true,perPage:25){nodes{episode airingAt}}}}}"""

def call(url, body=None):
    for wait in (3, 20, 60):
        try:
            data = json.dumps(body).encode() if body else None
            with urllib.request.urlopen(urllib.request.Request(url, data, UA), timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
        except (OSError, ValueError):
            pass
        time.sleep(wait)
    raise RuntimeError("no answer from " + urllib.parse.urlparse(url).netloc)

day = dt.date.fromisoformat
def plain(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower().replace("'", "")
    return re.sub(r"[^a-z0-9]+", " ", s).strip()

def number(label):
    """(season or None, first episode, last episode); None if the label names no episode."""
    s = re.search(r"(?:Season|Book) (\d+)", label)
    s = int(s[1]) if s else None
    if "part" in label.lower():
        return None
    m = re.search(r"[Ee]pisodes? (\d+)(?:[–-](\d+))?", label)
    if m:
        return s, int(m[1]), int(m[2] or m[1])
    return (s, 1, 1) if "premiere" in label.lower() else None

def anilist(show, first, src):
    """{(None, episode): Berlin date of the Japanese broadcast}"""
    got = call("https://graphql.anilist.co", {"query": QUERY, "variables": {"s": show["title"]}})
    best = None
    for m in ((got or {}).get("data") or {}).get("Page", {}).get("media", []):
        eps = {(None, n["episode"]): dt.datetime.fromtimestamp(n["airingAt"], BERLIN).date() for n in m["airingSchedule"]["nodes"]}
        d = m["startDate"]
        if not eps and all(d.values()):
            eps = {(None, 1): dt.date(d["year"], d["month"], d["day"])}
        # Aired episodes leave the list, so later ones are compared by the weekly rhythm.
        gap = min((abs((v - w).days - 7 * (k[1] - j[1])) for k, v in eps.items() for j, w in first.items()), default=999)
        if eps and src == f"anilist:{m['id']}":
            gap = -1
        if gap <= NEAR and (best is None or gap < best[0]):
            best = gap, f"anilist:{m['id']}", eps
    return best and best[1:]

def tvmaze(show, first, src):
    """{(season, episode): air date}"""
    got = call("https://api.tvmaze.com/singlesearch/shows?embed=episodes&q=" + urllib.parse.quote(show["title"]))
    if not got or not (plain(got["name"]).startswith(plain(show["title"])) or plain(show["title"]).startswith(plain(got["name"]))):
        return None
    eps = {(e["season"], e["number"]): day(e["airdate"]) for e in got["_embedded"]["episodes"] if e.get("airdate") and e.get("number")}
    if src != f"tvmaze:{got['id']}" and min((abs((eps[k] - v).days) for k, v in first.items() if k in eps), default=999) > NEAR:
        return None
    return f"tvmaze:{got['id']}", eps

ANIME = ("Crunchyroll",)
def check(show, seen, today, notes):
    """Changes show["dates"] in place. Returns what the database says now, to compare with next time."""
    rows = [(number(x["label"]), x) for x in show["dates"]]
    rows = [(n, x) for n, x in rows if n]
    if not rows:
        return seen
    on_ani = show.get("where", "").startswith(ANIME)
    key = lambda n: (None, n[1]) if on_ani else (n[0] or 1, n[1])
    known = {key(n): day(x["date"]) for n, x in rows}
    old = {tuple(e[0]): (day(e[1]), e[2]) for e in seen.get("eps", [])}
    got = (anilist if on_ani else tvmaze)(show, {**known, **{k: v[0] for k, v in old.items() if k in known}}, seen.get("src"))
    if not got:
        notes.append(f"{show['title']}: not found, dates kept")
        return seen
    src, eps = got
    if seen.get("src") != src:
        old = {}
    offs = [v[1] for v in old.values()] or [(known[k] - eps[k]).days for k in known if k in eps]
    usual = max(set(offs), key=offs.count) if offs else seen.get("off", 0) if seen.get("src") == src else 0
    keep = []
    for n, x in rows:
        k = key(n)
        if k not in eps:
            continue
        ours, new = day(x["date"]), eps[k]
        if k in old and new != old[k][0] and ours >= today:
            want = new + dt.timedelta(old[k][1])
            if want != ours:
                if want < today or abs((want - ours).days) > MAX_MOVE:
                    notes.append(f"{show['title']}, {x['label']}: database says {want}, kept {ours}")
                    keep.append([list(k), old[k][0].isoformat(), old[k][1]])
                    continue
                notes.append(f"{show['title']}, {x['label']}: moved from {ours} to {want}")
                x["date"] = want.isoformat()
                ours = want
        off = (ours - new).days
        if k not in old and abs(off) > 1:
            notes.append(f"{show['title']}, {x['label']}: page says {ours}, database says {new}; page kept")
        keep.append([list(k), new.isoformat(), off if abs(off) <= 1 else (old[k][1] if k in old else usual if abs(usual) <= 1 else 0)])
    # The next episode, once the show has started and nothing later is listed.
    n, x = max(rows, key=lambda r: (r[0][0] or 0, r[0][2]))
    done = "finale" in x["label"] or "finale" in show.get("next", "")
    if day(x["date"]) <= today and not done and abs(usual) <= 1:
        k = (key(n)[0], n[2] + 1)
        if k in eps and today <= (d := eps[k] + dt.timedelta(usual)) <= today + dt.timedelta(60):
            label = (f"{'Book' if 'Book' in x['label'] else 'Season'} {n[0]}, episode {k[1]}" if n[0] else f"Episode {k[1]}")
            show["dates"].append({"date": d.isoformat(), "label": label, "time": x["time"]})
            keep.append([list(k), eps[k].isoformat(), usual])
            notes.append(f"{show['title']}: added {label}, {d}")
    show["dates"].sort(key=lambda q: q["date"])
    coming = [q for q in show["dates"] if day(q["date"]) >= today]
    if coming:
        show["next"] = coming[0]["label"]
    return {"src": src, "off": usual if abs(usual) <= 1 else 0, "eps": keep}

# ---- With TMDB: first dates, and movies on streaming ----
SERVICES = {"Crunchyroll": "Crunchyroll", "Netflix": "Netflix", "Apple TV": "Apple TV", "Amazon Prime Video": "Prime Video", "Disney Plus": "Disney+",
            "HBO Max": "HBO Max", "Paramount Plus": "Paramount+", "Animation Digital Network": "ADN", "WOW": "WOW", "RTL+": "RTL+"}
OPEN = ", not confirmed yet"

def tmdb(path, **query):
    import covers
    try:
        return covers.tmdb(path, **query)
    except SystemExit as e:
        raise RuntimeError(str(e)) from None

def service(ref):
    """Where it can be streamed in Germany with a subscription or for free, or None. Renting and buying do not count."""
    de = tmdb(ref + "/watch/providers").get("results", {}).get("DE", {})
    names = [p["provider_name"] for k in ("flatrate", "free", "ads") for p in de.get(k, [])]
    for start, name in SERVICES.items():
        if any(n.startswith(start) for n in names):
            return name
    return names[0][:24] if names else None

def second(show, date, season, episode):
    """The name of another database that lists the same day, or None."""
    got = call("https://api.tvmaze.com/singlesearch/shows?embed=nextepisode&q=" + urllib.parse.quote(show["title"]))
    e = ((got or {}).get("_embedded") or {}).get("nextepisode")
    if e and plain(got["name"]) == plain(show["title"]) and e.get("airdate") == date.isoformat():
        return "TVmaze"
    got = call("https://graphql.anilist.co", {"query": QUERY, "variables": {"s": show["title"]}})
    for m in ((got or {}).get("data") or {}).get("Page", {}).get("media", []):
        d = m["startDate"]
        days = [dt.datetime.fromtimestamp(n["airingAt"], BERLIN).date() for n in m["airingSchedule"]["nodes"]]
        if all(d.values()):
            days.append(dt.date(d["year"], d["month"], d["day"]))
        if any(abs((x - date).days) <= 1 for x in days):
            return "AniList"
    return None

def first_date(show, ref, today, notes):
    text = show["next"].lower()
    if "movie" in text and ("season" not in text or text.index("movie") < text.index("season")):
        return   # the next thing is a movie: that is for the monthly check
    e = tmdb(ref).get("next_episode_to_air")
    if not e or not e.get("air_date") or not e["season_number"]:
        return
    date, season, n = day(e["air_date"]), e["season_number"], e["episode_number"]
    want = re.search(r"season (\d+)", text)
    if not today <= date <= today + dt.timedelta(730) or e["air_date"] in show.get("skip", []):
        return
    if want and int(want[1]) != season:
        notes.append(f"{show['title']}: TMDB lists season {season} on {date}, the page waits for season {want[1]}; page kept")
        return
    other = second(show, date, season, n)
    if not other:
        notes.append(f"{show['title']}: only TMDB lists {date}; page kept")
        return
    same = [x["episode_number"] for x in tmdb(f"{ref}/season/{season}")["episodes"] if x.get("air_date") == e["air_date"]]
    last = max(same + [n])
    label = f"Season {season}, episodes {n}–{last}" if last > n else f"Season {season} premiere" if n == 1 else f"Season {season}, episode {n}"
    where = service(ref) or "Service open"
    for k in ("window", "sort"):
        show.pop(k, None)
    show.update(status="dated", next=label, where=where + OPEN, dates=[{"date": e["air_date"], "label": label, "time": None}])
    notes.append(f"{show['title']}: {label} on {date}, listed by TMDB and {other}")

def movie(show, memory, today, notes):
    base = re.sub(r", on streaming$", "", show["next"])
    if show["status"] == "dated":   # in German cinemas: once that day is over, it waits for streaming
        if any(day(x["date"]) >= today for x in show["dates"]):
            return
        for k in ("dates", "where"):
            show.pop(k, None)
        show.update(status="window", window="N/A", sort="9999", next=base + ", on streaming")
        notes.append(f"{show['title']}: cinema date is over, now waiting for streaming")
    where = service(show["movie"])
    if where:
        for k in ("window", "sort"):
            show.pop(k, None)
        label = base + ", now streaming"
        show.update(status="dated", next=label, where=where, dates=[{"date": today.isoformat(), "label": label, "time": None}])
        notes.append(f"{show['title']}: can be streamed in Germany on {where}")
        return
    for c in tmdb(show["movie"] + "/release_dates")["results"]:
        for x in c["release_dates"] if c["iso_3166_1"] == "DE" else []:
            d = x["release_date"][:10]
            if x["type"] == 4 and memory.get(show["id"]) != d:   # may be to buy or rent only: a hint for the monthly check
                memory[show["id"]] = d
                notes.append(f"{show['title']}: TMDB lists a digital release in Germany on {d}")

def with_tmdb(data, new, today, notes):
    import covers
    refs, missing = new.setdefault("_tmdb", {}), []
    memory, changed = new.setdefault("_digital", {}), 0
    for show in data["shows"]:
        waits = show["status"] == "window" and show.get("window") == "N/A"
        cinema = show["status"] == "dated" and "cinema" in show.get("where", "")
        if show.get("every") or not (waits or cinema or show["status"] in ("window", "soon", "none")):   # "every": comes out all the time, nothing to look for
            continue
        before = json.dumps(show)
        try:
            if waits or cinema:
                if show.get("movie"):
                    movie(show, memory, today, notes)
            else:
                ref = show.get("tmdb") or refs.get(show["id"])
                if not ref:
                    try:
                        ref = covers.find(show)
                    except SystemExit as e:
                        raise RuntimeError(str(e)) from None
                    if ref:
                        refs[show["id"]] = ref
                        t = tmdb(ref)
                        notes.append(f"{show['title']}: is {ref} on TMDB ({t.get('name')}, {(t.get('first_air_date') or '')[:4]})")
                if ref:
                    first_date(show, ref, today, notes)
                else:
                    missing.append(show["id"])
        except (RuntimeError, KeyError, TypeError, ValueError) as e:
            show.clear()
            show.update(json.loads(before))
            notes.append(f"{show['title']}: TMDB check failed ({type(e).__name__}: {e}), page kept")
        changed += json.dumps(show) != before
        time.sleep(PAUSE / 10)
    new["_unmatched"] = missing
    return changed

def run(data, seen, today):
    notes, new, changed = [], dict(seen), 0
    for show in data["shows"]:
        if show["status"] != "dated" or not show.get("dates") or "cinema" in show.get("where", ""):
            continue
        before = json.dumps(show["dates"])
        try:
            new[show["id"]] = check(show, seen.get(show["id"], {}), today, notes)
        except (RuntimeError, KeyError, TypeError, ValueError) as e:
            show["dates"] = json.loads(before)
            notes.append(f"{show['title']}: check failed ({type(e).__name__}: {e}), dates kept")
        changed += json.dumps(show["dates"]) != before
        time.sleep(PAUSE)
    if os.environ.get("TMDB_KEY"):
        changed += with_tmdb(data, new, today, notes)
    return notes, new, changed

PAUSE = 2.5
if __name__ == "__main__":
    today = dt.datetime.now(BERLIN).date()
    data = json.load(open("data.json", encoding="utf-8"))
    try:
        seen = json.load(open("seen.json", encoding="utf-8"))
    except FileNotFoundError:
        seen = {}
    was = json.dumps([data, seen])
    notes, new, changed = run(data, seen, today)
    print("\n".join(notes) or "Nothing moved.")
    print(f"{changed} shows changed.")
    if "--report" in sys.argv:
        sys.exit()
    if changed > MAX_SHOWS:
        sys.exit("Too many changes at once. Nothing saved.")
    if changed or (today - day(data["updated"])).days >= 7:
        data["updated"] = today.isoformat()
    if json.dumps([data, new]) != was:
        for name, value in (("data.json", data), ("seen.json", new)):
            with open(name, "w", encoding="utf-8") as f:
                json.dump(value, f, ensure_ascii=False, indent=1)
                f.write("\n")

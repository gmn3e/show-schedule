"""Daily date check for the show schedule. Standard library only, no keys.

It only touches shows that already have a confirmed date ("dated" in data.json):
  - if a database moves an episode, the date on the page moves too
  - once a show is running, its next episode is added
Everything else (new seasons, announcements, status) is left alone.
"python3 update.py --report" changes nothing and only prints.
"""
import datetime as dt, json, re, sys, time, unicodedata, urllib.error, urllib.parse, urllib.request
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

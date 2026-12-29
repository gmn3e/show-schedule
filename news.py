"""Writes news.json, the list of what changed on the page, whoever changed data.json. It compares with page-state.json from last time."""
import datetime as dt, json, re
from zoneinfo import ZoneInfo

KEEP_DAYS, KEEP = 30, 40
OPEN = ", not confirmed yet"

def say(date):
    d = dt.date.fromisoformat(date)
    return f"{d.day} {d:%b %Y}"

def state(show):
    return {"status": show["status"], "window": show.get("window"), "next": show.get("next", ""), "where": show.get("where", ""),
            "dates": {x["label"]: [x["date"], x.get("time")] for x in show.get("dates", [])}}

def change(old, new, today):
    """(tag, text) or None. Routine things, such as the next weekly episode, are no news."""
    first = next(((l, d) for l, (d, _) in sorted(new["dates"].items(), key=lambda x: x[1][0]) if d >= today), None)
    unsure = " (not confirmed yet)" if new["where"].endswith(OPEN) else ""
    if new["status"] == "dated" and first:
        about = f"Now streaming on {new['where']}" if first[0].endswith("now streaming") else f"{first[0]}: {say(first[1])}{unsure}"
    elif new["window"] == "N/A":
        about = "In cinemas, not on streaming yet"
    elif new["status"] == "window":
        about = f"{new['next']}: {new['window']}"
    else:
        about = new["next"]
    if old is None:
        return "Added", "Now on the list: " + about
    if old["status"] != new["status"]:
        if new["status"] == "dated":
            return ("Streaming" if about.startswith("Now streaming") else "New date"), about
        if new["status"] in ("window", "soon"):
            return "News", about if new["status"] == "window" else about + ", no date yet"
        return "News", "Season over, nothing new announced" if new["status"] == "none" else "Finished"
    if new["status"] == "dated":
        both = [(l, old["dates"][l], v) for l, v in new["dates"].items() if l in old["dates"]]
        moved = sorted(((l, a[0], b[0]) for l, a, b in both if a[0] != b[0] and max(a[0], b[0]) >= today), key=lambda x: x[2])
        if moved:
            l, a, b = moved[0]
            more = len(moved) - 1
            return "Moved", f"{l} moved from {say(a)} to {say(b)}" + (f", and {more} more after it" if more else "")
        for l, (d, _) in new["dates"].items():
            if l not in old["dates"] and d >= today and re.search(r"premiere|part \d", l):
                return "New date", f"{l}: {say(d)}{unsure}"
        if old["where"].endswith(OPEN) and not unsure and first:
            return "Confirmed", f"{first[0]}: {say(first[1])}"
        timed = [b[1] for l, a, b in both if b[1] and a[1] != b[1] and b[0] >= today]
        if timed:
            return "News", f"New time: {timed[0]}"
    elif new["status"] == "window" and old["window"] != new["window"]:
        return "News", f"Now expected {new['window']} (was {old['window']})"
    elif new["status"] in ("window", "soon") and old["next"] != new["next"]:
        return "News", about
    return None

def main():
    today = dt.datetime.now(ZoneInfo("Europe/Berlin")).date()
    data = json.load(open("data.json", encoding="utf-8"))
    now = {s["id"]: state(s) for s in data["shows"]}
    try:
        was = json.load(open("page-state.json", encoding="utf-8"))
        items = json.load(open("news.json", encoding="utf-8"))["items"]
    except FileNotFoundError:
        was, items = now, []
    fresh = []
    for s in data["shows"]:
        got = change(was.get(s["id"]), now[s["id"]], today.isoformat())
        if got:
            fresh.append({"on": today.isoformat(), "id": s["id"], "title": s["title"], "tag": got[0], "text": got[1]})
            print(f"{s['title']}: {got[1]}")
    oldest = (today - dt.timedelta(KEEP_DAYS)).isoformat()
    items = [x for x in fresh + items if x["on"] >= oldest][:KEEP]
    for name, value in (("page-state.json", now), ("news.json", {"items": items})):
        with open(name, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False, indent=1)
            f.write("\n")

if __name__ == "__main__":
    main()

"""Finds missing covers for the show schedule on TMDB. The key comes from the repository secret TMDB_KEY.

python3 covers.py                      every show in data.json with no cover gets an English poster
SHOW="Silo" ADDRESS="https://image.tmdb.org/t/p/original/....jpg" python3 covers.py
                                       replaces the cover of one show with the poster at that address
A show can hold "tmdb": "tv/125988" or "movie/123". Without it, only an exact match of the title counts.
"""
import io, json, os, re, sys, time, unicodedata, urllib.error, urllib.parse, urllib.request

SIZE, LARGE = (720, 1080), (1200, 1800)   # covers/ for the overview, large/ for the open card
ADDRESS = re.compile(r"https://image\.tmdb\.org/t/p/(?:original|w\d+)/([A-Za-z0-9]+\.(?:jpg|jpeg|png))")

def fetch(url, headers=None):
    where = urllib.parse.urlparse(url)
    for wait in (2, 10, 0):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 404):
                raise SystemExit(f"{where.netloc}{where.path} answered {e.code}" + (": is the TMDB_KEY secret right?" if e.code == 401 else "")) from None
        except OSError:
            pass
        time.sleep(wait)
    raise SystemExit(f"No answer from {where.netloc}")   # never the full address: it holds the key

def tmdb(path, **query):
    key = os.environ.get("TMDB_KEY", "").strip()
    if not key:
        raise SystemExit("The secret TMDB_KEY is missing.")
    head = {"Accept": "application/json"}
    if key.startswith("eyJ"):
        head["Authorization"] = "Bearer " + key
    else:
        query["api_key"] = key
    return json.loads(fetch(f"https://api.themoviedb.org/3/{path}?" + urllib.parse.urlencode(query), head))

def plain(s):
    return re.sub(r"[^a-z0-9]+", " ", unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower().replace("'", "")).strip()

def find(show):
    """tv/<id> or movie/<id>, or None"""
    if re.fullmatch(r"(tv|movie)/\d+", show.get("tmdb") or ""):
        return show["tmdb"]
    movie = show["id"].endswith("-movie")
    kind, name = ("movie", "title") if movie else ("tv", "name")
    title = re.sub(r" movie$", "", show["title"]) if movie else show["title"]
    want, got = plain(title), tmdb("search/" + kind, query=title, language="en-US")["results"]
    names = lambda h: (plain(h.get(name)), plain(h.get("original_" + name)))
    hits = [h for h in got if want in names(h)] or [h for h in got if any(n.startswith(want + " ") for n in names(h))]
    if len(hits) > 1:   # several of that name: the anime, if there is just one, else the one that is far better known
        anime = [h for h in hits if h.get("original_language") == "ja" and 16 in h.get("genre_ids", [])]
        hits = anime if anime else hits
        hits.sort(key=lambda h: -h.get("vote_count", 0))
        if len(hits) > 1 and hits[0].get("vote_count", 0) < 5 * max(hits[1].get("vote_count", 0), 1):
            return None
    return f"{kind}/{hits[0]['id']}" if hits else None

def poster(ref):
    """The best English poster (these carry the name of the show), 2:3 and at least 1000 wide."""
    got = [p for p in tmdb(ref + "/images", include_image_language="en")["posters"]
           if p["iso_639_1"] == "en" and p["width"] >= 1000 and abs(p["aspect_ratio"] - 2 / 3) < 0.02]
    got.sort(key=lambda p: (-p["vote_average"] * min(p["vote_count"], 5), -p["width"]))
    return "https://image.tmdb.org/t/p/original" + got[0]["file_path"] if got else None

def load(address):
    from PIL import Image, ImageOps
    if not ADDRESS.fullmatch(address):
        raise SystemExit("Only addresses like https://image.tmdb.org/t/p/original/name.jpg work.")
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(fetch(address)))).convert("RGB")
    if im.width < 500:
        raise SystemExit(f"That picture is too small ({im.width} x {im.height}).")
    return im

def shrink(im, size, quality):
    from PIL import Image, ImageOps
    out = io.BytesIO()   # a new file: nothing of the old one's metadata is kept
    ImageOps.fit(im, size, Image.LANCZOS).save(out, "JPEG", quality=quality, optimize=True, progressive=True)
    return out.getvalue()

def save(im, name, small=True):
    """Both sizes of a cover. A picture that is hardly larger than the small one gets no large file."""
    os.makedirs("large", exist_ok=True)
    if small:
        with open("covers/" + name, "wb") as f:
            f.write(shrink(im, SIZE, 84))
    if im.width >= 900:
        with open("large/" + name, "wb") as f:
            f.write(shrink(im, LARGE, 82))
    elif small and os.path.exists("large/" + name):
        os.remove("large/" + name)   # it belongs to the cover before this one

def enlarge(show):
    """The large file for a cover that has none: the same picture on TMDB, found by comparing."""
    from PIL import Image, ImageOps
    look = lambda im: list(ImageOps.fit(im.convert("L"), (144, 216)).resize((48, 72), Image.BOX).getdata())
    def alike(a, b):
        ma, mb = sum(a) / len(a), sum(b) / len(b)
        top = sum((x - ma) * (y - mb) for x, y in zip(a, b))
        return top / ((sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b)) ** .5 or 1)
    ref = find(show)
    if not ref:
        return None
    mine, best = look(Image.open("covers/" + show["cover"])), None
    for p in [p for p in tmdb(ref + "/images")["posters"] if p["width"] >= 1000][:80]:
        thumb = Image.open(io.BytesIO(fetch("https://image.tmdb.org/t/p/w154" + p["file_path"])))
        score = alike(mine, look(thumb))
        if score > .985 and (not best or score > best[0]):
            best = (score, p["file_path"])
    return best and "https://image.tmdb.org/t/p/original" + best[1]

def main():
    data = json.load(open("data.json", encoding="utf-8"))
    want, address = os.environ.get("SHOW", "").strip(), os.environ.get("ADDRESS", "").strip()
    bad = 0
    if want or address:
        hits = [s for s in data["shows"] if plain(want) and plain(want) in (plain(s["title"]), plain(s.get("short")), plain(s["id"]))]
        if len(hits) != 1 or not address:
            raise SystemExit(f"No show with the name {want!r} on the page." if address else "Give an address too.")
        jobs = [(hits[0], address)]
    else:
        jobs = [(s, None) for s in data["shows"] if not s.get("cover")]
    done = 0
    for show, url in jobs:
        if not re.fullmatch(r"[a-z0-9-]+", show["id"]):
            raise SystemExit("A show has an id that cannot be a file name.")
        if not url:
            ref = find(show)
            url = ref and poster(ref)
        if not url:
            print(f"::warning::{show['title']}: no fitting poster found, please pick one by hand")
            bad += 1
            continue
        save(load(url), show["id"] + ".jpg")
        show["cover"] = show["id"] + ".jpg"
        done += 1
        print(f"::notice::{show['title']}: cover from {url}")
    if done:
        with open("data.json", "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.write("\n")
    for show in [] if want else data["shows"]:
        if show.get("cover") and not os.path.exists("large/" + show["cover"]) and show["id"] + ".jpg" == show["cover"]:
            url = enlarge(show)
            if url:
                save(load(url), show["cover"], small=False)
            print(f"::notice::{show['title']}: " + (f"large cover from {url}" if url else "no larger version of its cover found"))
    if not jobs:   # nothing to do: only see that the key and the search still work
        url = poster(find({"id": "silo", "title": "Silo", "tmdb": "tv/125988"}))
        print(f"::notice::No cover is missing. Test: the key works, a poster of {len(shrink(load(url), SIZE, 84)) // 1024} KB came from {url}")

if __name__ == "__main__":
    main()

import io, json, os, sys, time, urllib.request
from PIL import Image, ImageFilter, ImageEnhance
OUT = "/MoneyPrinterTurbo/storage/local_videos/anime"
TEMAS = {
 "steel_ball_run": ["Steel Ball Run", "JoJo no Kimyou na Bouken"],
 "bleach": ["Bleach Sennen Kessen-hen"],
 "apotecaria": ["Kusuriya no Hitorigoto"],
 "black_clover": ["Black Clover"],
 "cyberpunk": ["Cyberpunk: Edgerunners"],
}
Q = """query($s:String){Page(perPage:4){media(search:$s,type:ANIME,sort:SEARCH_MATCH){id title{romaji} bannerImage coverImage{extraLarge}
 characters(perPage:16,sort:FAVOURITES_DESC){nodes{name{full} image{large}}}}}}"""
def gql(s):
    req = urllib.request.Request("https://graphql.anilist.co", data=json.dumps({"query": Q, "variables": {"s": s}}).encode(),
                                 headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "Mozilla/5.0"})
    return json.load(urllib.request.urlopen(req, timeout=30))["data"]["Page"]["media"]
def compose(raw, path):
    im = Image.open(io.BytesIO(raw)).convert("RGB"); W, H = 1080, 1920
    from PIL import ImageStat
    if max(ImageStat.Stat(im.convert("L")).stddev) < 25 or im.width < 150: raise ValueError("placeholder")
    s = max(W / im.width, H / im.height)
    bg = im.resize((int(im.width * s) + 1, int(im.height * s) + 1)).crop((0, 0, W, H))
    bg = ImageEnhance.Brightness(bg.filter(ImageFilter.GaussianBlur(40))).enhance(0.55)
    f = min(W * 0.94 / im.width, H * 0.62 / im.height, 3.5)
    fg = im.resize((int(im.width * f), int(im.height * f)), Image.LANCZOS)
    bg.paste(fg, ((W - fg.width) // 2, (H - fg.height) // 2 - 120))
    bg.save(path, quality=92)
res = {}
for slug, searches in TEMAS.items():
    urls, seen = [], set()
    def add(u):
        if u and u not in seen: seen.add(u); urls.append(u)
    for s in searches:
        media = gql(s); time.sleep(1)
        for m in media[:4]:
            add(m["coverImage"]["extraLarge"])
        for k, m in enumerate(media[:2]):
            for c in m["characters"]["nodes"][: (16 if k == 0 else 6)]: add(c["image"]["large"])
    d = os.path.join(OUT, slug); os.makedirs(d, exist_ok=True)
    files = []
    import shutil; shutil.rmtree(d); os.makedirs(d)
    for i, u in enumerate(urls[:22]):
        if "default.jpg" in u: continue
        try:
            raw = urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=30).read()
            p = os.path.join(d, f"{i:02d}.jpg"); compose(raw, p); files.append(p)
        except Exception as e: print(slug, "skip", u, e)
    res[slug] = files; print(slug, len(files), flush=True)
json.dump(res, open(os.path.join(OUT, "index.json"), "w"), indent=1)

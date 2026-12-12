"""Banco de imagens de anime (AniList) para a fonte de material "local".

Baixa capas e personagens de um anime no AniList e monta quadros verticais
1080x1920 com fundo desfocado em storage/local_videos/anime/<slug>/, prontos
para virar material de vídeo com movimento (zoom) na WebUI.
"""

import io
import json
import os
import re
import shutil
import time
import unicodedata
import urllib.request

from loguru import logger
from PIL import Image, ImageEnhance, ImageFilter, ImageStat

from app.utils import utils

ANILIST_URL = "https://graphql.anilist.co"
USER_AGENT = "Mozilla/5.0"
FRAME_W, FRAME_H = 1080, 1920
DEFAULT_LIMIT = 22
META_FILE = "meta.json"

_QUERY = """query($s:String){Page(perPage:4){media(search:$s,type:ANIME,sort:SEARCH_MATCH){
 id title{romaji english} coverImage{extraLarge}
 characters(perPage:16,sort:FAVOURITES_DESC){nodes{name{full} image{large}}}}}}"""


def anime_root() -> str:
    return os.path.join(utils.storage_dir("local_videos", create=True), "anime")


def slugify(name: str) -> str:
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-zA-Z0-9]+", "_", text).strip("_").lower()
    return text[:60] or "anime"


def list_collections() -> dict[str, list[str]]:
    """Coleções já baixadas: {slug: [caminhos das imagens]}."""
    root = anime_root()
    result = {}
    if not os.path.isdir(root):
        return result
    for slug in sorted(os.listdir(root)):
        folder = os.path.join(root, slug)
        if not os.path.isdir(folder):
            continue
        files = sorted(
            os.path.join(folder, f)
            for f in os.listdir(folder)
            if f.lower().endswith((".jpg", ".jpeg", ".png"))
        )
        if files:
            result[slug] = files
    return result


def _search(term: str) -> list[dict]:
    req = urllib.request.Request(
        ANILIST_URL,
        data=json.dumps({"query": _QUERY, "variables": {"s": term}}).encode(),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)["data"]["Page"]["media"] or []


ORIG_SUFFIX = ".orig"  # original guardado ao lado (ex.: 12.jpg.orig) para outros formatos


def _compose(raw: bytes, path: str, max_aspect: float | None = None) -> None:
    im = Image.open(io.BytesIO(raw)).convert("RGB")
    # Descarta placeholders (imagem quase lisa ou minúscula).
    if max(ImageStat.Stat(im.convert("L")).stddev) < 25 or im.width < 150:
        raise ValueError("placeholder")
    if max_aspect and im.width / im.height > max_aspect:
        # Quadro de episódio (16:9) fica pequeno na tela em pé: corta as laterais.
        w = int(im.height * max_aspect)
        left = (im.width - w) // 2
        im = im.crop((left, 0, left + w, im.height))
    scale = max(FRAME_W / im.width, FRAME_H / im.height)
    bg = im.resize((int(im.width * scale) + 1, int(im.height * scale) + 1)).crop(
        (0, 0, FRAME_W, FRAME_H)
    )
    bg = ImageEnhance.Brightness(bg.filter(ImageFilter.GaussianBlur(40))).enhance(0.55)
    f = min(FRAME_W * 0.94 / im.width, FRAME_H * 0.62 / im.height, 3.5)
    fg = im.resize((int(im.width * f), int(im.height * f)), Image.Resampling.LANCZOS)
    bg.paste(fg, ((FRAME_W - fg.width) // 2, (FRAME_H - fg.height) // 2 - 120))
    bg.save(path, quality=92)
    try:  # original reduzido: o vídeo longo (horizontal) monta o quadro a partir dele
        orig = im.copy()
        orig.thumbnail((2000, 2000))
        orig.save(path + ORIG_SUFFIX, format="JPEG", quality=92)
    except OSError:
        pass


def fetch_collection(
    searches: list[str], slug: str = "", limit: int = DEFAULT_LIMIT, progress=None
) -> tuple[str, list[str]]:
    """Baixa e monta as imagens. Retorna (slug, caminhos)."""
    searches = [s.strip() for s in searches if s and s.strip()]
    if not searches:
        raise ValueError("informe o nome do anime")
    slug = slugify(slug or searches[0])

    urls, seen = [], set()
    info = {}

    def add(url, tipo, nome):
        if url and url not in seen and "default.jpg" not in url:
            seen.add(url)
            urls.append(url)
            info[url] = {"tipo": tipo, "nome": nome}

    for term in searches:
        media = _search(term)
        time.sleep(1)
        for m in media[:4]:
            title = (m.get("title") or {}).get("romaji") or term
            add((m.get("coverImage") or {}).get("extraLarge"), "capa", title)
        for k, m in enumerate(media[:2]):
            nodes = (m.get("characters") or {}).get("nodes") or []
            for c in nodes[: (16 if k == 0 else 6)]:
                name = ((c.get("name") or {}).get("full") or "").strip()
                add((c.get("image") or {}).get("large"), "personagem", name)

    if not urls:
        raise ValueError(f"nada encontrado no AniList para: {', '.join(searches)}")

    folder = os.path.join(anime_root(), slug)
    tmp = folder + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    files = []
    meta = []
    targets = urls[:limit]
    for i, url in enumerate(targets):
        if progress:
            progress(i / len(targets))
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
            name = f"{i:02d}.jpg"
            _compose(raw, os.path.join(tmp, name))
            files.append(name)
            meta.append({"arquivo": name, **info[url]})
        except Exception as exc:
            logger.info(f"anime_images: {slug} ignorou {url}: {exc}")
    if not files:
        shutil.rmtree(tmp, ignore_errors=True)
        raise ValueError("nenhuma imagem válida foi baixada")
    with open(os.path.join(tmp, META_FILE), "w", encoding="utf-8") as fh:
        json.dump({"busca": searches, "imagens": meta}, fh, ensure_ascii=False, indent=1)
    shutil.rmtree(folder, ignore_errors=True)
    os.rename(tmp, folder)
    if progress:
        progress(1.0)
    return slug, [os.path.join(folder, f) for f in files]


def collection_meta(folder: str) -> list[dict]:
    """Metadados (tipo/nome) de cada imagem da coleção; vazio se não houver."""
    try:
        with open(os.path.join(folder, META_FILE), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    return [
        {**item, "caminho": os.path.join(folder, item["arquivo"])}
        for item in data.get("imagens", [])
        if os.path.isfile(os.path.join(folder, item.get("arquivo", "")))
    ]

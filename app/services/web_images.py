"""Imagens da web para coisas reais citadas no roteiro.

- Wikipédia (sem chave, licenças livres): pessoas reais, lugares, obras,
  bandas, eventos. Título exato em en/pt, depois busca com contexto.
- Pixabay (chave já usada pelo projeto): conceitos genéricos ("cemitério à
  noite", "disco voador").

As imagens viram quadros 1080x1920 (mesmo visual das imagens de anime) em
storage/local_videos/web/, com cache por termo.
"""

import json
import os
import random
import urllib.parse
import urllib.request

from loguru import logger

from app.config import config
from app.services import anime_images
from app.utils import utils

USER_AGENT = "MoneyPrinterTurbo-Estudio/1.0 (personal video tool)"
WIKI_LANGS = ("pt", "en")


def web_dir() -> str:
    d = os.path.join(utils.storage_dir("local_videos", create=True), "web")
    os.makedirs(d, exist_ok=True)
    return d


def _get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def _download(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def _wiki_exact(title: str, lang: str) -> str:
    """Imagem da página com esse título exato (segue redirecionamentos)."""
    q = urllib.parse.urlencode({
        "action": "query", "format": "json", "titles": title, "redirects": 1,
        "prop": "pageimages|pageprops", "piprop": "thumbnail", "pithumbsize": 1280,
    })
    try:
        pages = _get_json(f"https://{lang}.wikipedia.org/w/api.php?{q}").get("query", {}).get("pages", {})
    except Exception as exc:
        logger.info(f"web_images: wikipedia {lang} falhou para '{title}': {exc}")
        return ""
    for page in pages.values():
        if "missing" in page or "disambiguation" in (page.get("pageprops") or {}):
            continue
        src = (page.get("thumbnail") or {}).get("source", "")
        if src and not src.lower().endswith(".svg.png"):
            return src
    return ""


def _wikipedia(term: str, context: str = "") -> list[str]:
    # 1) título exato: en primeiro (nomes próprios são mais canônicos lá).
    for lang in ("en", "pt"):
        src = _wiki_exact(term, lang)
        if src:
            return [src]
    # 2) busca com o contexto para desempatar (ex.: "Ken Takakura ator japonês").
    search = f"{term} {context}".strip()
    urls = []
    for lang in WIKI_LANGS:
        q = urllib.parse.urlencode({
            "action": "query", "format": "json", "generator": "search",
            "gsrsearch": search, "gsrlimit": 3, "prop": "pageimages|pageprops",
            "piprop": "thumbnail", "pithumbsize": 1280,
        })
        try:
            pages = _get_json(f"https://{lang}.wikipedia.org/w/api.php?{q}").get("query", {}).get("pages", {})
        except Exception as exc:
            logger.info(f"web_images: wikipedia {lang} falhou para '{search}': {exc}")
            continue
        for page in sorted(pages.values(), key=lambda p: p.get("index", 99)):
            if "disambiguation" in (page.get("pageprops") or {}):
                continue
            src = (page.get("thumbnail") or {}).get("source")
            if src and not src.lower().endswith(".svg.png"):
                urls.append(src)
        if urls:
            break
    return urls


def _commons(term: str) -> list[str]:
    q = urllib.parse.urlencode({
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": f"{term} filetype:bitmap", "gsrnamespace": 6, "gsrlimit": 5,
        "prop": "imageinfo", "iiprop": "url", "iiurlwidth": 1280,
    })
    try:
        pages = _get_json(f"https://commons.wikimedia.org/w/api.php?{q}").get("query", {}).get("pages", {})
    except Exception as exc:
        logger.info(f"web_images: commons falhou para '{term}': {exc}")
        return []
    out = []
    for page in sorted(pages.values(), key=lambda p: p.get("index", 99)):
        info = (page.get("imageinfo") or [{}])[0]
        if info.get("thumburl"):
            out.append(info["thumburl"])
    return out


def _pixabay(term: str) -> list[str]:
    keys = config.app.get("pixabay_api_keys") or []
    if isinstance(keys, str):
        keys = [keys]
    if not keys:
        return []
    q = urllib.parse.urlencode({
        "key": random.choice(keys), "q": term[:100], "image_type": "photo",
        "safesearch": "true", "per_page": 5, "lang": "pt",
    })
    try:
        hits = _get_json(f"https://pixabay.com/api/?{q}").get("hits", [])
    except Exception as exc:
        logger.info(f"web_images: pixabay falhou para '{term}': {exc}")
        return []
    return [h.get("largeImageURL") for h in hits if h.get("largeImageURL")]


def fetch(term: str, kind: str = "real", context: str = "") -> str:
    """Caminho do quadro pronto para o termo, ou '' se nada servir.

    kind="real": pessoa/lugar/obra específica (Wikipédia → Commons → Pixabay).
    kind="generico": conceito visual (Pixabay → Commons).
    """
    term = (term or "").strip()
    if not term:
        return ""
    path = os.path.join(web_dir(), f"{anime_images.slugify(term)}.jpg")
    if os.path.isfile(path):
        return path
    # Commons fica de fora: a busca por nome de arquivo traz muita coisa errada
    # (ex.: "Serpo" → foto de um zoológico). Sem imagem confiável, a cena usa a
    # reserva da coleção de anime.
    if kind != "generico":
        sources, names = [lambda t: _wikipedia(t, context)], ["wikipedia"]
    else:
        sources, names = [_pixabay], ["pixabay"]
    for name, source in zip(names, sources):
        for url in source(term)[:3]:
            try:
                anime_images._compose(_download(url), path)
                logger.info(f"web_images: '{term}' ← {name} {url}")
                return path
            except Exception as exc:
                logger.info(f"web_images: imagem descartada para '{term}': {exc}")
    logger.info(f"web_images: nada encontrado para '{term}'")
    return ""

"""Imagens oficiais da wiki Fandom do anime (sem chave de API).

Cada anime grande tem uma wiki em <nome>.fandom.com com quadros dos episódios,
capas dos capítulos e imagens de personagens, lugares, arcos e objetos em
alta resolução. São imagens paradas (o Content ID compara vídeo e áudio).

- find_wiki("One Piece") → "https://onepiece.fandom.com" (com cache)
- images(wiki, "Going Merry", n) → [(título da página, url)] da página mais
  parecida e, se houver, de um episódio/capítulo onde aparece.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
import urllib.parse
import urllib.request

from loguru import logger

from app.utils import utils

USER_AGENT = "MoneyPrinterTurbo-Estudio/1.0 (personal video tool)"
MIN_SIDE = 450  # descarta ícones e miniaturas
_SKIP = re.compile(r"(logo|icon|flag|symbol|jolly.?roger|signature|kanji|\.svg|\.gif|site-|wiki-wordmark)", re.I)
_SPECIAL = re.compile(r"^(episode|chapter|volume|opening|ending|movie|film)\b", re.I)


def _get(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp)


def download(url: str) -> bytes:
    """Baixa a imagem (o CDN da Fandom exige o Referer de uma wiki)."""
    m = re.match(r"https://static\.wikia\.nocookie\.net/([^/]+)/", url)
    headers = {"User-Agent": USER_AGENT}
    if m:
        headers["Referer"] = f"https://{m.group(1)}.fandom.com/"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def _api(wiki: str, **params) -> dict:
    params = {"action": "query", "format": "json", **params}
    return _get(f"{wiki}/api.php?{urllib.parse.urlencode(params)}")


def _tokens(text: str) -> list[str]:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return [t for t in re.findall(r"[a-z0-9]+", text)]


def _cache_path() -> str:
    return os.path.join(utils.storage_dir("local_videos", create=True), "anime", "wikis.json")


def _load_cache() -> dict:
    try:
        with open(_cache_path(), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _candidates(names: list[str]) -> list[str]:
    out = []
    for name in names:
        toks = [t for t in _tokens(name) if t not in ("season", "part", "the", "2nd", "3rd", "final")]
        toks = [t for t in toks if not t.isdigit()]
        if not toks:
            continue
        out += ["".join(toks), "-".join(toks)]
        out += [t for t in toks if len(t) >= 5]
    seen, uniq = set(), []
    for c in out:
        if c not in seen:
            seen.add(c)
            uniq.append(c)
    return uniq[:8]


def find_wiki(anime: str, alt_names: list[str] | None = None) -> str:
    """URL da wiki do anime, ou '' se não achar. Resultado fica em cache."""
    names = [n for n in [anime, *(alt_names or [])] if n]
    if not names:
        return ""
    key = " ".join(_tokens(names[0]))
    cache = _load_cache()
    if key in cache:
        return cache[key]
    found = ""
    wanted = {t for n in names for t in _tokens(n) if len(t) > 2}
    for slug in _candidates(names):
        wiki = f"https://{slug}.fandom.com"
        try:
            site = _api(wiki, meta="siteinfo")["query"]["general"]["sitename"]
        except Exception:
            continue
        # A wiki precisa ser do anime (ex.: "One Piece Wiki", "Narutopedia").
        site_tok = set(_tokens(site)) | {"".join(_tokens(site)).replace("wiki", "")}
        if wanted & site_tok or any(w in "".join(_tokens(site)) for w in wanted if len(w) >= 5):
            found = wiki
            break
    cache[key] = found
    try:
        os.makedirs(os.path.dirname(_cache_path()), exist_ok=True)
        with open(_cache_path(), "w", encoding="utf-8") as fh:
            json.dump(cache, fh, ensure_ascii=False, indent=1)
    except OSError:
        pass
    logger.info(f"fandom: wiki de '{anime}' = {found or '(nenhuma)'}")
    return found


def _search(wiki: str, term: str, limit: int = 6) -> list[dict]:
    data = _api(wiki, generator="search", gsrsearch=term, gsrlimit=limit, gsrnamespace=0,
                prop="pageimages", piprop="original", redirects=1)
    pages = sorted((data.get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
    return pages


def _good(page: dict) -> str:
    img = page.get("original") or {}
    src = img.get("source", "")
    if not src or _SKIP.search(src.split("/revision")[0]):
        return ""
    if min(img.get("width", 0), img.get("height", 0)) < MIN_SIDE * 0.6 or max(img.get("width", 0), img.get("height", 0)) < MIN_SIDE:
        return ""
    return src


def _exact(wiki: str, term: str) -> dict | None:
    data = _api(wiki, titles=term, redirects=1, prop="pageimages", piprop="original")
    for page in (data.get("query") or {}).get("pages", {}).values():
        if "missing" not in page:
            return page
    return None


def images(wiki: str, term: str, n: int = 2) -> list[tuple[str, str]]:
    """Até n imagens para o termo: a página dele e um episódio/capítulo em que aparece."""
    if not wiki or not term:
        return []
    out: list[tuple[str, str]] = []
    try:
        main = _exact(wiki, term)
        pages = _search(wiki, term)
    except Exception as exc:
        logger.info(f"fandom: busca falhou para '{term}': {exc}")
        return []
    term_tok = set(_tokens(term))
    if not main:
        # Sem página com o título exato: a 1ª da busca que tenha as palavras do termo.
        main = next((p for p in pages if not _SPECIAL.match(p.get("title", ""))
                     and term_tok <= set(_tokens(p.get("title", "")))), None)
    if main and _good(main):
        out.append((main["title"], _good(main)))
    for p in pages:  # quadro de episódio / capa de capítulo ligado ao termo
        if len(out) >= n:
            break
        src = _good(p)
        if src and _SPECIAL.match(p.get("title", "")) and src not in {u for _, u in out}:
            out.append((p["title"], src))
    return out[:n]

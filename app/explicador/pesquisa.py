"""Notas de pesquisa automáticas (Wikipédia, sem chave) para o roteirista."""

import json
import urllib.parse
import urllib.request

UA = {"User-Agent": "explicador-3d/1.0 (ferramenta pessoal de video)"}


def _get(url: str) -> dict:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
        return json.loads(r.read())


def wikipedia(tema: str, paginas: int = 3, lang: str = "pt", limite: int = 2500) -> str:
    """Texto das páginas mais relevantes para o tema, com o título de cada uma."""
    api = f"https://{lang}.wikipedia.org/w/api.php"
    q = urllib.parse.urlencode({"action": "query", "list": "search", "srsearch": tema, "srlimit": paginas,
                                "format": "json"})
    titulos = [h["title"] for h in _get(f"{api}?{q}").get("query", {}).get("search", [])]
    partes = []
    for t in titulos:
        q = urllib.parse.urlencode({"action": "query", "prop": "extracts", "explaintext": 1, "titles": t,
                                    "exchars": limite, "format": "json", "redirects": 1})
        for pg in _get(f"{api}?{q}").get("query", {}).get("pages", {}).values():
            txt = (pg.get("extract") or "").strip()
            if txt:
                partes.append(f"[{pg.get('title')} — Wikipédia]\n{txt}")
    return "\n\n".join(partes)


def notas(tema: str) -> str:
    txt = wikipedia(tema)
    if len(txt) < 400:
        txt = (txt + "\n\n" + wikipedia(tema, lang="en")).strip()
    return txt

"""Pesquisador: garante que tudo o que o roteiro cita tenha imagem.

Lê o roteiro, lista o que deveria aparecer na tela e busca o que falta:
- personagem do anime (inclusive vilões, demônios e criaturas) → busca de
  personagem no AniList pelo nome (a coleção só traz os 16 mais populares);
- pessoa, lugar ou obra real → Wikipédia (web_images).

As imagens de personagem entram na própria coleção do anime (meta.json),
então ficam disponíveis para os próximos vídeos.
"""

import json
import os
import re
import urllib.request

from loguru import logger

from app.services import anime_images, llm, web_images

_CHAR_QUERY = """query($s:String){Page(perPage:5){characters(search:$s,sort:SEARCH_MATCH){
 name{full native alternative} image{large}
 media(perPage:6){nodes{title{romaji english}}}}}}"""


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(t) > 2}


def _norm(text: str) -> str:
    return " ".join(sorted(_tokens(text)))


def _anilist_character(name: str, anime: str) -> dict | None:
    req = urllib.request.Request(
        anime_images.ANILIST_URL,
        data=json.dumps({"query": _CHAR_QUERY, "variables": {"s": name}}).encode(),
        headers={"Content-Type": "application/json", "Accept": "application/json",
                 "User-Agent": anime_images.USER_AGENT},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        chars = json.load(resp)["data"]["Page"]["characters"] or []
    anime_tok = _tokens(anime) - {"season", "2nd", "3rd", "part", "the"}
    for c in chars:
        titles = " ".join(
            f"{(m.get('title') or {}).get('romaji', '')} {(m.get('title') or {}).get('english', '')}"
            for m in (c.get("media") or {}).get("nodes") or []
        )
        img = (c.get("image") or {}).get("large") or ""
        # Só aceita personagem que aparece numa obra com o mesmo nome do anime.
        if img and "default" not in img and (not anime_tok or anime_tok & _tokens(titles)):
            return {"nome": (c.get("name") or {}).get("full") or name, "url": img}
    return None


def _add_to_collection(folder: str, nome: str, url: str) -> str:
    path = os.path.join(folder, f"p_{anime_images.slugify(nome)}.jpg")
    if not os.path.isfile(path):
        req = urllib.request.Request(url, headers={"User-Agent": anime_images.USER_AGENT})
        with urllib.request.urlopen(req, timeout=30) as resp:
            anime_images._compose(resp.read(), path)
    meta_path = os.path.join(folder, anime_images.META_FILE)
    try:
        with open(meta_path, encoding="utf-8") as fh:
            meta = json.load(fh)
    except (OSError, ValueError):
        meta = {"busca": [], "imagens": []}
    name = os.path.basename(path)
    if not any(i.get("arquivo") == name for i in meta["imagens"]):
        meta["imagens"].append({"arquivo": name, "tipo": "personagem", "nome": nome, "fonte": "pesquisador"})
        tmp = meta_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(meta, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, meta_path)
    return path


def _prompt(script: str, anime: str, known: list[str]) -> str:
    return f"""Você é o pesquisador de imagens de um canal de shorts de anime.
Liste TUDO que o roteiro abaixo cita e que o espectador deveria VER na tela enquanto é falado.

Anime: {anime}
Roteiro:
{script}

Personagens que já temos imagem: {", ".join(known) or "(nenhum)"}

Para cada item, classifique:
- "personagem": personagem do anime/mangá (inclusive vilões, demônios, criaturas, familiares). Use o nome completo como no AniList (ex.: "Dante Zogratis", "Lucifero", "Acier Silva").
- "real": pessoa, lugar, banda, filme ou obra que existe no mundo real. Use o título da página na Wikipédia em inglês e um contexto curto.
Não liste conceitos genéricos (ex.: "magia", "ossos") nem o próprio anime.

Responda APENAS com JSON:
[{{"nome": "...", "tipo": "personagem|real", "contexto": "o que é, 2-4 palavras"}}]"""


def research(script: str, anime: str, folder: str, app_config=None) -> dict:
    """Busca o que falta. Retorna {"novos": [...], "reais": [...], "falhas": [...]}."""
    meta = anime_images.collection_meta(folder) if folder else []
    known = [m["nome"] for m in meta if m.get("tipo") == "personagem"]
    known_norm = {_norm(k) for k in known}
    report = {"novos": [], "reais": [], "falhas": []}
    try:
        response = llm._generate_response(prompt=_prompt(script, anime, known), app_config=app_config)
        match = re.search(r"\[.*\]", llm._strip_code_fence(response or ""), re.S)
        items = json.loads(match.group(0)) if match else []
    except Exception as exc:
        logger.warning(f"pesquisador: não consegui listar as citações: {exc}")
        return report

    for item in items:
        if not isinstance(item, dict) or not item.get("nome"):
            continue
        nome, tipo = str(item["nome"]).strip(), item.get("tipo")
        try:
            if tipo == "personagem":
                if _norm(nome) in known_norm or any(_tokens(nome) <= _tokens(k) for k in known):
                    continue
                if not folder:
                    continue
                found = _anilist_character(nome, anime)
                if not found:
                    report["falhas"].append(nome)
                    continue
                _add_to_collection(folder, found["nome"], found["url"])
                known.append(found["nome"])
                known_norm.add(_norm(found["nome"]))
                report["novos"].append(found["nome"])
            elif tipo == "real":
                path = web_images.fetch(nome, "real", str(item.get("contexto") or ""))
                if path:
                    report["reais"].append({"nome": nome, "caminho": path})
                else:
                    report["falhas"].append(nome)
        except Exception as exc:
            logger.warning(f"pesquisador: falhou em '{nome}': {exc}")
            report["falhas"].append(nome)
    logger.info(
        f"pesquisador: novos personagens={report['novos']} reais={[r['nome'] for r in report['reais']]} "
        f"sem imagem={report['falhas']}"
    )
    return report

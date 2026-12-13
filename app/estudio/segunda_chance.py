"""Segunda chance para shorts que não pegaram no YouTube.

Mesmo tema (já pesquisado), gancho novo escrito no estilo dos campeões do canal.
Cria um item novo na fila, ligado ao antigo por extra["segunda_chance_de"]; o
vídeo antigo continua publicado. Cada vídeo só ganha uma segunda chance.
"""
from __future__ import annotations

import json
import re

from loguru import logger

from app.estudio import db, publisher
from app.services import llm

LIMITE_VIEWS = 20


def _views_youtube(item: dict) -> int:
    m = ((item.get("extra") or {}).get("metricas") or {}).get("youtube") or {}
    return int(m.get("views") or 0)


def candidatos(limite: int = LIMITE_VIEWS) -> list[dict]:
    ja = {(i.get("extra") or {}).get("segunda_chance_de") for i in db.list_by_status(
        db.STATUS_IDEIA, db.STATUS_FILA, db.STATUS_PRODUZINDO, db.STATUS_REVISAO, db.STATUS_APROVADO,
        db.STATUS_AGENDADO, db.STATUS_PUBLICADO)}
    out, temas = [], set()
    for i in db.list_by_status(db.STATUS_PUBLICADO):
        ex = i.get("extra") or {}
        tema = (i.get("tema") or "").strip().lower()
        if ex.get("tipo") or ex.get("segunda_chance_de") or i["id"] in ja or tema in temas:
            continue
        if not (ex.get("links") or {}).get("youtube"):
            continue
        if _views_youtube(i) < limite:
            temas.add(tema)
            out.append(i)
    return out


def ganchos(itens: list[dict]) -> dict[int, str]:
    lista = "\n".join(f'{i["id"]}. tema: "{i["tema"]}" | gancho antigo: "{i.get("gancho") or ""}"' for i in itens)
    prompt = f"""Você escreve ganchos de YouTube Shorts de anime para o canal "Ne, Shion!".
{publisher.performance_summary()}

Estes vídeos não pegaram. Escreva um gancho NOVO para cada um (primeira frase do vídeo,
até 12 palavras, em português do Brasil), no estilo dos campeões: afirmação concreta e
surpreendente, com o nome do personagem, que dá vontade de ver até o fim. Não repita o
gancho antigo. Só fatos do tema; nada inventado. Não comece com "Você sabia" (o vídeo já
abre com o bordão "Ne, você sabia?").

{lista}

Responda APENAS com JSON: {{"<id>": "gancho novo", ...}}"""
    resp = llm._generate_response(prompt=prompt)
    m = re.search(r"\{.*\}", llm._strip_code_fence(resp or ""), re.S)
    dados = json.loads(m.group(0)) if m else {}
    return {int(k): str(v).strip() for k, v in dados.items() if str(k).isdigit() and str(v).strip()}


def criar(fila: bool = True) -> list[tuple[int, int, str]]:
    """Cria os itens novos. Retorna [(id_antigo, id_novo, gancho)]."""
    itens = candidatos()
    if not itens:
        return []
    novos = ganchos(itens)
    out = []
    for i in itens:
        g = novos.get(i["id"])
        if not g:
            logger.warning(f"segunda chance: sem gancho novo para #{i['id']}")
            continue
        vid = db.add_ideas([{"anime": i["anime"], "tema": i["tema"], "gancho": g, "formato": i["formato"],
                             "por_que": f"segunda chance do #{i['id']} ({_views_youtube(i)} views): gancho novo"}],
                           status=db.STATUS_IDEIA)[0]
        # extra antes de ir pra fila, pro worker já pegar o item marcado
        db.update(vid, extra={"segunda_chance_de": i["id"]},
                  **({"status": db.STATUS_FILA} if fila else {}))
        out.append((i["id"], vid, g))
    return out

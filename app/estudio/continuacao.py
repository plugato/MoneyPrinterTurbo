"""Parte 2 dos vídeos que deram certo.

Um campeão já provou que o assunto interessa; a continuação traz fatos NOVOS do
mesmo assunto (nada repetido do roteiro original) e o título avisa que é a
parte 2, o que faz quem gostou procurar a primeira. Cada vídeo ganha no máximo
uma continuação; a continuação de uma continuação vira parte 3.
"""
from __future__ import annotations

import json
import re

from loguru import logger

from app.estudio import db, publisher


def _parte(item: dict) -> int:
    return int((item.get("extra") or {}).get("parte") or 1)


def candidatos(minimo: int = 500) -> list[dict]:
    todos = db.list_by_status(db.STATUS_IDEIA, db.STATUS_FILA, db.STATUS_PRODUZINDO, db.STATUS_REVISAO,
                              db.STATUS_APROVADO, db.STATUS_AGENDADO, db.STATUS_PUBLICADO)
    ja = {(i.get("extra") or {}).get("parte2_de") for i in todos}
    out = []
    for i in db.list_by_status(db.STATUS_PUBLICADO):
        ex = i.get("extra") or {}
        if ex.get("tipo") or i["id"] in ja or (i.get("formato") or "").lower() == "ranking":
            continue  # ranking segura mal o público (ver retenção)
        if publisher.total_views(i) >= minimo:
            out.append(i)
    return sorted(out, key=publisher.total_views, reverse=True)


def ideia(item: dict) -> dict:
    from app.services import llm

    n = _parte(item) + 1
    prompt = f"""Você é roteirista de YouTube Shorts de anime do canal "Ne, Shion!".
Este vídeo deu muito certo:
Anime: {item['anime']}
Tema: {item['tema']}
Gancho: {item.get('gancho') or ''}
Narração: {(item.get('roteiro') or '')[:1500]}

Crie a PARTE {n}: mesmo assunto e mesmo jeito, mas com fatos NOVOS que não aparecem na
narração acima (outros personagens, outros exemplos, um detalhe mais profundo).
Só fatos reais e verificáveis do anime/mangá; se não houver fatos novos suficientes,
responda {{"tema": ""}}.

Responda APENAS com JSON:
{{"tema": "tema em uma frase, começando com 'Parte {n}:'",
  "gancho": "primeira frase do vídeo, até 12 palavras, afirmação concreta com nome de personagem",
  "por_que": "por que deve funcionar, curto"}}"""
    resp = llm._generate_response(prompt=prompt) or ""
    m = re.search(r"\{.*\}", llm._strip_code_fence(resp), re.S)
    data = json.loads(m.group(0)) if m else {}
    return {k: str(data.get(k) or "").strip() for k in ("tema", "gancho", "por_que")}


def criar(limite: int = 1, fila: bool = True, aceita=None) -> list[tuple[int, int, str]]:
    """Cria até `limite` continuações. Retorna [(id original, id novo, tema)].
    `aceita(anime) -> bool` filtra os animes (o piloto só aceita anime com clipes reais)."""
    out = []
    for item in candidatos():
        if len(out) >= limite:
            break
        if aceita and not aceita(item.get("anime") or ""):
            continue
        try:
            nova = ideia(item)
        except Exception as exc:
            logger.warning(f"continuação de #{item['id']} falhou: {exc}")
            continue
        if not nova["tema"]:
            continue
        vid = db.add_ideas([{"anime": item["anime"], "tema": nova["tema"], "gancho": nova["gancho"],
                             "formato": item["formato"],
                             "por_que": f"parte {_parte(item) + 1} do #{item['id']} "
                                        f"({publisher.total_views(item)} views): {nova['por_que']}"}])[0]
        db.update(vid, extra={"parte2_de": item["id"], "parte": _parte(item) + 1},
                  **({"status": db.STATUS_FILA} if fila else {}))
        out.append((item["id"], vid, nova["tema"]))
        logger.info(f"estudio: parte {_parte(item) + 1} de #{item['id']} criada (#{vid})")
    return out

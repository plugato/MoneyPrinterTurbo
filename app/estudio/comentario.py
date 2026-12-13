"""Primeiro comentário da Shion em cada vídeo publicado (YouTube e Instagram).

O texto sai da pergunta final do roteiro (ou de um padrão) e pode ser editado na
aba Revisão (extra["comentario"]). As APIs não deixam FIXAR comentário: ele é
postado pelo próprio canal (aparece com o selo de criador) e fixar é 1 toque
no app. Uma tentativa por plataforma, para nunca comentar duas vezes.
"""
from __future__ import annotations

import re

from loguru import logger

CONVITE = "Responde aqui embaixo! E me conta qual anime você quer que eu investigue no próximo vídeo ✨"
PADRAO = "Você já sabia disso?"


def pergunta_do_roteiro(roteiro: str) -> str:
    frases = re.findall(r"[^.!?\n]+\?", roteiro or "")
    frases = [f.strip(" \"'—-") for f in frases if 12 <= len(f.strip()) <= 180]
    return frases[-1] if frases else ""


def sugerido(item: dict) -> str:
    p = pergunta_do_roteiro(item.get("roteiro") or "") or PADRAO
    return f"💜 {p}\n\n{CONVITE}"


def texto(item: dict) -> str:
    """O que vai ser postado ('' = não comentar)."""
    extra = item.get("extra") or {}
    if "comentario" in extra:
        return (extra.get("comentario") or "").strip()
    return sugerido(item)


def comentar(item: dict, state: dict) -> bool:
    """Comenta nas plataformas já publicadas que ainda não têm o comentário.
    Retorna True se mudou o estado (o chamador grava)."""
    from app.config import config
    from app.estudio import direct

    if not config.app.get("estudio_comentario", True):
        return False
    msg = texto(item)
    if not msg:
        return False
    mudou = False
    for plat, st in state.items():
        if st.get("estado") != "publicado" or not st.get("id") or "comentario" in st or "comentario_erro" in st:
            continue
        try:
            if plat == "youtube":
                r = direct._yt("POST", "/commentThreads", params={"part": "snippet"}, json={
                    "snippet": {"videoId": st["id"], "topLevelComment": {"snippet": {"textOriginal": msg}}}})
            elif plat == "instagram":
                r = direct._ig("POST", f"/{st['id']}/comments", data={"message": msg})
            else:
                continue
            st["comentario"] = r.get("id", "ok")
            logger.info(f"estudio: comentário da Shion postado em #{item['id']} ({plat})")
        except Exception as exc:
            st["comentario_erro"] = str(exc)[:300]
            logger.warning(f"estudio: não consegui comentar em #{item['id']} ({plat}): {exc}")
        mudou = True
    return mudou

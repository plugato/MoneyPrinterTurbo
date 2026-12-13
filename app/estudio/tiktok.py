"""TikTok: vídeo e legenda prontos para postar pelo celular/computador.

A API de postagem do TikTok só publica como "privado" até o app passar pela
auditoria deles, então por enquanto o Estúdio prepara tudo e você posta.
Marca o que já foi postado em extra["tiktok"].
"""
from __future__ import annotations

import time

from app.estudio import db

FIXAS = ["anime", "otaku", "animebr", "curiosidadesanime", "fyp"]


def legenda(item: dict) -> str:
    tags = []
    # 3 do vídeo + as fixas do nicho (TikTok mostra poucas; as genéricas ajudam a achar o público)
    for t in list(item.get("tags") or [])[:3] + FIXAS:
        t = str(t).strip().lstrip("#")
        if t and t.lower() not in ("shorts", "reels") and t.lower() not in [x.lower() for x in tags]:
            tags.append(t)
    desc = (item.get("descricao") or "").strip()
    return f"{item.get('titulo') or item['tema']}\n\n{desc}\n\n" + " ".join(f"#{t}" for t in tags[:8])


def para_postar() -> list[dict]:
    itens = [i for i in db.list_by_status(db.STATUS_PUBLICADO, db.STATUS_AGENDADO, db.STATUS_APROVADO)
             if not (i.get("extra") or {}).get("tipo") and i.get("video_path")]
    return sorted(itens, key=lambda i: ((i.get("extra") or {}).get("tiktok") is not None, -(i.get("id") or 0)))


def marcar(item_id: int, postado: bool = True) -> None:
    it = db.get(item_id)
    extra = dict(it.get("extra") or {})
    if postado:
        extra["tiktok"] = {"postado_em": time.time()}
    else:
        extra.pop("tiktok", None)
    db.update(item_id, extra=extra)

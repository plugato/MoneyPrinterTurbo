"""Cenas reais dos episódios nos shorts.

Se a biblioteca (aba 📼 Episódios, storage/episodios/<anime>/) tem episódios do
anime do vídeo, o editor escolhe as frases da narração que dá para MOSTRAR com
uma cena de episódio; a legenda do episódio acha o segundo exato e o trecho é
cortado em pé (1080x1920, sem áudio) no lugar da imagem parada.
No máximo metade das cenas vira trecho, para o vídeo não virar só reprise.
"""
from __future__ import annotations

import hashlib
import json
import os
import re

from loguru import logger

MAX_FRACAO = 0.5
SIZE = (1080, 1920)


def _ligado() -> bool:
    from app.config import config

    return bool(config.app.get("estudio_trechos", True))


def aplicar(plan: dict, task_dir: str) -> int:
    """Põe trechos de episódio em cenas do plano (campo "trecho"). Retorna quantos."""
    from app.services import episodes, llm

    anime = plan.get("anime") or ""
    if not _ligado() or not anime or not task_dir:
        return 0
    lib = episodes.find_anime(anime) or {}
    eps = sorted((lib.get("episodios") or {}).keys())
    if not eps:
        return 0
    cenas = plan["cenas"]
    blocos = "\n".join(f"{k}: {c.get('fala', '')}" for k, c in enumerate(cenas))
    prompt = f"""Você edita um YouTube Short sobre {anime}. Temos estes episódios em vídeo: {', '.join(map(str, eps))}.
Narração, por cena (número: fala):
{blocos}

Escolha as cenas cuja fala dá para MOSTRAR com um momento real desses episódios
(o personagem citado fazendo/dizendo exatamente aquilo). Só marque quando tiver certeza
do episódio; no máximo {max(1, int(len(cenas) * MAX_FRACAO))} cenas.
Responda APENAS com JSON: {{"número da cena": {{"episodio": N, "minuto": M, "fala": "fala do personagem nesse momento ou -", "tela": "o que aparece"}}}}
Se nenhuma servir, responda {{}}."""
    try:
        resp = llm._generate_response(prompt=prompt) or ""
        m = re.search(r"\{.*\}", llm._strip_code_fence(resp), re.S)
        pedidos = json.loads(m.group(0)) if m else {}
    except Exception as exc:
        logger.warning(f"trechos: editor falhou: {exc}")
        return 0
    pedidos = {int(k): v for k, v in pedidos.items() if str(k).isdigit() and int(k) < len(cenas) and isinstance(v, dict)}
    if not pedidos:
        return 0
    from app.estudio.longform import locate_moments

    ordem = sorted(pedidos)
    found = locate_moments(anime, [{"momentos": [pedidos[k] for k in ordem]}])
    pasta = os.path.join(task_dir, "trechos")
    os.makedirs(pasta, exist_ok=True)
    n = 0
    for i, k in enumerate(ordem):
        mom = found.get(f"0.{i}")
        if not mom:
            continue
        dur = max(1.0, cenas[k]["fim"] - cenas[k]["inicio"]) + 0.4
        nome = hashlib.md5(f"{mom['arquivo']}|{mom['inicio']:.2f}|{dur:.2f}".encode()).hexdigest()[:14]
        out = os.path.join(pasta, f"{nome}.mp4")
        try:
            if not os.path.isfile(out):
                episodes.cut(mom["arquivo"], mom["inicio"], dur, out, SIZE)
            cenas[k]["trecho"] = out
            cenas[k]["trecho_ep"] = mom.get("episodio")
            n += 1
        except Exception as exc:
            logger.warning(f"trechos: corte falhou na cena {k}: {exc}")
    logger.info(f"trechos: {n} cena(s) do short com trecho de episódio")
    return n

"""Sincroniza as imagens de anime com a narração.

O vídeo é dividido em blocos de `clip_duration` segundos. Para cada bloco,
pegamos o trecho da narração falado naquele momento (pela legenda .srt, ou por
estimativa proporcional ao texto) e pedimos ao LLM qual imagem da coleção
combina: personagem citado → imagem dele; sem personagem → capa ou alguém do
mesmo contexto. O resultado é a lista ordenada de imagens, um item por bloco,
para montagem em modo sequencial.
"""

import json
import math
import os
import re

from loguru import logger

from app.services import anime_images, llm
from app.utils.subtitle_reader import moviepy_subtitles


def collection_for_materials(paths: list[str]) -> str:
    """Pasta da coleção de anime se TODOS os materiais vierem de uma só."""
    if not paths:
        return ""
    root = os.path.abspath(anime_images.anime_root())
    folders = {os.path.dirname(os.path.abspath(p)) for p in paths}
    if len(folders) != 1:
        return ""
    folder = folders.pop()
    if os.path.dirname(folder) != root:
        return ""
    return folder


def _cues_from_script(script: str, duration: float) -> list[tuple[float, float, str]]:
    parts = [p.strip() for p in re.split(r"(?<=[.!?…])\s+", script or "") if p.strip()]
    total = sum(len(p) for p in parts) or 1
    cues, t = [], 0.0
    for p in parts:
        d = duration * len(p) / total
        cues.append((t, t + d, p))
        t += d
    return cues


def _slots(cues, duration: float, clip_duration: float) -> list[dict]:
    n = max(1, math.ceil(duration / clip_duration))
    slots = []
    for k in range(n):
        a, b = k * clip_duration, min((k + 1) * clip_duration, duration)
        text = " ".join(
            t for (s, e, t) in cues if s < b and e > a
        ).strip()
        slots.append({"bloco": k, "inicio": round(a, 1), "fim": round(b, 1), "fala": text})
    return slots


def _build_prompt(images: list[dict], slots: list[dict], script: str) -> str:
    catalog = "\n".join(
        f"{i}: {img['tipo']} - {img['nome'] or '(sem nome)'}" for i, img in enumerate(images)
    )
    timeline = "\n".join(
        f"bloco {s['bloco']} ({s['inicio']}-{s['fim']}s): {s['fala'] or '(sem fala)'}"
        for s in slots
    )
    return f"""Você é editor de vídeos curtos de anime. Escolha a imagem de cada bloco do vídeo.

Roteiro completo:
{script}

Imagens disponíveis (número: tipo - nome do personagem ou do anime):
{catalog}

Linha do tempo (o que está sendo falado em cada bloco):
{timeline}

Regras:
1. Se o bloco cita um personagem (nome, apelido ou "ela/ele" claramente referente a ele), use a imagem desse personagem.
2. Se não cita ninguém, use uma capa ou o personagem do contexto mais próximo (quem foi citado antes ou depois).
3. Nunca repita a mesma imagem em dois blocos seguidos. Se o mesmo personagem continua sendo o assunto, alterne com outro personagem relacionado ou com uma capa.
4. O bloco 0 é o gancho: escolha a imagem mais impactante para o assunto.
5. Varie as imagens ao longo do vídeo.

Responda APENAS com JSON: uma lista com {len(slots)} números (um por bloco, na ordem), sem nenhum texto extra.
Exemplo para 4 blocos: [3, 0, 7, 3]"""


def _fix_order(order: list[int], n_images: int, n_slots: int) -> list[int]:
    order = [i if isinstance(i, int) and 0 <= i < n_images else 0 for i in order][:n_slots]
    while len(order) < n_slots:
        order.append(order[-1] if order else 0)
    for k in range(1, len(order)):
        if order[k] == order[k - 1] and n_images > 1:
            used = set(order[max(0, k - 2): k + 2])
            order[k] = next((i for i in range(n_images) if i not in used), (order[k] + 1) % n_images)
    return order


def plan_scenes(
    image_paths: list[str],
    script: str,
    audio_duration: float,
    clip_duration: float,
    subtitle_path: str = "",
    app_config=None,
) -> list[str]:
    """Retorna a lista ordenada de imagens (uma por bloco) ou [] se não der."""
    folder = collection_for_materials(image_paths)
    if not folder:
        return []
    allowed = {os.path.abspath(p) for p in image_paths}
    images = [m for m in anime_images.collection_meta(folder) if os.path.abspath(m["caminho"]) in allowed]
    if len(images) < 2:
        logger.info("scene_matcher: coleção sem metadados de personagem; mantendo a ordem padrão")
        return []

    cues = []
    if subtitle_path and os.path.isfile(subtitle_path):
        cues = [(s, e, t) for (s, e), t in moviepy_subtitles(subtitle_path)]
    if not cues:
        cues = _cues_from_script(script, audio_duration)
    slots = _slots(cues, float(audio_duration), float(clip_duration))

    prompt = _build_prompt(images, slots, script)
    for attempt in range(2):
        try:
            response = llm._generate_response(prompt=prompt, app_config=app_config)
            if isinstance(response, str) and response.startswith("Error: "):
                raise ValueError(response)
            match = re.search(r"\[[\d\s,]*\]", llm._strip_code_fence(response or ""))
            if not match:
                raise ValueError("resposta sem lista de números")
            order = _fix_order(json.loads(match.group(0)), len(images), len(slots))
            plan = [images[i]["caminho"] for i in order]
            logger.info(
                "scene_matcher: "
                + " | ".join(f"{s['inicio']}s {images[i]['nome']}" for s, i in zip(slots, order))
            )
            return plan
        except Exception as exc:
            logger.warning(f"scene_matcher: tentativa {attempt + 1} falhou: {exc}")
    return []

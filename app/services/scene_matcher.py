"""Sincroniza as imagens de anime com a narração.

O vídeo é dividido em cenas que acompanham as frases da narração (pela
legenda .srt, ou por estimativa proporcional ao texto). Para cada cena e pedimos ao LLM qual imagem da coleção
combina: personagem citado → imagem dele; sem personagem → capa ou alguém do
mesmo contexto; algo real e específico (um ator, um lugar, uma obra) → imagem
buscada na web (web_images). O resultado é a lista ordenada de imagens, um item por bloco,
com a duração de cada cena, para montagem em modo sequencial.
"""

import json
import math
import os
import re

from loguru import logger

from app.services import anime_images, llm, web_images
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


MIN_SCENE = 1.6   # cena mais curta (s)
TARGET_SCENE = 3.0
MAX_SCENE = 4.5   # frases mais longas são divididas em cenas iguais


def _slots(cues, duration: float, clip_duration: float = TARGET_SCENE) -> list[dict]:
    """Cenas que começam e terminam junto com as frases da narração.

    Legenda por frase (Gemini): cada frase vira uma cena; frases curtas se
    juntam à seguinte e frases longas são divididas. Legenda palavra por
    palavra: as palavras são agrupadas até uma pontuação ou ~3 s.
    """
    target = max(MIN_SCENE, float(clip_duration or TARGET_SCENE))
    groups, cur = [], None
    for start, end, text in cues:
        short_phrase = (end - start) < MIN_SCENE and (end - start) >= 0.9
        if cur is None and short_phrase and groups and end - groups[-1][0] <= MAX_SCENE + 0.5:
            # Trecho curto (ex.: "calado e corajoso") fecha a frase anterior.
            groups[-1][1], groups[-1][2] = end, f"{groups[-1][2]} {text.strip()}"
            continue
        if cur is None:
            cur = [start, end, text.strip()]
        else:
            cur[1], cur[2] = end, f"{cur[2]} {text.strip()}".strip()
        length = cur[1] - cur[0]
        phrase_cue = (end - start) >= 0.9
        punct = text.strip()[-1:] in ".!?…,;:"
        if length >= MIN_SCENE and (phrase_cue or punct or length >= target):
            groups.append(cur)
            cur = None
    if cur is not None:
        if groups and cur[1] - cur[0] < MIN_SCENE:
            groups[-1][1], groups[-1][2] = cur[1], f"{groups[-1][2]} {cur[2]}"
        else:
            groups.append(cur)
    if not groups:
        groups = [[0.0, duration, ""]]

    # Contíguas do 0 até o fim do áudio (+ folga), sem buracos.
    groups[0][0] = 0.0
    for prev, nxt in zip(groups, groups[1:]):
        nxt[0] = prev[1]
    groups[-1][1] = max(groups[-1][1], duration) + 0.3

    slots = []
    for start, end, text in groups:
        parts = max(1, math.ceil((end - start) / MAX_SCENE)) if end - start > MAX_SCENE else 1
        step = (end - start) / parts
        for p in range(parts):
            slots.append({
                "bloco": len(slots),
                "inicio": round(start + p * step, 2),
                "fim": round(start + (p + 1) * step, 2),
                "fala": text + (" (continuação)" if p else ""),
            })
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
2. Se o bloco fala de algo REAL e ESPECÍFICO que não está nas imagens (uma pessoa real como um ator, dublador, autor ou músico; um lugar real; um filme, banda, música ou outra obra; um objeto ou criatura do folclore), peça uma busca na web: {{"busca": "título da página na Wikipédia em inglês", "contexto": "o que é, em 2 ou 3 palavras", "tipo": "real", "reserva": N}}. Ex.: {{"busca": "Ken Takakura", "contexto": "ator japonês", ...}}, {{"busca": "Project Serpo", "contexto": "teoria conspiratória", ...}}. Cuidado com nomes iguais aos de personagens: a busca é para a coisa REAL. N é a imagem da lista para usar se a busca falhar.
3. Para um conceito visual genérico importante para entender a fala (ex.: "disco voador", "cemitério à noite"), use {{"busca": "termo em português", "tipo": "generico", "reserva": N}}.
4. Use busca só quando ela realmente ajuda a entender o que está sendo dito; no máximo 1 em cada 3 blocos. O resto vem da lista.
5. Se não cita ninguém nem nada específico, use uma capa ou o personagem do contexto mais próximo.
6. Nunca repita a mesma imagem da lista em dois blocos seguidos; alterne com um personagem relacionado ou uma capa. Exceção: a mesma busca pode continuar no bloco seguinte (máx. 2 seguidos) se a fala ainda é sobre aquilo.
7. O bloco 0 é o gancho: escolha a imagem mais impactante para o assunto.

Responda APENAS com JSON: uma lista com {len(slots)} itens (um por bloco, na ordem), sem nenhum texto extra.
Exemplo para 5 blocos: [3, 0, {{"busca": "Ken Takakura", "contexto": "ator japonês", "tipo": "real", "reserva": 2}}, 7, 3]"""


def plan_scenes(
    image_paths: list[str],
    script: str,
    audio_duration: float,
    clip_duration: float,
    subtitle_path: str = "",
    app_config=None,
) -> list[tuple[str, float]]:
    """Lista ordenada de (imagem, duração da cena) ou [] se não der."""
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
            match = re.search(r"\[.*\]", llm._strip_code_fence(response or ""), re.S)
            if not match:
                raise ValueError("resposta sem lista")
            raw = json.loads(match.group(0))
            paths = _resolve(raw, images, slots)
            return [
                (path, round(max(1.0, slot["fim"] - slot["inicio"]), 2))
                for path, slot in zip(paths, slots)
            ]
        except Exception as exc:
            logger.warning(f"scene_matcher: tentativa {attempt + 1} falhou: {exc}")
    return []


def _resolve(raw: list, images: list[dict], slots: list[dict]) -> list[str]:
    """Troca buscas por imagens baixadas (ou pela reserva) e evita repetições."""
    raw = list(raw)[: len(slots)]
    while len(raw) < len(slots):
        raw.append(raw[-1] if raw else 0)
    fetched: dict[tuple, str] = {}
    entries = []  # (caminho, rótulo)
    for item in raw:
        if isinstance(item, dict) and item.get("busca"):
            key = (str(item["busca"]).strip(), item.get("tipo") or "real", str(item.get("contexto") or "").strip())
            if key not in fetched:
                try:
                    fetched[key] = web_images.fetch(key[0], key[1], key[2])
                except Exception as exc:
                    logger.warning(f"scene_matcher: busca '{key[0]}' falhou: {exc}")
                    fetched[key] = ""
            if fetched[key]:
                entries.append((fetched[key], f"🌐 {key[0]}"))
                continue
            item = item.get("reserva", 0)
        idx = item if isinstance(item, int) and 0 <= item < len(images) else 0
        entries.append((images[idx]["caminho"], images[idx]["nome"]))

    # Mesma imagem em blocos seguidos: troca por outra da coleção (imagem da web pode ficar 2 blocos).
    web_root = web_images.web_dir()
    for k in range(1, len(entries)):
        is_web = entries[k][0].startswith(web_root)
        repeated = entries[k][0] == entries[k - 1][0]
        third_web = is_web and k >= 2 and entries[k][0] == entries[k - 2][0]
        if repeated and (not is_web or third_web) and len(images) > 1:
            near = {e[0] for e in entries[max(0, k - 2): k + 2]}
            alt = next((m for m in images if m["caminho"] not in near), images[0])
            entries[k] = (alt["caminho"], alt["nome"])
    logger.info(
        "scene_matcher: "
        + " | ".join(f"{s['inicio']}s {label}" for s, (_, label) in zip(slots, entries))
    )
    return [path for path, _ in entries]

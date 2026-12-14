"""Editor: decide a imagem de cada cena do vídeo.

O vídeo é dividido em cenas que acompanham as frases da narração (pela
legenda .srt, ou por estimativa proporcional ao texto). O catálogo é a
coleção do anime (incluindo os personagens que o pesquisador acabou de
buscar) mais as imagens reais que ele encontrou. Para cada cena, o LLM
escolhe a imagem: quem é citado aparece; sem citação, contexto ou capa.
O plano fica em <tarefa>/scenes.json para o revisor conferir e corrigir.
"""

import json
import math
import os
import re

from loguru import logger

from app.services import anime_images, llm, researcher
from app.utils.subtitle_reader import moviepy_subtitles

SCENES_FILE = "scenes.json"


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
    target = max(0.9, float(clip_duration or TARGET_SCENE))
    # Ritmo rápido (shorts, ~2 s por cena): cenas mínimas e máximas proporcionais.
    min_scene = min(MIN_SCENE, target * 0.6)
    max_scene = max(min_scene + 0.6, min(MAX_SCENE, target * 1.5))
    groups, cur = [], None
    for start, end, text in cues:
        short_phrase = (end - start) < min_scene and (end - start) >= 0.9
        if cur is None and short_phrase and groups and end - groups[-1][0] <= max_scene + 0.5:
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
        if length >= min_scene and (phrase_cue or punct or length >= target):
            groups.append(cur)
            cur = None
    if cur is not None:
        if groups and cur[1] - cur[0] < min_scene:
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
        parts = max(1, math.ceil((end - start) / max_scene)) if end - start > max_scene else 1
        step = (end - start) / parts
        for p in range(parts):
            slots.append({
                "bloco": len(slots),
                "inicio": round(start + p * step, 2),
                "fim": round(start + (p + 1) * step, 2),
                "fala": text + (" (continuação)" if p else ""),
            })
    return slots


def build_catalog(folder: str, reais: list[dict] | None = None) -> list[dict]:
    catalog = [
        {"caminho": m["caminho"], "tipo": m.get("tipo", ""), "nome": m.get("nome", "")}
        for m in anime_images.collection_meta(folder)
    ]
    for r in reais or []:
        catalog.append({"caminho": r["caminho"], "tipo": "real", "nome": r["nome"]})
    return catalog


def _build_prompt(catalog: list[dict], slots: list[dict], script: str, notes: str = "") -> str:
    lista = "\n".join(f"{i}: {c['tipo']} - {c['nome'] or '(sem nome)'}" for i, c in enumerate(catalog))
    timeline = "\n".join(
        f"cena {s['bloco']} ({s['inicio']}-{s['fim']}s): {s['fala'] or '(sem fala)'}" for s in slots
    )
    extra = f"\nCorreções pedidas pelo revisor (obedeça):\n{notes}\n" if notes else ""
    return f"""Você é o editor de um short de anime. Escolha a imagem de cada cena.

Roteiro completo:
{script}

Imagens disponíveis (número: tipo - nome):
{lista}

Cenas (o que está sendo falado em cada uma):
{timeline}
{extra}
Regras, em ordem de prioridade:
1. Se a cena cita alguém ou algo que tem imagem na lista (personagem, lugar, arco, objeto, episódio, pessoa real, obra), USE essa imagem. Isso vale também para "ele/ela/o demônio dele" quando está claro de quem se fala.
2. Se a cena continua falando de quem foi citado na cena anterior, mostre essa pessoa de novo ou alguém diretamente ligado a ela (ex.: o demônio dela, um parente citado).
3. Sem ninguém citado: prefira uma imagem "cena" (quadro do episódio, lugar, arco) ligada ao assunto; senão a capa do anime ou um personagem ligado ao assunto. Nunca um personagem sem relação com o que está sendo dito.
4. Evite a mesma imagem em cenas seguidas, a menos que a fala continue sobre a mesma pessoa e não haja outra imagem dela.
5. A cena 0 é o gancho: a imagem mais impactante para o assunto.

Responda APENAS com JSON: uma lista com {len(slots)} números (um por cena, na ordem)."""


def _ask_editor(catalog, slots, script, notes="", app_config=None) -> list[int]:
    prompt = _build_prompt(catalog, slots, script, notes)
    for attempt in range(2):
        try:
            response = llm._generate_response(prompt=prompt, app_config=app_config)
            if isinstance(response, str) and response.startswith("Error: "):
                raise ValueError(response)
            match = re.search(r"\[[\d\s,]*\]", llm._strip_code_fence(response or ""))
            if not match:
                raise ValueError("resposta sem lista de números")
            order = [i if 0 <= i < len(catalog) else 0 for i in json.loads(match.group(0))][: len(slots)]
            while len(order) < len(slots):
                order.append(order[-1] if order else 0)
            return order
        except Exception as exc:
            logger.warning(f"editor: tentativa {attempt + 1} falhou: {exc}")
    return []


def save_plan(task_dir: str, plan: dict) -> None:
    if task_dir:
        with open(os.path.join(task_dir, SCENES_FILE), "w", encoding="utf-8") as fh:
            json.dump(plan, fh, ensure_ascii=False, indent=1)


def load_plan(task_dir: str) -> dict | None:
    try:
        with open(os.path.join(task_dir, SCENES_FILE), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def plan_to_materials(plan: dict) -> list[tuple[str, float]]:
    out = []
    for cena in plan["cenas"]:
        path = cena.get("trecho") if cena.get("trecho") and os.path.isfile(cena["trecho"]) \
            else plan["catalogo"][cena["imagem"]]["caminho"]
        out.append((path, round(max(1.0, cena["fim"] - cena["inicio"]), 2)))
    return out


def log_plan(plan: dict, who: str = "editor") -> None:
    logger.info(
        f"{who}: "
        + " | ".join(f"{c['inicio']}s {plan['catalogo'][c['imagem']]['nome']}" for c in plan["cenas"])
    )


def plan_scenes(
    image_paths: list[str],
    script: str,
    audio_duration: float,
    clip_duration: float,
    subtitle_path: str = "",
    app_config=None,
    anime: str = "",
    task_dir: str = "",
) -> list[tuple[str, float]]:
    """Pesquisa o que falta, planeja as cenas e salva o plano.

    Retorna [(imagem, duração da cena)] ou [] se não der (ordem padrão).
    """
    folder = collection_for_materials(image_paths)
    if not folder:
        return []
    anime = anime or (anime_images.collection_meta(folder) or [{}])[0].get("nome", "")
    pesquisa = researcher.research(script, anime, folder, app_config=app_config)
    catalog = build_catalog(folder, pesquisa.get("reais"))
    if len(catalog) < 2:
        logger.info("editor: coleção sem metadados; mantendo a ordem padrão")
        return []

    cues = []
    if subtitle_path and os.path.isfile(subtitle_path):
        cues = [(s, e, t) for (s, e), t in moviepy_subtitles(subtitle_path)]
    if not cues:
        cues = _cues_from_script(script, audio_duration)
    slots = _slots(cues, float(audio_duration), float(clip_duration))

    order = _ask_editor(catalog, slots, script, app_config=app_config)
    if not order:
        return []
    plan = {
        "anime": anime,
        "roteiro": script,
        "catalogo": catalog,
        "cenas": [{**s, "imagem": i} for s, i in zip(slots, order)],
        "pesquisa": pesquisa,
    }
    try:  # cenas reais dos episódios, se a biblioteca tiver o anime
        from app.services import trechos_short

        trechos_short.aplicar(plan, task_dir)
    except Exception as exc:
        logger.warning(f"editor: trechos de episódio ignorados: {exc}")
    save_plan(task_dir, plan)
    log_plan(plan)
    return plan_to_materials(plan)


def replan(plan: dict, notes: str, app_config=None) -> dict:
    """Editor refaz o plano seguindo as correções do revisor."""
    slots = [{k: c[k] for k in ("bloco", "inicio", "fim", "fala")} for c in plan["cenas"]]
    order = _ask_editor(plan["catalogo"], slots, plan["roteiro"], notes=notes, app_config=app_config)
    if not order:
        return plan
    # trechos de episódio continuam: o revisor corrige as imagens, não as cenas reais
    keep = [{k: c[k] for k in ("trecho", "trecho_ep", "trecho_clipe") if k in c} for c in plan["cenas"]]
    new = {**plan, "cenas": [{**s, "imagem": i, **t} for s, i, t in zip(slots, order, keep)]}
    log_plan(new, "editor (correção)")
    return new

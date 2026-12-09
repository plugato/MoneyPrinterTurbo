"""Produz um vídeo do Estúdio de ponta a ponta, sem interação.

Usa os mesmos padrões salvos na WebUI ([ui] do config.toml): voz, legenda,
cartela do gancho, prompt viral etc. As imagens vêm da coleção de anime do
item (baixada na hora se ainda não existir) e são sincronizadas com a
narração pelo scene_matcher dentro do task.start.
"""

import json
import re
import uuid

from loguru import logger

from app.config import config
from app.models.schema import MaterialInfo, VideoParams
from app.services import anime_images, llm
from app.services import state as sm
from app.services import task as tm

# Voz grátis usada quando a cota diária do Gemini TTS acaba.
DEFAULT_BACKUP_VOICE = "pt-BR-FranciscaNeural-Female"


def _collection_files(anime: str) -> list[str]:
    slug = anime_images.slugify(anime)
    collections = anime_images.list_collections()
    if slug not in collections:
        logger.info(f"estudio: baixando imagens de '{anime}'")
        slug, _ = anime_images.fetch_collection([anime])
        collections = anime_images.list_collections()
    return collections[slug]


def build_params(item: dict, voice_name: str | None = None) -> VideoParams:
    ui = config.ui
    bgm_type = ui.get("bgm_type") or "random"
    if bgm_type == "custom" and not ui.get("custom_bgm_file"):
        bgm_type = "random"
    files = _collection_files(item["anime"]) if item.get("anime") else []
    if not files:
        raise ValueError("sem imagens para o anime do item")
    hook = (item.get("gancho") or "").strip()
    return VideoParams(
        video_subject=item["tema"],
        video_language=ui.get("video_language") or "pt-BR",
        video_script_prompt=(
            f"Comece o vídeo com este gancho (pode ajustar levemente): {hook}" if hook else ""
        ),
        custom_system_prompt=ui.get("custom_system_prompt") or "",
        paragraph_number=int(ui.get("paragraph_number") or 1),
        video_source="local",
        video_materials=[MaterialInfo(provider="local", url=f) for f in files],
        video_aspect="9:16",
        video_fit_mode=ui.get("video_fit_mode") or "cover",
        image_motion=ui.get("image_motion") or "zoom",
        video_clip_duration=int(ui.get("video_clip_duration") or 3),
        video_concat_mode="random",
        video_transition_mode=ui.get("video_transition_mode") or "None",
        video_count=1,
        voice_name=voice_name or ui.get("voice_name") or DEFAULT_BACKUP_VOICE,
        voice_volume=float(ui.get("voice_volume") or 1.0),
        voice_rate=float(ui.get("voice_rate") or 1.0),
        bgm_type=bgm_type,
        bgm_file=ui.get("custom_bgm_file") or "",
        bgm_volume=float(ui.get("bgm_volume") or 0.2),
        subtitle_enabled=bool(ui.get("subtitle_enabled", True)),
        subtitle_position=ui.get("subtitle_position") or "bottom",
        custom_position=float(ui.get("custom_position") or 80.0),
        subtitle_display_mode=ui.get("subtitle_display_mode") or "sentence",
        subtitle_animation=ui.get("subtitle_animation") or "none",
        font_name=ui.get("font_name") or "BeVietnamPro-Bold.ttf",
        text_fore_color=ui.get("text_fore_color") or "#FFFFFF",
        font_size=int(ui.get("font_size") or 60),
        stroke_color=ui.get("stroke_color") or "#000000",
        stroke_width=float(ui.get("stroke_width") or 1.5),
        hook_card_enabled=bool(ui.get("hook_card_enabled", True)),
        n_threads=int(config.app.get("n_threads") or 4),
        skip_auto_upload=True,
    )


def _task_error(task_id: str) -> str:
    try:
        t = sm.state.get_task(task_id) or {}
    except Exception:
        t = {}
    return str(t.get("error") or "falha sem mensagem").strip()


def _looks_like_tts_error(message: str) -> bool:
    return bool(re.search(r"tts|audio|voice|quota|429|resource_exhausted", message, re.I))


def generate_metadata(item: dict, script: str) -> dict:
    """Título, descrição e hashtags para YouTube Shorts e Instagram Reels."""
    prompt = f"""Crie os textos de publicação de um short de anime para YouTube Shorts e Instagram Reels.

Anime: {item.get('anime')}
Tema: {item['tema']}
Roteiro narrado: {script[:2500]}

Regras:
- titulo: até 70 caracteres, curiosidade forte, sem clickbait mentiroso, pode ter 1 emoji no fim.
- descricao: 2 frases curtas que complementam o título + uma pergunta para gerar comentários.
- tags: 6 a 10 hashtags sem o símbolo #, misturando o nome do anime, personagens citados e termos amplos (anime, otaku, shorts).
- Português do Brasil.

Responda APENAS com JSON: {{"titulo": "...", "descricao": "...", "tags": ["...", "..."]}}"""
    try:
        response = llm._generate_response(prompt=prompt)
        match = re.search(r"\{.*\}", llm._strip_code_fence(response or ""), re.S)
        data = json.loads(match.group(0)) if match else {}
    except Exception as exc:
        logger.warning(f"estudio: metadados falharam: {exc}")
        data = {}
    tags = [re.sub(r"[^\w]", "", t, flags=re.UNICODE) for t in data.get("tags") or []]
    return {
        "titulo": (data.get("titulo") or item["tema"])[:100],
        "descricao": data.get("descricao") or item["tema"],
        "tags": [t for t in tags if t][:12],
    }


def produce(item: dict) -> dict:
    """Gera o vídeo do item. Retorna campos para gravar no banco."""
    task_id = f"estudio-{item['id']}-{uuid.uuid4().hex[:6]}"
    result = tm.start(task_id, build_params(item))
    used_backup = False
    if not (result or {}).get("videos"):
        error = _task_error(task_id)
        backup = config.app.get("estudio_backup_voice", DEFAULT_BACKUP_VOICE)
        if backup and _looks_like_tts_error(error):
            logger.warning(f"estudio: voz principal falhou ({error}); tentando voz reserva {backup}")
            task_id = f"estudio-{item['id']}-{uuid.uuid4().hex[:6]}"
            result = tm.start(task_id, build_params(item, voice_name=backup))
            used_backup = True
        if not (result or {}).get("videos"):
            raise RuntimeError(_task_error(task_id))

    video_path = result["videos"][0]
    script = str(result.get("script") or "")
    meta = generate_metadata(item, script)
    return {
        "task_id": task_id,
        "video_path": video_path,
        "roteiro": script,
        "titulo": meta["titulo"],
        "descricao": meta["descricao"],
        "tags": meta["tags"],
        "extra": {**(item.get("extra") or {}), "voz_reserva": used_backup},
    }

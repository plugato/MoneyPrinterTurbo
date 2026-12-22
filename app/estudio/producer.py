"""Produz um vídeo do Estúdio de ponta a ponta, sem interação.

Usa os mesmos padrões salvos na WebUI ([ui] do config.toml): voz, legenda,
cartela do gancho, prompt viral etc. As imagens vêm da coleção de anime do
item (baixada na hora se ainda não existir) e são sincronizadas com a
narração pelo scene_matcher dentro do task.start.
"""

import copy
import json
import math
import os
import re
import shutil
import uuid

from loguru import logger
from moviepy import AudioFileClip

from app.config import config
from app.estudio import bordao, fecho, relevancia, roteiro_local, trava_audio
from app.models.schema import MaterialInfo, VideoAspect, VideoParams
from app.services import (
    anime_images, hook_card, llm, quadro_escuro, reviewer, scene_matcher, script_editor, slideshow, video,
)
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


def _ritmo(item: dict) -> int:
    """Segundos por cena. Anime com clipes reais corta a ~1 s (estilo edit de anime);
    com imagens paradas fica no ritmo antigo (estudio_short_cena, 2 s)."""
    base = int(config.app.get("estudio_short_cena", 2))
    try:
        from app.services import trechos_short

        if item.get("anime") and trechos_short.clipes(item["anime"]):
            return max(1, int(config.app.get("estudio_short_cena_clipes", 1)))
    except Exception as exc:
        logger.warning(f"estudio: ritmo dos clipes ignorado: {exc}")
    return base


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
        # Shorts do Estúdio: uma cena a cada ~2 s (estudio_short_cena no config.toml).
        video_clip_duration=_ritmo(item),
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
        subtitle_highlight=bool(config.app.get("estudio_legenda_destaque", True)),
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
    titulo = data.get("titulo") or item["tema"]
    parte = int((item.get("extra") or {}).get("parte") or 1)
    if parte > 1 and f"parte {parte}" not in titulo.lower():
        titulo = f"{titulo} (Parte {parte})"
    return {
        "titulo": titulo[:100],
        "descricao": data.get("descricao") or item["tema"],
        "tags": [t for t in tags if t][:12],
    }


def rerender(task_dir: str, params: VideoParams, plan: dict) -> str:
    """Remonta o vídeo com um novo plano de cenas, reaproveitando voz e legenda."""
    materials = scene_matcher.plan_to_materials(plan)
    hook_file = os.path.join(task_dir, hook_card.HOOK_FILE)
    if params.hook_card_enabled and not (params.hook_text or "").strip() and os.path.isfile(hook_file):
        with open(hook_file, encoding="utf-8") as fh:
            params.hook_text = fh.read().strip()
    audio = os.path.join(task_dir, "audio.mp3")
    combined = os.path.join(task_dir, "combined-rev.mp4")
    final_tmp = os.path.join(task_dir, "final-rev.mp4")
    if slideshow.supports([p for p, _ in materials]):
        clip = AudioFileClip(audio)
        try:
            total = clip.duration
        finally:
            clip.close()
        slideshow.render(materials, combined, size=VideoAspect(params.video_aspect).to_resolution(), total=total)
    else:
        pre = video.preprocess_video(
            [MaterialInfo(provider="local", url=p) for p, _ in materials],
            clip_duration=params.video_clip_duration,
            image_motion=params.image_motion,
            durations=[d for _, d in materials],
        )
        video.combine_videos(
            combined, [m.url for m in pre], audio,
            video_aspect=params.video_aspect, video_fit_mode=params.video_fit_mode,
            video_concat_mode="sequential", video_transition_mode=params.video_transition_mode,
            max_clip_duration=math.ceil(max(d for _, d in materials)), threads=params.n_threads or 2,
        )
    video.generate_video(
        combined, os.path.join(task_dir, "audio.mp3"), os.path.join(task_dir, "subtitle.srt"),
        final_tmp, params,
    )
    final = os.path.join(task_dir, "final-1.mp4")
    os.replace(final_tmp, final)
    scene_matcher.save_plan(task_dir, plan)
    return final


def _correcao_ajudou(plan: dict, new_plan: dict, segundo: dict) -> bool:
    """A correção vale se pelo menos uma cena trocada deixou de ser apontada pelo revisor.

    Só as cenas trocadas entram na conta: o revisor é ruidoso (a mesma imagem sai apontada numa
    rodada e não na seguinte), então cenas que ninguém mexeu e aparecem como novas, ou a nota geral
    oscilando, não podem desfazer uma troca boa. As trocadas são as apontadas pelo revisor que o editor
    mudou e as de trecho escuro corrigidas por medição (quadro_escuro).
    """
    trocadas = {k for k, (antiga, nova) in enumerate(zip(plan["cenas"], new_plan["cenas"])) if antiga != nova}
    ainda_ruins = {c.get("cena") for c in segundo.get("cenas_erradas") or []} & trocadas
    return len(ainda_ruins) < len(trocadas)


def review_and_fix(task_id: str, params: VideoParams, video_path: str, ask=None) -> dict:
    """Revisor olha o vídeo; se houver cenas erradas, editor corrige e remonta.
    `ask` troca o revisor visual (padrão: Claude); ver reviewer.review."""
    task_dir = os.path.dirname(video_path)
    plan = scene_matcher.load_plan(task_dir)
    if not plan:
        return {}
    equipe = {"pesquisa": plan.get("pesquisa") or {}}
    try:
        first = reviewer.review(video_path, plan, ask)
    except Exception as exc:
        logger.warning(f"estudio: revisor falhou: {exc}")
        return {**equipe, "revisao": {"erro": str(exc)[:300]}}
    equipe["revisao_inicial"] = first
    wrong = first.get("cenas_erradas") or []
    # Trecho sem relação com a fala e trecho escuro são defeitos medidos, não opinião: corrige mesmo que
    # o revisor não os aponte. (Trocar a imagem não adianta nessas cenas: o trecho tem prioridade.)
    base = copy.deepcopy(plan)
    try:
        # Trecho sem relação com a fala/tema (o clipe é do anime, mas não do que se diz) sai primeiro:
        # a cena volta à imagem do catálogo; depois, dos que ficaram, os escuros.
        fora = relevancia.corrigir(base, params.video_subject)
        escuros = quadro_escuro.corrigir(base)
    except Exception as exc:
        logger.warning(f"estudio: validação dos trechos falhou: {exc}")
        base, fora, escuros = copy.deepcopy(plan), [], []
    equipe["trechos_resumo"] = {"cenas": len(plan["cenas"]), "fora": len(fora)}
    if fora:
        equipe["trechos_fora_do_tema"] = fora
    if escuros:
        equipe["quadros_escuros"] = escuros
    if not wrong and not escuros and not fora:
        equipe["revisao"] = first
        return equipe

    new_plan = base
    if wrong:
        new_plan = scene_matcher.replan(base, reviewer.notes_for_editor(plan, first))
        # Só as cenas apontadas podem mudar; o resto fica como está (já com os escuros corrigidos).
        flagged = {w["cena"] for w in wrong}
        new_plan["cenas"] = [
            novo if k in flagged else antigo
            for k, (antigo, novo) in enumerate(zip(base["cenas"], new_plan["cenas"]))
        ]
    if new_plan["cenas"] == plan["cenas"]:
        equipe["revisao"] = first
        return equipe
    backup = video_path + ".v1"
    shutil.copyfile(video_path, backup)
    try:
        rerender(task_dir, params, new_plan)
        second = reviewer.review(video_path, new_plan, ask)
        if not _correcao_ajudou(plan, new_plan, second):
            logger.info("estudio: correção não melhorou; voltando para a primeira versão")
            os.replace(backup, video_path)
            scene_matcher.save_plan(task_dir, plan)
            equipe["revisao"] = first
            equipe["correcao_descartada"] = True
        else:
            equipe["correcoes"] = len(new_plan["cenas"]) - sum(
                a == b for a, b in zip(plan["cenas"], new_plan["cenas"])
            )
            equipe["revisao"] = second
    except Exception as exc:
        logger.warning(f"estudio: correção falhou, mantendo a primeira versão: {exc}")
        if os.path.isfile(backup):
            os.replace(backup, video_path)
        scene_matcher.save_plan(task_dir, plan)
        equipe["revisao"] = first
        equipe["erro_correcao"] = str(exc)[:300]
    finally:
        if os.path.isfile(backup):
            os.remove(backup)
    return equipe


def _com_shion(video_path: str) -> bool:
    """Põe a narradora do canal (Shion) no canto do short. Desliga com
    estudio_avatar = false no config.toml. Se falhar, o vídeo segue sem ela."""
    from app.explicador import avatar

    if not config.app.get("estudio_avatar", True) or not avatar.disponivel():
        return False
    task_dir = os.path.dirname(video_path)
    tmp = video_path + ".shion.mp4"
    try:
        avatar.aplicar(video_path, os.path.join(task_dir, "audio.mp3"), os.path.join(task_dir, "subtitle.srt"), tmp)
        os.replace(tmp, video_path)
        return True
    except Exception as exc:
        logger.warning(f"estudio: não consegui pôr a Shion no vídeo: {exc}")
        if os.path.isfile(tmp):
            os.remove(tmp)
        return False


class TemaBarrado(RuntimeError):
    """O tema exige mostrar o que os clipes da biblioteca não têm: nem vale gastar roteiro e narração."""


def _validar_tema(item: dict) -> dict:
    """Barra o tema que os clipes não ilustram (ver relevancia.tema_ilustravel). O veredito fica em
    extra.tema_validado: temas já validados na pauta, ou numa tentativa anterior, não repetem a conta."""
    anterior = (item.get("extra") or {}).get("tema_validado")
    if isinstance(anterior, dict) and anterior.get("ok") and anterior.get("validado"):
        return anterior
    veredito = relevancia.tema_ilustravel(item.get("anime") or "", item["tema"], item.get("gancho") or "")
    if not veredito["ok"]:
        raise TemaBarrado(veredito["motivo"])
    return veredito


def produce(item: dict) -> dict:
    """Gera o vídeo do item. Retorna campos para gravar no banco."""
    tema_validado = _validar_tema(item)
    task_id = f"estudio-{item['id']}-{uuid.uuid4().hex[:6]}"
    params = build_params(item)
    # Reescrita pedida pela auto-revisão: o roteirista e o Qwen4 recebem o que o revisor criticou.
    notas = str((item.get("extra") or {}).get("notas_revisor") or "").strip()
    if notas:
        params.video_script_prompt = f"{params.video_script_prompt} Correções pedidas pelo revisor: {notas}".strip()
    # Roteirista escreve, revisor de roteiro corrige; só então vem a narração.
    rascunho = llm.generate_script(
        video_subject=params.video_subject,
        language=params.video_language,
        paragraph_number=params.paragraph_number,
        video_script_prompt=params.video_script_prompt,
        custom_system_prompt=params.custom_system_prompt,
    )
    if not rascunho:
        raise RuntimeError("o roteirista não conseguiu escrever o roteiro")
    roteiro, revisao_roteiro = script_editor.review_script(rascunho, item["tema"], item.get("anime", ""))
    roteiro, revisao_local = roteiro_local.melhorar(roteiro, item["tema"], item.get("anime", ""), notas)
    roteiro = fecho.aplicar(bordao.aplicar(roteiro), str(item["id"]))
    params.video_script = roteiro
    result = tm.start(task_id, params)
    used_backup = False
    if not (result or {}).get("videos"):
        error = _task_error(task_id)
        backup = config.app.get("estudio_backup_voice", DEFAULT_BACKUP_VOICE)
        if backup and _looks_like_tts_error(error):
            logger.warning(f"estudio: voz principal falhou ({error}); tentando voz reserva {backup}")
            task_id = f"estudio-{item['id']}-{uuid.uuid4().hex[:6]}"
            params = build_params(item, voice_name=backup)
            params.video_script = roteiro
            result = tm.start(task_id, params)
            used_backup = True
        if not (result or {}).get("videos"):
            raise RuntimeError(_task_error(task_id))

    video_path = result["videos"][0]
    script = str(result.get("script") or "")
    trava_audio.garantir(video_path, script)  # vídeo com a instrução de voz lida nem chega à revisão
    equipe = review_and_fix(task_id, params, video_path)
    equipe["avatar"] = _com_shion(video_path)
    equipe["roteiro"] = {**revisao_roteiro, "rascunho": rascunho}
    equipe["roteiro_local"] = revisao_local
    meta = generate_metadata(item, script)
    return {
        "task_id": task_id,
        "video_path": video_path,
        "roteiro": script,
        "titulo": meta["titulo"],
        "descricao": meta["descricao"],
        "tags": meta["tags"],
        "extra": {**(item.get("extra") or {}), "voz_reserva": used_backup, "equipe": equipe,
                  "tema_validado": tema_validado},
    }

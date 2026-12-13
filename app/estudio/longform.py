"""Vídeo longo (8-12 min, horizontal) no formato "ensaio em lista".

Gancho → 8 a 12 pontos numerados (cada um com episódio e minuto) → fechamento.
Cada ponto vira um capítulo do YouTube. As cenas usam, nesta ordem:
1. trechos dos episódios da biblioteca (storage/episodios/<anime>/), achados
   pela legenda e cortados sem o áudio original;
2. imagens: quadro do episódio na wiki, lugares/objetos/personagens citados,
   coleção do anime (algumas animadas pelo ComfyUI, se ligado).

Fluxo: pesquisa na wiki → roteiro (JSON) → narração em partes → plano de
cenas → cortes → render → música → miniatura. Arquivos em storage/tasks/<id>/.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
import time
import uuid

from loguru import logger
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app.config import config
from app.estudio import bordao, miniatura, producer
from app.services import anime_images, episodes, fandom, llm, researcher, scene_matcher, slideshow, video, voice
from app.utils import utils

SIZE = (1920, 1080)
PART_CHARS = 2200  # ~2,5 min de fala por pedido de voz (menos pedidos = menos cota)
MAX_FOOTAGE = 12.0  # trecho contínuo mais longo (s)
TIPO = "longo"


def is_long(item: dict) -> bool:
    return (item.get("extra") or {}).get("tipo") == TIPO


# ------------------------------------------------------------- helpers LLM
def _ask_json(prompt: str, kind: str = "{"):
    pattern = r"\{.*\}" if kind == "{" else r"\[.*\]"
    last = None
    for _ in range(2):
        resp = llm._generate_response(prompt=prompt)
        if isinstance(resp, str) and resp.startswith("Error: "):
            last = resp
            continue
        m = re.search(pattern, llm._strip_code_fence(resp or ""), re.S)
        try:
            return json.loads(m.group(0)) if m else None
        except ValueError as exc:
            last = exc
    raise RuntimeError(f"resposta inválida do modelo: {last}")


# ---------------------------------------------------------------- pesquisa
def research_notes(anime: str, tema: str, wiki: str) -> str:
    if not wiki:
        return ""
    try:
        titles = _ask_json(f"""Vou escrever um vídeo sobre o anime {anime}: "{tema}".
Quais páginas da wiki Fandom do anime (títulos em inglês, como estão na wiki) devo ler para
ter os fatos certos? Inclua personagens, arcos e páginas de episódio ("Episode 20") relevantes.
Responda APENAS com JSON: uma lista de até 7 títulos.""", "[") or []
    except Exception as exc:
        logger.warning(f"longo: pesquisa sem títulos: {exc}")
        titles = []
    notes = []
    for t in titles[:7]:
        try:
            found, text = fandom.page_text(wiki, str(t))
        except Exception:
            continue
        if text:
            notes.append(f"### {found}\n{text}")
    logger.info(f"longo: pesquisa leu {len(notes)} páginas da wiki")
    return "\n\n".join(notes)


def _ranges(nums: list[int]) -> str:
    out, start, prev = [], None, None
    for n in sorted(nums):
        if start is None:
            start = prev = n
        elif n == prev + 1:
            prev = n
        else:
            out.append(f"{start}-{prev}" if start != prev else str(start))
            start = prev = n
    if start is not None:
        out.append(f"{start}-{prev}" if start != prev else str(start))
    return ", ".join(out)


def write_script(item: dict, notes: str, have_eps: list[int]) -> dict:
    eps_line = (f"Episódios que temos em vídeo (prefira momentos deles): {_ranges(have_eps)}"
                if have_eps else "Não temos os episódios em vídeo; cite mesmo assim episódio e minuto quando souber.")
    prompt = f"""Você é roteirista de um canal brasileiro de anime no YouTube. Escreva o roteiro de um vídeo
LONGO (9 a 11 minutos de narração, 1600 a 1900 palavras — conte as palavras) no formato ensaio em lista.

Anime: {item.get('anime')}
Tema: {item['tema']}
Gancho sugerido: {item.get('gancho') or '(crie um)'}
{eps_line}

Material da wiki (use para acertar fatos, nomes e episódios):
{notes[:24000] or '(sem material; use só o que tem certeza)'}

Estrutura:
- gancho: 2-4 frases que prendem e prometem o que o vídeo entrega (ex.: "Fui atrás de cada pista,
  episódio por episódio, e separei 15 coisas que o anime mostrou e quase ninguém percebeu").
- itens: 10 a 13 pontos numerados, em ordem crescente de impacto. Cada um tem título curto
  (até 5 palavras, vira capítulo do YouTube) e narração de 110 a 150 palavras, falada, natural,
  em português do Brasil, que diga o episódio ("no episódio 20...") quando fizer sentido.
  Teoria da fandom é dita como teoria.
- fechamento: 2-4 frases com conclusão forte e convite para comentar/inscrever.
- momentos: para o gancho e cada item, 1 a 3 cenas do anime que mostram o que está sendo dito:
  episódio (número absoluto do anime), minuto aproximado (ou null), o que aparece na tela e a
  fala de algum personagem nesse momento, se houver (como na legenda; null se não souber).
  Não invente episódio: se não souber, use null.
- Só fatos reais. Não repita a numeração dentro da narração do item ("Número 1" é dispensável).

Responda APENAS com JSON:
{{"titulo": "título do vídeo, até 70 caracteres, mistério forte",
 "miniatura_texto": "2 a 4 palavras em MAIÚSCULAS para a miniatura",
 "descricao": "2-3 frases para a descrição do YouTube",
 "aviso_spoiler": "ex.: Spoilers do anime inteiro e do mangá até o cap. 350 (ou vazio)",
 "tags": ["8 a 12 tags sem #"],
 "gancho": {{"narracao": "...", "momentos": [{{"episodio": 20, "minuto": 12.5, "tela": "...", "fala": "..."}}]}},
 "itens": [{{"titulo": "...", "narracao": "...", "teoria": false, "momentos": [...]}}],
 "fechamento": {{"narracao": "..."}},
 "fontes": ["episódios 1, 20 e 86", "mangá caps. 268 e 331", "wiki ..."]}}"""
    data = _ask_json(prompt)
    if not data or not data.get("itens") or not (data.get("gancho") or {}).get("narracao"):
        raise RuntimeError("o roteirista não devolveu um roteiro longo válido")
    return data


def sections_of(script: dict) -> list[dict]:
    secs = [{"titulo": script.get("titulo_intro") or "Introdução", "narracao": script["gancho"]["narracao"],
             "momentos": script["gancho"].get("momentos") or []}]
    for n, it in enumerate(script["itens"], 1):
        secs.append({"titulo": f"{n} · {it.get('titulo', '').strip()}", "narracao": it["narracao"],
                     "momentos": it.get("momentos") or []})
    fim = (script.get("fechamento") or {}).get("narracao")
    if fim:
        secs.append({"titulo": "Conclusão", "narracao": fim, "momentos": []})
    return secs


# ------------------------------------------------------------------- voz
def narrate(secs: list[dict], task_dir: str, voice_name: str) -> tuple[str, list, list[tuple[float, float]], float]:
    """Narra em partes. Retorna (áudio, falas [(ini, fim, texto)], tempos das seções, duração)."""
    from pydub import AudioSegment

    parts, cur = [], []
    for i, s in enumerate(secs):
        if cur and sum(len(secs[k]["narracao"]) for k in cur) + len(s["narracao"]) > PART_CHARS:
            parts.append(cur)
            cur = []
        cur.append(i)
    if cur:
        parts.append(cur)

    rate = float(config.ui.get("voice_rate") or 1.0)
    vol = float(config.ui.get("voice_volume") or 1.0)
    gap = 350  # ms entre partes
    audio = AudioSegment.silent(duration=0)
    cues, times = [], [(0.0, 0.0)] * len(secs)
    # O Gemini gasta cota a cada tentativa; a voz grátis (Edge) às vezes devolve
    # "sem áudio" e funciona logo depois, então insiste mais nela, com espera.
    tries = 2 if voice_name.lower().startswith("gemini") else 4

    def synth(idxs: list[int], tag: str):
        text = "\n\n".join(secs[i]["narracao"].strip() for i in idxs)
        path = os.path.join(task_dir, f"voz-{tag}.mp3")
        for attempt in range(tries):
            if os.path.isfile(path):
                os.remove(path)
            sub = voice.tts(text=text, voice_name=voice_name, voice_rate=rate, voice_file=path, voice_volume=vol)
            if sub is not None and os.path.isfile(path) and os.path.getsize(path) > 1000:
                seg = AudioSegment.from_file(path)
                os.remove(path)
                return seg
            if attempt < tries - 1:
                time.sleep(10 * (attempt + 1))
        return None

    # Uma parte bloqueada (o Gemini às vezes recusa por "segurança") é refeita
    # seção por seção antes de desistir da voz.
    final_parts: list[tuple[list[int], object]] = []
    for k, idxs in enumerate(parts):
        seg = synth(idxs, str(k))
        if seg is not None:
            final_parts.append((idxs, seg))
            continue
        if len(idxs) == 1:
            raise RuntimeError(f"voz falhou na parte {k + 1}/{len(parts)}")
        logger.info(f"longo: parte {k + 1} recusada; narrando seção por seção")
        for i in idxs:
            seg = synth([i], f"{k}-{i}")
            if seg is None:
                raise RuntimeError(f"voz falhou na seção {secs[i]['titulo']}")
            final_parts.append(([i], seg))

    for idxs, seg in final_parts:
        offset = len(audio) / 1000.0
        dur = len(seg) / 1000.0
        total_chars = sum(len(secs[i]["narracao"]) for i in idxs) or 1
        t = offset
        for i in idxs:  # seções e frases distribuídas pelo tamanho do texto
            d = dur * len(secs[i]["narracao"]) / total_chars
            times[i] = (t, t + d)
            cues += [(a + t, b + t, txt) for a, b, txt in scene_matcher._cues_from_script(secs[i]["narracao"], d)]
            t += d
        audio += seg + AudioSegment.silent(duration=gap)
    out = os.path.join(task_dir, "audio.mp3")
    audio.export(out, format="mp3", bitrate="192k")
    return out, cues, times, len(audio) / 1000.0


# --------------------------------------------------------- momentos/trechos
def locate_moments(anime: str, secs: list[dict]) -> dict[str, dict]:
    """{id do momento: {arquivo, inicio, episodio}} para os episódios que temos."""
    lib = episodes.find_anime(anime)
    eps = (lib or {}).get("episodios") or {}
    wanted: dict[int, list[tuple[str, dict]]] = {}
    for si, s in enumerate(secs):
        for mi, m in enumerate(s["momentos"]):
            try:
                ep = int(m.get("episodio"))
            except (TypeError, ValueError):
                continue
            if ep in eps:
                wanted.setdefault(ep, []).append((f"{si}.{mi}", m))
    found = {}
    for ep, moms in wanted.items():
        path = eps[ep]
        subs, origem = episodes.subtitles(path)
        if not subs:
            for mid, m in moms:
                if m.get("minuto") is not None:
                    found[mid] = {"arquivo": path, "inicio": float(m["minuto"]) * 60, "episodio": ep, "aprox": True}
            continue
        lines = "\n".join(f"{i}: [{int(a // 60)}:{int(a % 60):02d}] {t}" for i, (a, _, t) in enumerate(subs))
        pedidos = "\n".join(
            f"{mid}: minuto ~{m.get('minuto')} | tela: {m.get('tela') or m.get('descricao') or ''} | fala: {m.get('fala') or '-'}"
            for mid, m in moms)
        try:
            pick = _ask_json(f"""Legenda do episódio {ep} de {anime} (número: [mm:ss] fala):
{lines[:60000]}

Para cada momento abaixo, diga o número da linha da legenda em que ele acontece (a fala ou o que está
na tela, perto do minuto indicado). Use -1 se não achar.
{pedidos}

Responda APENAS com JSON: {{"id do momento": número da linha}}""") or {}
        except Exception as exc:
            logger.warning(f"longo: não localizei momentos do ep {ep}: {exc}")
            pick = {}
        for mid, m in moms:
            try:
                li = int(pick.get(mid, -1))
            except (TypeError, ValueError):
                li = -1
            if 0 <= li < len(subs):
                found[mid] = {"arquivo": path, "inicio": max(0.0, subs[li][0] - 0.4), "episodio": ep}
            elif m.get("minuto") is not None:
                found[mid] = {"arquivo": path, "inicio": float(m["minuto"]) * 60, "episodio": ep, "aprox": True}
        logger.info(f"longo: ep {ep} ({origem}): {sum(1 for mid, _ in moms if mid in found)}/{len(moms)} momentos")
    return found


def _section_of(t: float, times: list[tuple[float, float]]) -> int:
    for i, (a, b) in enumerate(times):
        if a <= t < b:
            return i
    return len(times) - 1


def plan_scenes(item: dict, secs: list[dict], cues, times, total: float, task_dir: str,
                folder: str, wiki: str, script_text: str) -> tuple[list[tuple[str, float]], dict]:
    slots = scene_matcher._slots(cues, total, 3.0)
    for s in slots:
        s["secao"] = _section_of((s["inicio"] + s["fim"]) / 2, times)
    found = locate_moments(item.get("anime", ""), secs)

    # 1) trechos: os momentos achados de cada seção dividem os blocos dela.
    use: dict[int, tuple] = {}
    for si, sec in enumerate(secs):
        moms = [found[f"{si}.{mi}"] for mi in range(len(sec["momentos"])) if f"{si}.{mi}" in found]
        mine = [k for k, s in enumerate(slots) if s["secao"] == si]
        if not moms or not mine:
            continue
        per = max(1, math.ceil(len(mine) / len(moms)))
        for g, mom in enumerate(moms):
            group = mine[g * per:(g + 1) * per]
            played = 0.0
            for k in group:
                d = slots[k]["fim"] - slots[k]["inicio"]
                if played + d > MAX_FOOTAGE:
                    break
                use[k] = ("trecho", f"{si}.{g}", mom, played)
                played += d

    # 2) imagens para o resto: editor com coleção + pesquisa + quadros de episódio da wiki.
    pesquisa = researcher.research(script_text, item.get("anime", ""), folder)
    cited = sorted({int(m["episodio"]) for s in secs for m in s["momentos"]
                    if str(m.get("episodio") or "").isdigit()})
    for ep in cited[:20]:
        label = f"Episódio {ep}"
        if any(m.get("nome") == label for m in anime_images.collection_meta(folder)):
            continue
        try:
            hits = fandom.images(wiki, f"Episode {ep}", 1) if wiki else []
            if hits:
                researcher._add_to_collection(folder, label, hits[0][1], tipo="cena", fonte="wiki")
        except Exception as exc:
            logger.info(f"longo: sem quadro do episódio {ep}: {exc}")
    catalog = scene_matcher.build_catalog(folder, pesquisa.get("reais"))
    rest = [k for k in range(len(slots)) if k not in use]
    order = []
    if rest:
        ask = []
        for n, k in enumerate(rest):
            s = dict(slots[k])
            sec = secs[s["secao"]]
            hint = "; ".join(f"ep {m.get('episodio')}: {m.get('tela') or ''}" for m in sec["momentos"])
            s["bloco"] = n
            s["fala"] = f"[{sec['titulo']}] {s['fala']}" + (f" (cenas: {hint})" if hint else "")
            ask.append(s)
        order = scene_matcher._ask_editor(catalog, ask, script_text)
        if not order:
            order = [k % max(1, len(catalog)) for k in range(len(rest))]
    for n, k in enumerate(rest):
        use[k] = ("imagem", catalog[order[n]]["caminho"])

    # 3) junta blocos seguidos da mesma fonte e corta os trechos.
    clips_dir = os.path.join(task_dir, "trechos")
    os.makedirs(clips_dir, exist_ok=True)
    scenes, groups = [], []
    for k, s in enumerate(slots):
        u = use[k]
        key = u[:2] if u[0] == "trecho" else u
        d = s["fim"] - s["inicio"]
        if groups and groups[-1]["key"] == key:
            groups[-1]["dur"] += d
        else:
            groups.append({"key": key, "u": u, "dur": d})
    n_trechos = 0
    for g in groups:
        u = g["u"]
        if u[0] == "imagem":
            scenes.append((u[1], round(g["dur"], 3)))
            continue
        mom, played = u[2], u[3]
        start = mom["inicio"] + played
        name = hashlib.md5(f"{mom['arquivo']}|{start:.2f}|{g['dur']:.2f}".encode()).hexdigest()[:14]
        out = os.path.join(clips_dir, f"{name}.mp4")
        try:
            if not os.path.isfile(out):
                episodes.cut(mom["arquivo"], start, g["dur"] + slideshow.CROSSFADE + 0.2, out, SIZE)
            scenes.append((out, round(g["dur"], 3)))
            n_trechos += 1
        except Exception as exc:
            logger.warning(f"longo: corte falhou ({exc}); usando imagem")
            scenes.append((catalog[0]["caminho"], round(g["dur"], 3)))
    info = {"trechos": n_trechos, "imagens": len(scenes) - n_trechos,
            "momentos_achados": len(found),
            "episodios_citados_sem_video": [e for e in cited
                                            if e not in (episodes.find_anime(item.get("anime", "")) or {}).get("episodios", {})],
            "pesquisa": pesquisa}
    return scenes, info


# ------------------------------------------------------------ montagem
def _recover_card(im: Image.Image) -> Image.Image:
    """Recorta a imagem nítida colada sobre o fundo desfocado (quadros em pé antigos)."""
    import numpy as np

    g = np.asarray(im.convert("L"), dtype=np.int16)
    edges = np.abs(np.diff(g, axis=1))[:-1, :] + np.abs(np.diff(g, axis=0))[:, :-1]
    sharp = edges > 18  # o fundo desfocado quase não tem bordas
    cols = np.where(sharp.mean(axis=0) > 0.02)[0]
    rows = np.where(sharp.mean(axis=1) > 0.02)[0]
    if len(cols) < 50 or len(rows) < 50:
        return im
    box = (int(cols[0]), int(rows[0]), int(cols[-1]) + 2, int(rows[-1]) + 2)
    if (box[2] - box[0]) * (box[3] - box[1]) > 0.9 * im.width * im.height:
        return im
    return im.crop(box)


def landscape_frame(path: str, out_dir: str) -> str:
    """Quadro 1920x1080 para uma imagem da coleção (que é montada em pé).

    Com o original guardado: imagem inteira sobre fundo desfocado dela mesma.
    Sem ele (imagens antigas): o quadro em pé inteiro, centralizado, sobre o
    mesmo fundo desfocado, em vez de cortar e ampliar o meio.
    """
    W, H = SIZE
    orig = path + anime_images.ORIG_SUFFIX
    src = orig if os.path.isfile(orig) else path
    key = hashlib.md5(f"{os.path.abspath(src)}|{os.path.getsize(src)}".encode()).hexdigest()[:14]
    out = os.path.join(out_dir, f"{key}.jpg")
    if os.path.isfile(out):
        return out
    im = Image.open(src).convert("RGB")
    if src != orig:
        im = _recover_card(im)
    scale = max(W / im.width, H / im.height)
    bg = im.resize((math.ceil(im.width * scale), math.ceil(im.height * scale)))
    bg = bg.crop(((bg.width - W) // 2, (bg.height - H) // 2, (bg.width - W) // 2 + W, (bg.height - H) // 2 + H))
    from PIL import ImageEnhance

    bg = ImageEnhance.Brightness(bg.filter(ImageFilter.GaussianBlur(40))).enhance(0.5)
    limit_w, limit_h = W * 0.92, H * 0.94
    f = min(limit_w / im.width, limit_h / im.height, 3.0)
    fg = im.resize((int(im.width * f), int(im.height * f)), Image.Resampling.LANCZOS)
    bg.paste(fg, ((W - fg.width) // 2, (H - fg.height) // 2))
    os.makedirs(out_dir, exist_ok=True)
    bg.save(out, quality=92)
    return out


def mux(video_path: str, audio: str, total: float, out: str) -> str:
    bgm = video.get_bgm_file(bgm_type=config.ui.get("bgm_type") or "random", bgm_file=config.ui.get("custom_bgm_file") or "")
    vol = float(config.app.get("longo_bgm_volume", 0.10) or 0.10)
    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-i", video_path, "-i", audio]
    if bgm and os.path.isfile(bgm):
        cmd += ["-stream_loop", "-1", "-i", bgm, "-filter_complex",
                f"[2:a]volume={vol},afade=t=out:st={max(0.0, total - 4):.2f}:d=4[b];"
                f"[1:a][b]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]",
                "-map", "0:v", "-map", "[a]"]
    else:
        cmd += ["-map", "0:v", "-map", "1:a"]
    cmd += ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-t", f"{total:.2f}", "-movflags", "+faststart", out]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg (áudio) falhou: {r.stderr[-400:]}")
    return out


def _ts(sec: float) -> str:
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    return f"{h}:{rem // 60:02d}:{rem % 60:02d}" if h else f"{rem // 60}:{rem % 60:02d}"


def chapters(secs: list[dict], times: list[tuple[float, float]]) -> list[tuple[str, str]]:
    out = []
    for s, (a, _) in zip(secs, times):
        if out and a - _to_sec(out[-1][0]) < 10:
            continue  # YouTube exige capítulos de 10 s ou mais
        out.append((_ts(a if out else 0), s["titulo"]))
    return out


def _to_sec(ts: str) -> int:
    parts = [int(p) for p in ts.split(":")]
    return sum(p * 60 ** i for i, p in enumerate(reversed(parts)))


def description(script: dict, anime: str, chaps: list[tuple[str, str]]) -> str:
    parts = [script.get("descricao", "").strip()]
    if script.get("aviso_spoiler"):
        parts.append(f"⚠️ {script['aviso_spoiler'].strip()}")
    parts.append("Capítulos:\n" + "\n".join(f"{t} {name}" for t, name in chaps))
    if script.get("fontes"):
        parts.append("Fontes: " + "; ".join(str(f) for f in script["fontes"]))
    parts.append(f"Créditos: {anime} © autores, editoras e estúdios originais. "
                 "Trechos curtos, sem áudio original, usados com comentário. Música livre de direitos.")
    return "\n\n".join(p for p in parts if p)


def thumbnail(scenes: list[tuple[str, float]], text: str, out: str) -> str:
    src = scenes[0][0]
    if src.lower().endswith(".mp4"):
        frame = out + ".frame.jpg"
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", "1", "-i", src, "-frames:v", "1", frame])
        img = Image.open(frame).convert("RGB")
        os.remove(frame)
    else:
        img = Image.open(src).convert("RGB")
    W, H = 1280, 720
    scale = max(W / img.width, H / img.height)
    img = img.resize((math.ceil(img.width * scale), math.ceil(img.height * scale)), Image.Resampling.LANCZOS)
    img = img.crop(((img.width - W) // 2, (img.height - H) // 2, (img.width - W) // 2 + W, (img.height - H) // 2 + H))
    shade = Image.new("L", (W, H))
    for x in range(W):  # escurece a esquerda, onde fica o texto
        ImageDraw.Draw(shade).line([(x, 0), (x, H)], fill=int(200 * max(0.0, 1 - x / (W * 0.75))))
    img = Image.composite(Image.new("RGB", (W, H), "black"), img, shade)
    font_path = os.path.join(utils.font_dir(), "BeVietnamPro-Bold.ttf")
    words = (text or "").upper().split()
    lines, cur = [], ""
    for w in words:
        if len(cur) + len(w) + 1 > 12 and cur:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(cur)
    size = 150 if len(lines) <= 2 else 115
    font = ImageFont.truetype(font_path, size)
    draw = ImageDraw.Draw(img)
    y = (H - len(lines) * (size + 10)) // 2
    for i, line in enumerate(lines[:4]):
        color = "#FFD400" if i == len(lines) - 1 else "#FFFFFF"
        draw.text((60, y), line, font=font, fill=color, stroke_width=8, stroke_fill="black")
        y += size + 10
    img.filter(ImageFilter.SMOOTH_MORE).save(out, quality=92)
    return out


def capa(brutas: list[str], scenes: list[tuple[str, float]], text: str, out: str) -> str:
    """Capa com a Shion (app/estudio/miniatura.py). Prefere o retrato de um
    personagem (p_*.jpg) como fundo; se algo falhar, usa a capa simples antiga."""
    imagens = [p for p in brutas if not p.lower().endswith(".mp4") and os.path.isfile(p)]
    retratos = [p for p in imagens if os.path.basename(p).startswith("p_")]
    fonte = (retratos or imagens or brutas or [scenes[0][0]])[0]
    try:
        if config.app.get("estudio_avatar", True):
            return miniatura.gerar(fonte, text, out)
    except Exception as exc:
        logger.warning(f"longo: capa com a Shion falhou ({exc}); usando a simples")
    return thumbnail(scenes, text, out)


# ---------------------------------------------------------------- produção
def produce(item: dict) -> dict:
    task_id = f"longo-{item['id']}-{uuid.uuid4().hex[:6]}"
    task_dir = utils.task_dir(task_id)
    os.makedirs(task_dir, exist_ok=True)
    anime = item.get("anime") or ""
    files = producer._collection_files(anime)
    folder = os.path.dirname(files[0])
    try:
        with open(os.path.join(folder, anime_images.META_FILE), encoding="utf-8") as fh:
            busca = json.load(fh).get("busca") or []
    except (OSError, ValueError):
        busca = []
    wiki = fandom.find_wiki(anime, busca)
    have_eps = list(((episodes.find_anime(anime) or {}).get("episodios") or {}).keys())

    notes = research_notes(anime, item["tema"], wiki)
    script = write_script(item, notes, have_eps)
    if (script.get("gancho") or {}).get("narracao"):
        script["gancho"]["narracao"] = bordao.aplicar(script["gancho"]["narracao"])
    with open(os.path.join(task_dir, "script.json"), "w", encoding="utf-8") as fh:
        json.dump(script, fh, ensure_ascii=False, indent=1)
    secs = sections_of(script)
    texto = "\n\n".join(s["narracao"] for s in secs)

    voice_name = config.ui.get("voice_name") or producer.DEFAULT_BACKUP_VOICE
    used_backup = False
    try:
        audio, cues, times, total = narrate(secs, task_dir, voice_name)
    except Exception as exc:
        backup = config.app.get("estudio_backup_voice", producer.DEFAULT_BACKUP_VOICE)
        logger.warning(f"longo: voz principal falhou ({exc}); usando a reserva {backup}")
        audio, cues, times, total = narrate(secs, task_dir, backup)
        used_backup = True

    scenes, info = plan_scenes(item, secs, cues, times, total, task_dir, folder, wiki, texto)
    with open(os.path.join(task_dir, "cenas.json"), "w", encoding="utf-8") as fh:
        json.dump({"cenas": scenes, "secoes": [s["titulo"] for s in secs], "tempos": times, "total": total},
                  fh, ensure_ascii=False, indent=1)
    quadros = os.path.join(task_dir, "quadros")
    brutas = [p for p, _ in scenes]
    scenes = [(p if p.lower().endswith(".mp4") else landscape_frame(p, quadros), d) for p, d in scenes]
    combined = os.path.join(task_dir, "combined.mp4")
    slideshow.render(scenes, combined, size=SIZE, total=total)
    final = mux(combined, audio, total, os.path.join(task_dir, "final-1.mp4"))
    os.remove(combined)

    chaps = chapters(secs, times)
    thumb = capa(brutas, scenes, script.get("miniatura_texto") or script.get("titulo", ""),
                 os.path.join(task_dir, "miniatura.jpg"))
    tags = [re.sub(r"[^\w]", "", str(t), flags=re.UNICODE) for t in script.get("tags") or []]
    logger.success(f"longo: #{item['id']} {total / 60:.1f} min, {info['trechos']} trechos, {info['imagens']} imagens")
    return {
        "task_id": task_id,
        "video_path": final,
        "roteiro": texto,
        "titulo": (script.get("titulo") or item["tema"])[:100],
        "descricao": description(script, anime, chaps),
        "tags": [t for t in tags if t][:15],
        "extra": {**(item.get("extra") or {}), "tipo": TIPO, "voz_reserva": used_backup,
                  "miniatura": thumb, "capitulos": chaps, "duracao": round(total, 1),
                  "cenas": {k: v for k, v in info.items() if k != "pesquisa"},
                  "equipe": {"pesquisa": info["pesquisa"]}},
    }

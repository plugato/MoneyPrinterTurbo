"""Monta o vídeo final do explicativo 3D.

Uso no contêiner: python -m app.explicador.compor <pasta> [musica.mp3]

Entrada: roteiro.json, tempos.json, plano.json, voz/<cena>.mp3 e
quadros/<tomada>/f_####.jpg + sfx.json (gerados pelo Blender).
Saída: <pasta>/final.mp4 (1080x1920, 30 fps) com voz, legenda karaokê,
efeitos sonoros, música com ducking e pós-produção.
"""

import difflib
import glob
import json
import os
import random
import re
import subprocess
import sys
import unicodedata

from pydub import AudioSegment

from app.explicador import avatar as AVATAR
from app.explicador import sfx as SFX

FPS = 30
VOZ_ATRASO = 0.12
FONT_DIR = "/MoneyPrinterTurbo/resource/fonts"
VOLUMES = {"whoosh": -9, "impacto": -3, "vidro": -5, "carimbo": -2, "brilho": -10, "agua": -6, "mar": -17}
POS = ("scale=1080:1920:flags=lanczos,split[a][b];[b]curves=all='0/0 0.72/0 1/1',gblur=sigma=38[g];"
       "[a][g]blend=all_mode=screen:all_opacity=0.55,eq=saturation=1.08:contrast=1.04,"
       "vignette=angle=PI/5,noise=alls=3:allf=t")


def _run(cmd):
    p = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if p.returncode:
        raise RuntimeError(p.stderr[-1500:])


def _ass_time(t: float) -> str:
    t = max(0.0, t)
    h, r = divmod(t, 3600)
    m, s = divmod(r, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _norm(w: str) -> str:
    w = unicodedata.normalize("NFD", w.lower())
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in w if unicodedata.category(c) != "Mn"))


_whisper = None


def _palavras(mp3: str, texto: str, dur: float) -> list[tuple[float, float, str]]:
    """Tempo de cada palavra do roteiro: Whisper + alinhamento; sem Whisper, proporcional."""
    global _whisper
    words = texto.split()
    try:
        from faster_whisper import WhisperModel
        if _whisper is None:
            _whisper = WhisperModel("small", device="cpu", compute_type="int8")
        segs, _ = _whisper.transcribe(mp3, language="pt", word_timestamps=True)
        heard = [w for s in segs for w in (s.words or [])]
    except Exception:
        heard = []
    tempos: list[tuple[float, float] | None] = [None] * len(words)
    if heard:
        a = [_norm(w) for w in words]
        b = [_norm(w.word) for w in heard]
        sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
        for blk in sm.get_matching_blocks():
            for k in range(blk.size):
                h = heard[blk.b + k]
                tempos[blk.a + k] = (h.start, h.end)
    # buracos: divide o intervalo entre as palavras conhecidas vizinhas
    i = 0
    n = len(words)
    while i < n:
        if tempos[i] is not None:
            i += 1
            continue
        j = i
        while j < n and tempos[j] is None:
            j += 1
        a = tempos[i - 1][1] if i > 0 else 0.0
        b = tempos[j][0] if j < n else dur
        if b <= a:
            b = a + 0.25 * (j - i)
        step = (b - a) / (j - i)
        for k in range(i, j):
            tempos[k] = (a + step * (k - i), a + step * (k - i + 1))
        i = j
    return [(tempos[k][0], tempos[k][1], w) for k, w in enumerate(words)]


def _grupos(pal: list[tuple[float, float, str]], max_words=3):
    grupos, cur = [], []
    for p in pal:
        cur.append(p)
        if len(cur) >= max_words or re.search(r"[.,!?;:]$", p[2]):
            grupos.append(cur)
            cur = []
    if cur:
        grupos.append(cur)
    return grupos


def _ass(eventos: list, path: str):
    head = ("[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 2\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
            "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
            "MarginL, MarginR, MarginV, Encoding\n"
            "Style: K,Be Vietnam Pro,92,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,-1,0,0,0,100,100,1,0,1,8,4,2,"
            "70,70,520,1\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    with open(path, "w", encoding="utf-8") as f:
        f.write(head)
        for g in eventos:
            for i, (a, b, _) in enumerate(g):
                end = g[i + 1][0] if i + 1 < len(g) else b + 0.25
                partes = []
                for j, (_, _, w) in enumerate(g):
                    w = w.upper().replace("{", "").replace("}", "")
                    if j == i:
                        partes.append(r"{\c&H0030D8FF&\fscx112\fscy112}" + w + r"{\c&H00FFFFFF&\fscx100\fscy100}")
                    else:
                        partes.append(w)
                pop = r"{\fad(40,0)}" if i == 0 else ""
                f.write(f"Dialogue: 0,{_ass_time(a)},{_ass_time(end)},K,,0,0,0,,{pop}{' '.join(partes)}\n")


def compor(pasta: str, musica: str | None = None, avatar: bool | None = None) -> str:
    """avatar: None = o que o roteiro pedir (padrão: sim, se houver sprites)."""
    rot = json.load(open(os.path.join(pasta, "roteiro.json"), encoding="utf-8"))
    plano = json.load(open(os.path.join(pasta, "plano.json"), encoding="utf-8"))
    tmp = os.path.join(pasta, "tmp")
    os.makedirs(tmp, exist_ok=True)

    clips, t = [], 0.0
    inicio_cena: dict[str, float] = {}
    efeitos = []
    for tom in plano["tomadas"]:
        tid = tom["id"]
        quadros = sorted(glob.glob(os.path.join(pasta, "quadros", tid, "f_*.jpg")))
        if not quadros:
            raise RuntimeError(f"tomada {tid} sem quadros")
        inicio_cena.setdefault(tom["cena"], t)
        clip = os.path.join(tmp, f"{tid}.mp4")
        if not os.path.isfile(clip):
            _run(["ffmpeg", "-y", "-framerate", str(FPS), "-i", os.path.join(pasta, "quadros", tid, "f_%04d.jpg"),
                  "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "16", "-preset", "medium", clip])
        clips.append(clip)
        sj = os.path.join(pasta, "quadros", tid, "sfx.json")
        for st, nome in (json.load(open(sj)) if os.path.isfile(sj) else []):
            efeitos.append((t + st, nome, len(quadros) / FPS - st))
        if tom.get("corte_whoosh", True) and t > 0:
            efeitos.append((t - 0.15, "whoosh", 0.7))
        t += len(quadros) / FPS
    total = t

    # ---- áudio: voz, efeitos, música
    voz = AudioSegment.silent(duration=int(total * 1000) + 500, frame_rate=48000)
    eventos = []
    for cena in rot["cenas"]:
        cid = cena["id"]
        mp3 = os.path.join(pasta, "voz", cid + ".mp3")
        fala = AudioSegment.from_file(mp3).set_frame_rate(48000)
        t0 = inicio_cena[cid] + VOZ_ATRASO
        voz = voz.overlay(fala, position=int(t0 * 1000))
        pal = _palavras(mp3, cena["narracao"], len(fala) / 1000)
        eventos += [[(a + t0, b + t0, w) for a, b, w in g] for g in _grupos(pal)]
    voz_path = os.path.join(tmp, "voz.wav")
    voz.export(voz_path, format="wav")

    fx = AudioSegment.silent(duration=int(total * 1000) + 500, frame_rate=48000)
    for st, nome, resto in efeitos:
        p = SFX.caminho(nome)
        if not p:
            continue
        s = AudioSegment.from_file(p).set_frame_rate(48000) + VOLUMES.get(nome, -8)
        if nome == "mar":
            s = (s * 2)[: int(max(0.5, resto) * 1000)].fade_in(300).fade_out(400)
        fx = fx.overlay(s, position=int(max(0, st) * 1000))
    fx_path = os.path.join(tmp, "fx.wav")
    fx.export(fx_path, format="wav")

    if avatar is None:
        avatar = bool(rot.get("avatar", True))
    avatar = avatar and AVATAR.disponivel()
    faixa = None
    if avatar:
        cenas = [(inicio_cena[c["id"]], c.get("batida", "")) for c in rot["cenas"]]
        faixa = AVATAR.faixa(os.path.join(tmp, "avatar.mov"), voz_path, cenas, total)

    ass = os.path.join(tmp, "legendas.ass")
    _ass(eventos, ass)

    lista = os.path.join(tmp, "lista.txt")
    with open(lista, "w") as f:
        for c in clips:
            f.write(f"file '{c}'\n")
    video = os.path.join(tmp, "video.mp4")
    _run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", lista, "-c", "copy", video])

    if musica is None:  # None = sorteia; "" = sem música
        songs = sorted(glob.glob("/MoneyPrinterTurbo/resource/songs/*.mp3"))
        musica = random.Random(pasta).choice(songs) if songs else None
    saida = os.path.join(pasta, "final.mp4")
    cmd = ["ffmpeg", "-y", "-i", video, "-i", voz_path, "-i", fx_path]
    audio = "[1:a]asplit=2[v1][v2];"
    if musica:
        cmd += ["-stream_loop", "-1", "-i", musica]
        audio += (f"[3:a]aresample=48000,volume=0.30,afade=t=out:st={max(0, total - 2.5):.2f}:d=2.5[m];"
                  "[m][v2]sidechaincompress=threshold=0.02:ratio=10:attack=15:release=450[md];"
                  "[v1][2:a][md]amix=inputs=3:duration=first:normalize=0,alimiter=limit=0.95[a]")
    else:
        audio += "[v1][2:a]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[a];[v2]anullsink"
    video_f = f"[0:v]{POS}"
    if faixa:
        idx = 4 if musica else 3
        cmd += ["-i", faixa]
        video_f += f"[p];[p][{idx}:v]overlay=0:H-h:format=auto"
    cmd += ["-filter_complex", f"{video_f},subtitles={ass}:fontsdir={FONT_DIR}[v];{audio}",
            "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-crf", "18", "-preset", "slow", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-t", f"{total:.2f}", "-movflags", "+faststart", saida]
    _run(cmd)
    return saida


if __name__ == "__main__":
    print(compor(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None))

"""Sequência de imagens com movimento suave e dissolve entre as cenas.

Substitui, para as cenas planejadas pelo editor, o "zoom que recomeça + corte
seco" de cada imagem:
- cada cena tem um movimento de câmera leve (aproximar, afastar, subir,
  descer, deslizar), alternado entre cenas, com aceleração suave (ease);
- o movimento continua durante a transição, então nada "para" no corte;
- cenas vizinhas se misturam num dissolve curto.
Tudo é gerado num único passe (um clipe só), mais rápido que montar clipe a
clipe.
"""

import math
import multiprocessing
import os
import subprocess
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from loguru import logger
from moviepy import VideoClip
from PIL import Image

from app.services.video import _BT709_FFMPEG_PARAMS

FPS = 30
CROSSFADE = 0.35  # s
ZOOM = 0.07  # 7% ao longo da cena inteira (o antigo era 3% por segundo)
PAN = 0.035  # deslocamento máximo, em fração da tela


def _ease(x: float) -> float:
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)  # smoothstep


# (zoom inicial, zoom final, deslocamento x inicial/final, y inicial/final)
_MOVES = [
    (1.00, 1.00 + ZOOM, 0.0, 0.0, 0.01, -0.01),  # aproxima, sobe de leve
    (1.00 + ZOOM, 1.00, 0.0, 0.0, -0.01, 0.01),  # afasta
    (1.00 + ZOOM * 0.8, 1.00 + ZOOM * 0.8, 0.0, 0.0, PAN, -PAN),  # sobe
    (1.00, 1.00 + ZOOM, -PAN * 0.6, PAN * 0.6, 0.0, 0.0),  # aproxima deslizando
    (1.00 + ZOOM * 0.8, 1.00 + ZOOM * 0.8, 0.0, 0.0, -PAN, PAN),  # desce
    (1.00 + ZOOM, 1.00, PAN * 0.6, -PAN * 0.6, 0.0, 0.0),  # afasta deslizando
]


def _load(path: str, size: tuple[int, int]) -> Image.Image:
    img = Image.open(path).convert("RGB")
    if img.size != size:
        scale = max(size[0] / img.width, size[1] / img.height)
        img = img.resize((math.ceil(img.width * scale), math.ceil(img.height * scale)), Image.Resampling.LANCZOS)
        left, top = (img.width - size[0]) // 2, (img.height - size[1]) // 2
        img = img.crop((left, top, left + size[0], top + size[1]))
    return img


VIDEO_EXTS = (".mp4", ".webm", ".mov")


def _load_clip(path: str) -> list[Image.Image]:
    """Quadros de um clipe animado (pequeno: ~480p, até 81 quadros)."""
    from moviepy import VideoFileClip

    clip = VideoFileClip(path, audio=False)
    try:
        return [Image.fromarray(f) for f in clip.iter_frames()]
    finally:
        clip.close()


class _Footage:
    """Trecho de vídeo aberto sob demanda (não carrega todos os quadros)."""

    def __init__(self, path: str):
        from moviepy import VideoFileClip

        self.clip = VideoFileClip(path, audio=False)
        self.size = tuple(self.clip.size)
        self.last = max(0.0, self.clip.duration - 1.0 / (self.clip.fps or 30))

    def frame(self, t: float) -> np.ndarray:
        return self.clip.get_frame(min(max(t, 0.0), self.last))

    def close(self) -> None:
        try:
            self.clip.close()
        except Exception:
            pass


def _fit(img: Image.Image, size: tuple[int, int]) -> np.ndarray:
    """Amplia um quadro do clipe para a tela inteira (cobre e corta), com nitidez leve."""
    from PIL import ImageFilter

    scale = max(size[0] / img.width, size[1] / img.height)
    big = img.resize((math.ceil(img.width * scale), math.ceil(img.height * scale)), Image.Resampling.LANCZOS)
    left, top = (big.width - size[0]) // 2, (big.height - size[1]) // 2
    big = big.crop((left, top, left + size[0], top + size[1]))
    return np.asarray(big.filter(ImageFilter.UnsharpMask(radius=1.6, percent=70, threshold=2)))


def _warp(img: Image.Image, scale: float, dx: float, dy: float) -> np.ndarray:
    w, h = img.size
    # O deslize nunca passa da sobra que o zoom cria (sem borda preta).
    margin = max(0.0, (1 - 1 / scale) / 2)
    dx, dy = max(-margin, min(margin, dx)), max(-margin, min(margin, dy))
    cx, cy = w / 2.0 + dx * w, h / 2.0 + dy * h
    # Saída (x, y) vem da origem (cx + (x - w/2)/s, cy + (y - h/2)/s).
    coef = (1 / scale, 0, cx - (w / 2.0) / scale, 0, 1 / scale, cy - (h / 2.0) / scale)
    return np.asarray(img.transform((w, h), Image.Transform.AFFINE, coef, resample=Image.Resampling.BICUBIC))


def _move_for(index: int, path: str) -> tuple:
    return _MOVES[(index + sum(map(ord, os.path.basename(path)))) % len(_MOVES)]


IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".bmp")


def supports(paths: list[str]) -> bool:
    """Cenas do editor: imagens e/ou trechos reais de anime (cortados em <task>/trechos/).

    Precisa ter ao menos uma imagem ou um trecho; vídeo de outra origem segue o
    caminho normal de materiais."""
    return (bool(paths) and all(p.lower().endswith(IMAGE_EXTS + VIDEO_EXTS) and os.path.isfile(p) for p in paths)
            and any(p.lower().endswith(IMAGE_EXTS) or f"{os.sep}trechos{os.sep}" in p for p in paths))


# Shorts (vídeo vertical): ritmo de rede social. Cortes quase secos e um "soco"
# de zoom no começo de cada cena, que marca cada fato novo da narração.
SHORT_CROSSFADE = 0.12
PUNCH = 0.10   # começa 10% mais perto e volta ao normal em PUNCH_TIME
PUNCH_TIME = 0.28
# Ritmo de edit de anime (cenas de ~1 s): em alguns cortes, um clarão branco; em outros,
# um zoom com borrão. Só quando o vídeo tem muitas cenas (senão ficaria exagerado).
FX_MIN_SCENES = 20
FLASH_TIME = 0.09
ZOOM_FX_TIME = 0.12


def _cut_fx(frame: np.ndarray, t: float, starts: list[float]) -> np.ndarray:
    k = int(np.searchsorted(starts, t))
    for kk in (k - 1, k):
        if not 1 <= kk < len(starts):
            continue
        d = abs(t - starts[kk])
        kind = kk % 4
        if kind == 0 and d < FLASH_TIME:
            a = 0.6 * (1 - d / FLASH_TIME)
            return (frame * (1 - a) + 255 * a).astype(np.uint8)
        if kind == 2 and d < ZOOM_FX_TIME:
            a = 0.55 * (1 - d / ZOOM_FX_TIME)
            h, w = frame.shape[:2]
            big = Image.fromarray(frame).resize((int(w * 1.16), int(h * 1.16)), Image.BILINEAR)
            x0, y0 = (big.width - w) // 2, (big.height - h) // 2
            big = np.asarray(big.crop((x0, y0, x0 + w, y0 + h)))
            return (frame * (1 - a) + big * a).astype(np.uint8)
    return frame


def _frame_function(scenes, size, total):
    vertical = size[1] > size[0]
    crossfade = SHORT_CROSSFADE if vertical else CROSSFADE
    starts, t = [], 0.0
    for _, d in scenes:
        starts.append(t)
        t += d
    cache: dict[int, object] = {}  # carregado sob demanda: cada parte só abre as suas cenas
    moves = [_move_for(i, p) for i, (p, _) in enumerate(scenes)]
    half = crossfade / 2

    def media(i: int):
        if i not in cache:
            p = scenes[i][0]
            if p.lower().endswith(VIDEO_EXTS):
                footage = _Footage(p)
                # Trecho de episódio já no tamanho final: toca em tempo real, lido
                # sob demanda. Clipe pequeno da IA: quadros na memória, esticados.
                cache[i] = footage if footage.size == tuple(size) else _load_clip(p)
                if not isinstance(cache[i], _Footage):
                    footage.close()
            else:
                cache[i] = _load(p, size)
            for k in [k for k in cache if abs(k - i) > 1]:
                old = cache.pop(k)
                if isinstance(old, _Footage):
                    old.close()
        return cache[i]

    def frame_of(i: int, t: float) -> np.ndarray:
        d = scenes[i][1] if i < len(scenes) - 1 else total - starts[i]
        lin = min(max((t - starts[i] + half) / (d + crossfade), 0.0), 1.0)
        m = media(i)
        if isinstance(m, _Footage):
            return m.frame(t - starts[i] + half)
        if isinstance(m, list):
            # Clipe animado: estica para a duração da cena, misturando quadros vizinhos.
            pos = lin * (len(m) - 1)
            a = int(pos)
            b, w = min(a + 1, len(m) - 1), pos - a
            img = m[a] if w < 0.02 or a == b else Image.blend(m[a], m[b], w)
            return _fit(img, size)
        # O movimento cobre a cena + metade da transição de cada lado.
        x = _ease(lin)
        z0, z1, x0, x1, y0, y1 = moves[i]
        z = z0 + (z1 - z0) * x
        if vertical and i > 0:
            z *= 1 + PUNCH * (1 - _ease((t - starts[i]) / PUNCH_TIME))
        return _warp(m, z, x0 + (x1 - x0) * x, y0 + (y1 - y0) * x)

    def make_frame(t: float) -> np.ndarray:
        i = max(0, min(len(scenes) - 1, int(np.searchsorted(starts, t, side="right")) - 1))
        frame = frame_of(i, t)
        # Dissolve centrado no corte entre a cena i e a vizinha.
        nxt = i + 1
        if nxt < len(scenes) and t > starts[nxt] - half:
            w = _ease((t - (starts[nxt] - half)) / crossfade)
            frame = (frame * (1 - w) + frame_of(nxt, t) * w).astype(np.uint8)
        elif i > 0 and t < starts[i] + half:
            w = _ease((t - (starts[i] - half)) / crossfade)
            frame = (frame_of(i - 1, t) * (1 - w) + frame * w).astype(np.uint8)
        if vertical and len(scenes) >= FX_MIN_SCENES:
            frame = _cut_fx(frame, t, starts)
        return frame

    return make_frame


def _render_part(args) -> str:
    scenes, size, total, t0, t1, path = args
    make_frame = _frame_function(scenes, size, total)
    clip = VideoClip(lambda t: make_frame(t0 + t), duration=t1 - t0)
    try:
        clip.write_videofile(
            path, fps=FPS, codec="libx264", audio=False, preset="veryfast", threads=1,
            logger=None, ffmpeg_params=["-crf", "18", *_BT709_FFMPEG_PARAMS],
        )
    finally:
        clip.close()
    return path


def render(
    scenes: list[tuple[str, float]],
    out_path: str,
    size: tuple[int, int] = (1080, 1920),
    total: float | None = None,
    workers: int | None = None,
    animate: bool = True,
) -> str:
    """scenes = [(imagem, duração)]; gera um mp4 sem áudio com a soma das durações."""
    if not scenes:
        raise ValueError("sem cenas")
    if animate:
        from app.services import scene_animator

        try:
            scenes = scene_animator.prepare(scenes, os.path.dirname(os.path.abspath(out_path)), size)
        except Exception as exc:  # animação é um extra: nunca derruba o vídeo
            logger.warning(f"slideshow: animação ignorada: {exc}")
    total = max(total or 0.0, sum(d for _, d in scenes))
    workers = max(1, min(workers or (os.cpu_count() or 2) - 1, 8))
    # Partes com número inteiro de quadros, para emendar sem sobra.
    frames = math.ceil(total * FPS)
    per = math.ceil(frames / workers)
    bounds = [(k * per / FPS, min(frames, (k + 1) * per) / FPS) for k in range(workers) if k * per < frames]
    base = os.path.splitext(out_path)[0]
    parts = [f"{base}.part{k}.mp4" for k in range(len(bounds))]
    jobs = [(scenes, size, total, a, b, p) for (a, b), p in zip(bounds, parts)]
    try:
        if len(jobs) == 1:
            _render_part(jobs[0])
        else:
            ctx = multiprocessing.get_context("spawn")
            with ProcessPoolExecutor(max_workers=len(jobs), mp_context=ctx) as pool:
                list(pool.map(_render_part, jobs))
        lista = base + ".parts.txt"
        with open(lista, "w") as fh:
            fh.writelines(f"file '{os.path.abspath(p)}'\n" for p in parts)
        subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", lista,
             "-c", "copy", out_path],
            check=True,
        )
        os.remove(lista)
    finally:
        for p in parts:
            if os.path.isfile(p):
                os.remove(p)
    logger.info(f"slideshow: {len(scenes)} cenas, {total:.1f}s, {len(jobs)} partes → {out_path}")
    return out_path

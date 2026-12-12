"""A Shion no canto do vídeo: troca de expressão por fala e boca no ritmo da voz.

Gera uma faixa RGBA (avatar.mov, qtrle) que o compor sobrepõe no canto
inferior esquerdo, abaixo das legendas. Sprites em resource/avatar/sprites/
(<expressao>_0.png boca fechada, _1.png aberta), feitos por
ferramentas/avatar_sprites.py.
"""

from __future__ import annotations

import math
import os
import subprocess

import numpy as np
from PIL import Image, ImageFilter
from pydub import AudioSegment

SPRITES = os.path.join(os.path.dirname(__file__), "..", "..", "resource", "avatar", "sprites")
FPS = 30
LARG, ALT = 500, 580          # quadro da faixa (canto inferior esquerdo do vídeo)
SPRITE_L = 440                # largura da personagem na tela
SOBRA = 24                    # parte do corpo abaixo da borda (o balanço não mostra o corte)
BRILHO = (156, 120, 188)      # contorno lavanda que separa a Shion da cena 3D

# batida do roteiro -> expressão
EXPRESSAO = {
    "gancho": "surpresa", "contexto": "falando", "detalhe": "pensando", "virada": "surpresa",
    "consequencia": "neutra", "checagem": "pensando", "o_que_e_real": "feliz", "pergunta": "misterio",
}


def disponivel() -> bool:
    return os.path.isfile(os.path.join(SPRITES, "neutra_0.png"))


def _sprite(nome: str) -> Image.Image:
    im = Image.open(os.path.join(SPRITES, nome + ".png")).convert("RGBA")
    im = im.resize((SPRITE_L, round(im.height * SPRITE_L / im.width)), Image.Resampling.LANCZOS)
    a = im.getchannel("A")
    halo = a.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(7))
    halo = halo.point(lambda v: int(v * 0.85))
    base = Image.new("RGBA", im.size, BRILHO + (0,))
    base.putalpha(halo)
    return Image.alpha_composite(base, im)


def _energia(voz_wav: str, n: int) -> np.ndarray:
    """RMS da voz por quadro, normalizado (0 = silêncio, ~1 = fala forte)."""
    s = AudioSegment.from_file(voz_wav).set_channels(1).set_frame_rate(16000)
    x = np.array(s.get_array_of_samples(), dtype=np.float32) / 32768
    passo = 16000 // FPS
    e = np.array([np.sqrt(np.mean(x[i * passo:(i + 1) * passo] ** 2)) if i * passo < len(x) else 0.0
                  for i in range(n)])
    ref = np.percentile(e[e > 0.01], 90) if (e > 0.01).any() else 1.0
    return np.clip(e / max(ref, 1e-4), 0, 1.5)


def _bocas(e: np.ndarray) -> np.ndarray:
    """Abre/fecha com histerese; fala longa sem pausa ganha piscadas de boca (sílabas)."""
    aberta = np.zeros(len(e), dtype=bool)
    estado, corrida = False, 0
    for i, v in enumerate(e):
        if estado:
            corrida += 1
            if v < 0.22 or corrida > 4:
                estado, corrida = False, 0
        elif v > 0.38 and (i == 0 or not aberta[i - 1] or corrida == 0):
            estado, corrida = True, 0
        aberta[i] = estado
    return aberta


def faixa(saida: str, voz_wav: str, cenas: list[tuple[float, str]], total: float) -> str:
    """cenas = [(inicio_s, batida), ...] em ordem. Escreve saida (.mov com alfa)."""
    n = int(math.ceil(total * FPS))
    e = _energia(voz_wav, n)
    suave = np.convolve(e, np.ones(4) / 4, mode="same")
    aberta = _bocas(e)
    cache: dict[str, Image.Image] = {}

    def spr(expr: str, boca: int) -> Image.Image:
        k = f"{expr}_{boca}"
        if k not in cache:
            cache[k] = _sprite(k)
        return cache[k]

    trocas = [(t, EXPRESSAO.get(b, "neutra")) for t, b in cenas]
    proc = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{LARG}x{ALT}",
         "-r", str(FPS), "-i", "-", "-c:v", "qtrle", saida], stdin=subprocess.PIPE)
    assert proc.stdin
    for i in range(n):
        t = i / FPS
        expr, t_troca = trocas[0][1], 0.0
        for ti, ex in trocas:
            if t >= ti:
                expr, t_troca = ex, ti
        im = spr(expr, int(aberta[i]))

        # entrada: sobe de baixo nos primeiros 0,55 s (ease-out)
        k = min(1.0, max(0.0, (t - 0.15) / 0.55))
        entrada = (1 - (1 - k) ** 3)
        dy = (1 - entrada) * (ALT + 40)
        # respiração + cabeça acompanhando a fala
        dy += 4 * math.sin(2 * math.pi * t / 3.2) - 7 * float(suave[i])
        # "pulo" ao trocar de expressão
        dt = t - t_troca
        escala = 1.0
        if t_troca > 0 and dt < 0.3:
            p = math.sin(math.pi * dt / 0.3)
            escala += 0.035 * p
            dy -= 12 * p
        if escala != 1.0:
            im = im.resize((round(im.width * escala), round(im.height * escala)), Image.Resampling.BILINEAR)

        quadro = Image.new("RGBA", (LARG, ALT), (0, 0, 0, 0))
        x = 18 - (im.width - SPRITE_L) // 2
        y = round(ALT + SOBRA - im.height + dy)
        if y < ALT:
            quadro.paste(im, (x, y))  # quadro vazio: copiar RGBA direto já é o "over" correto
        proc.stdin.write(quadro.tobytes())
    proc.stdin.close()
    if proc.wait():
        raise RuntimeError("ffmpeg falhou ao gerar a faixa do avatar")
    return saida

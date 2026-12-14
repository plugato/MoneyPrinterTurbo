"""Legenda de Short no estilo "edit de anime": 1 a 3 palavras por vez, em maiúsculas,
branco com contorno preto grosso, e a palavra-chave em cor (verde, vermelho, ciano,
amarelo, em rodízio).

O SRT do vídeo é por frase; aqui cada frase é fatiada em grupos de palavras e o tempo
de cada grupo é proporcional ao tamanho das palavras (aproximação do ritmo da fala).
"""
from __future__ import annotations

import re

import numpy as np
from PIL import Image, ImageDraw, ImageFont

PALETA = ["#3DFF5A", "#FF3B3B", "#22D3EE", "#FFE000"]
LIGACOES = {"a", "o", "e", "as", "os", "um", "uma", "de", "da", "do", "das", "dos", "em", "no", "na",
            "nos", "nas", "que", "se", "é", "foi", "com", "por", "para", "pra", "ao", "à", "ou", "mas"}


def _grupos(palavras: list[str], por_grupo: int = 2) -> list[list[str]]:
    """Grupos de até `por_grupo` palavras; palavra de ligação não fica sozinha no fim."""
    out, cur = [], []
    for w in palavras:
        cur.append(w)
        limpa = re.sub(r"\W", "", w).lower()
        if len(cur) >= por_grupo and limpa not in LIGACOES:
            out.append(cur)
            cur = []
        elif len(cur) >= por_grupo + 1:
            out.append(cur)
            cur = []
    if cur:
        if out and len(cur) == 1 and re.sub(r"\W", "", cur[0]).lower() in LIGACOES:
            out[-1].extend(cur)
        else:
            out.append(cur)
    return out


def _chave(grupo: list[str]) -> int:
    """Índice da palavra que leva a cor: número, nome próprio ou a mais longa."""
    def pontos(i: int, w: str) -> float:
        limpa = re.sub(r"\W", "", w)
        if not limpa or limpa.lower() in LIGACOES:
            return -1
        return len(limpa) + (6 if any(c.isdigit() for c in limpa) else 0) + (3 if limpa[:1].isupper() and i > 0 else 0)
    return max(range(len(grupo)), key=lambda i: pontos(i, grupo[i]))


def _imagem(grupo: list[str], chave: int, cor: str, fonte_path: str, tamanho: int, largura_max: int,
            contorno: int) -> Image.Image:
    while True:
        fonte = ImageFont.truetype(fonte_path, tamanho)
        palavras = [w.upper() for w in grupo]
        espaco = fonte.getlength(" ")
        larguras = [fonte.getlength(w) for w in palavras]
        total = sum(larguras) + espaco * (len(palavras) - 1)
        if total <= largura_max or tamanho <= 36:
            break
        tamanho = int(tamanho * 0.9)
    asc, desc = fonte.getmetrics()
    pad = contorno + 4
    img = Image.new("RGBA", (int(total) + 2 * pad, asc + desc + 2 * pad), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    x = pad
    for i, w in enumerate(palavras):
        d.text((x, pad), w, font=fonte, fill=cor if i == chave else "#FFFFFF",
               stroke_width=contorno, stroke_fill="#000000")
        x += larguras[i] + espaco
    return img


def clips(item, video_w: int, video_h: int, font_path: str, font_size: int, custom_position: float,
          indice: int = 0):
    """item = ((inicio, fim), texto). Retorna lista de ImageClip posicionados e com tempo."""
    from moviepy import ImageClip

    (t0, t1), texto = item
    palavras = [w for w in re.sub(r"\s+", " ", str(texto)).strip().split(" ") if w]
    if not palavras or t1 <= t0:
        return []
    grupos = _grupos(palavras)
    pesos = [sum(len(w) + 1 for w in g) for g in grupos]
    soma = float(sum(pesos))
    out, t = [], t0
    for k, (g, p) in enumerate(zip(grupos, pesos)):
        dur = (t1 - t0) * p / soma
        cor = PALETA[(indice + k) % len(PALETA)]
        # Letra maior que a legenda comum: é o que carrega o vídeo.
        img = _imagem(g, _chave(g), cor, font_path, int(font_size * 1.25), int(video_w * 0.92),
                      contorno=max(5, int(font_size * 0.09)))
        clip = ImageClip(np.array(img)).with_start(t).with_duration(max(dur, 0.12))
        y = (video_h - clip.h) * (custom_position / 100.0)
        out.append(clip.with_position(("center", max(10, min(y, video_h - clip.h - 10)))))
        t += dur
    return out

"""Capa (miniatura) dos vídeos longos com a Shion, na identidade do canal "Ne, Shion!".

Layout 1280x720: imagem do assunto ao fundo, véu índigo à esquerda com o texto
(última linha em dourado), Shion à direita com contorno claro e brilho lavanda.
Os recortes dela vêm de resource/avatar/recortes (gerados no host com rembg).
"""
from __future__ import annotations

import math
import os
import subprocess
import zlib

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from app.utils import utils

W, H = 1280, 720
RECORTES = os.path.join(utils.root_dir(), "resource", "avatar", "recortes")

NOITE = (11, 10, 40)
INDIGO = (61, 44, 112)
LAVANDA = (156, 120, 188)
NEVOA = (231, 223, 246)
OURO = (255, 201, 74)  # dourado da marca, mais claro para ler pequeno

# Caras boas para capa: confiante, sapeca, curiosa. Nunca susto.
POSES = ["explicando", "sapeca", "animada", "curiosa", "misterio"]


def _pose(texto: str, pose: str | None) -> str:
    if pose:
        return pose
    if "?" in texto:
        return "curiosa"
    return POSES[zlib.crc32(texto.encode()) % 3]  # varia entre as 3 primeiras, fixa por texto


def _imagem(fonte: str) -> Image.Image:
    if fonte.lower().endswith(".mp4"):
        quadro = fonte + ".capa.jpg"
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", "1", "-i", fonte, "-frames:v", "1", quadro])
        img = Image.open(quadro).convert("RGB")
        os.remove(quadro)
        return img
    return Image.open(fonte).convert("RGB")


def _cobrir(img: Image.Image) -> Image.Image:
    esc = max(W / img.width, H / img.height)
    img = img.resize((math.ceil(img.width * esc), math.ceil(img.height * esc)), Image.Resampling.LANCZOS)
    x = (img.width - W) // 2
    y = int((img.height - H) * 0.25)  # rostos costumam estar no alto da imagem
    return img.crop((x, y, x + W, y + H))


def _linhas(texto: str, limite: int = 11) -> list[str]:
    linhas, cur = [], ""
    for p in texto.upper().split():
        if cur and len(cur) + len(p) + 1 > limite:
            linhas.append(cur)
            cur = p
        else:
            cur = f"{cur} {p}".strip()
    if cur:
        linhas.append(cur)
    return linhas[:4]


def _estrela(d: ImageDraw.ImageDraw, cx: float, cy: float, r: float, cor) -> None:
    f = r * 0.28
    d.polygon([(cx, cy - r), (cx + f, cy - f), (cx + r, cy), (cx + f, cy + f),
               (cx, cy + r), (cx - f, cy + f), (cx - r, cy), (cx - f, cy - f)], fill=cor)


def gerar(fonte: str, texto: str, saida: str, pose: str | None = None) -> str:
    """fonte: imagem (ou .mp4) do assunto; texto: 2 a 4 palavras."""
    base = _cobrir(_imagem(fonte))
    base = ImageEnhance.Color(base).enhance(1.15).convert("RGBA")

    # Tom roxo leve na imagem toda + véu escuro à esquerda (texto) e embaixo.
    base.alpha_composite(Image.new("RGBA", (W, H), (*INDIGO, 35)))
    veu = Image.new("L", (W, H))
    dv = ImageDraw.Draw(veu)
    for x in range(W):
        dv.line([(x, 0), (x, H)], fill=int(225 * max(0.0, min(1.0, (W * 0.56 - x) / (W * 0.36)))))
    camada = Image.new("RGBA", (W, H), (*NOITE, 255))
    camada.putalpha(veu)
    base.alpha_composite(camada)

    # Shion à direita, do cabelo até a cintura, saindo pela borda de baixo.
    nome = _pose(texto, pose)
    rec = Image.open(os.path.join(RECORTES, f"{nome}.png")).convert("RGBA")
    alt = int(H * 1.02)
    rec = rec.resize((int(rec.width * alt / rec.height), alt), Image.Resampling.LANCZOS)
    ox, oy = W - rec.width + int(rec.width * 0.2), int(H * 0.08)
    brilho = Image.new("RGBA", (W, H))
    ImageDraw.Draw(brilho).ellipse((ox + 40, oy - 20, ox + rec.width - 20, oy + rec.height * 0.75), fill=(*LAVANDA, 170))
    base.alpha_composite(brilho.filter(ImageFilter.GaussianBlur(70)))
    aura = Image.new("RGBA", rec.size, (*NEVOA, 0))
    aura.putalpha(rec.getchannel("A").filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(3)))
    base.alpha_composite(aura, (ox, oy))
    base.alpha_composite(rec, (ox, oy))

    # Texto: branco, última linha dourada, contorno grosso.
    fonte_txt = os.path.join(utils.font_dir(), "BeVietnamPro-Bold.ttf")
    linhas = _linhas(texto) or [""]
    tam = 148 if len(linhas) <= 2 else 116
    f = ImageFont.truetype(fonte_txt, tam)
    while tam > 70 and max(f.getlength(l) for l in linhas) > W * 0.6:
        tam -= 6
        f = ImageFont.truetype(fonte_txt, tam)
    passo = int(tam * 1.08)
    y = (H - passo * len(linhas)) // 2 - 10
    sombra = Image.new("RGBA", (W, H))
    ds = ImageDraw.Draw(sombra)
    txt = Image.new("RGBA", (W, H))
    dt = ImageDraw.Draw(txt)
    for i, linha in enumerate(linhas):
        cor = OURO if i == len(linhas) - 1 and len(linhas) > 1 else (255, 255, 255)
        ds.text((54 + 8, y + 10), linha, font=f, fill=(0, 0, 0, 220), stroke_width=12, stroke_fill=(0, 0, 0, 220))
        dt.text((54, y), linha, font=f, fill=cor, stroke_width=10, stroke_fill=NOITE)
        y += passo
    base.alpha_composite(sombra.filter(ImageFilter.GaussianBlur(8)))
    base.alpha_composite(txt)

    # Selo do canal no canto de cima.
    d = ImageDraw.Draw(base)
    fs = ImageFont.truetype(fonte_txt, 30)
    rot = "NE, SHION!"
    lw = fs.getlength(rot)
    d.rounded_rectangle((40, 30, 40 + lw + 78, 82), radius=26, fill=(*NOITE, 230), outline=(*LAVANDA, 255), width=3)
    _estrela(d, 70, 56, 14, (*OURO, 255))
    d.text((94, 56), rot, font=fs, fill=NEVOA, anchor="lm")

    base.convert("RGB").save(saida, quality=92)
    return saida

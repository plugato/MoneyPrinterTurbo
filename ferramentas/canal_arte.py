"""Artes do canal com a Shion: banner do YouTube e prévia de como ele aparece.

Rodar no host com o Python do ComfyUI (tem PIL e rembg):
    ~/AI/ComfyUI/.venv/bin/python ferramentas/canal_arte.py banner
    ~/AI/ComfyUI/.venv/bin/python ferramentas/canal_arte.py banner --fundo rua_33 --pose animada

Fundos e recortes ficam em resource/canal/_fundos (gerados com ferramentas/avatar.py).
"""
from __future__ import annotations

import argparse
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

RAIZ = Path(__file__).resolve().parent.parent
CANAL = RAIZ / "resource" / "canal"
FUNDOS = CANAL / "_fundos"
FONTE = RAIZ / "resource" / "fonts" / "BeVietnamPro-Bold.ttf"
FONTE_M = RAIZ / "resource" / "fonts" / "BeVietnamPro-Medium.ttf"

W, H = 2560, 1440
# Área que aparece em todo aparelho (regra do YouTube): 1546 x 423 no centro.
SEGURA = ((W - 1546) // 2, (H - 423) // 2, (W + 1546) // 2, (H + 423) // 2)

NOITE = (11, 10, 40)
VIOLETA = (81, 64, 127)
LAVANDA = (156, 120, 188)
LILAS = (200, 172, 214)
NEVOA = (231, 223, 246)
DOURADO = (212, 166, 64)

NOME = "SHION CURIOSIDADES"
TITULO = "Ne, você sabia?"
SUB = "Curiosidades de anime que ninguém te contou"
SELO = "VÍDEO NOVO TODO DIA · 12H E 19H"


def _cobrir(im: Image.Image, w: int, h: int) -> Image.Image:
    esc = max(w / im.width, h / im.height)
    im = im.resize((math.ceil(im.width * esc), math.ceil(im.height * esc)), Image.LANCZOS)
    x, y = (im.width - w) // 2, (im.height - h) // 2
    return im.crop((x, y, x + w, y + h))


def _estrela(d: ImageDraw.ImageDraw, cx: float, cy: float, r: float, cor) -> None:
    """Estrela de 4 pontas (a marca da Shion)."""
    f = r * 0.28
    pts = [(cx, cy - r), (cx + f, cy - f), (cx + r, cy), (cx + f, cy + f),
           (cx, cy + r), (cx - f, cy + f), (cx - r, cy), (cx - f, cy - f)]
    d.polygon(pts, fill=cor)


def _texto(base: Image.Image, xy, txt: str, fonte, cor, contorno=None, larg=0, sombra=True) -> None:
    camada = Image.new("RGBA", base.size)
    d = ImageDraw.Draw(camada)
    if sombra:
        s = Image.new("RGBA", base.size)
        ImageDraw.Draw(s).text((xy[0] + 6, xy[1] + 8), txt, font=fonte, fill=(*NOITE, 200),
                               stroke_width=larg, stroke_fill=(*NOITE, 200))
        base.alpha_composite(s.filter(ImageFilter.GaussianBlur(10)))
    d.text(xy, txt, font=fonte, fill=cor, stroke_width=larg, stroke_fill=contorno)
    base.alpha_composite(camada)


def banner(fundo: str, pose: str, saida: Path) -> Path:
    bg = _cobrir(Image.open(FUNDOS / f"{fundo}.png").convert("RGB"), W, H).convert("RGBA")

    # Escurece o lado do texto para dar leitura, sem apagar a rua.
    veu = Image.new("RGBA", (W, H))
    px = veu.load()
    for x in range(W):
        a = int(max(0.0, min(1.0, (1700 - x) / 1300)) * 150)
        for y in range(0, H, 1):
            px[x, y] = (*NOITE, a)
    bg.alpha_composite(veu)

    # Brilho lavanda atrás da Shion.
    brilho = Image.new("RGBA", (W, H))
    ImageDraw.Draw(brilho).ellipse((1620, 430, 2180, 1010), fill=(*LAVANDA, 150))
    bg.alpha_composite(brilho.filter(ImageFilter.GaussianBlur(90)))

    # Shion: do topo do cabelo até o peito, rosto dentro da área segura.
    rec = Image.open(FUNDOS / f"recorte_{pose}.png").convert("RGBA")
    rec = rec.crop((0, 0, rec.width, 1500))
    esc = 0.36
    rec = rec.resize((int(rec.width * esc), int(rec.height * esc)), Image.LANCZOS)
    # Some suave embaixo, para não parecer um busto recortado na TV.
    a = rec.getchannel("A")
    grad = Image.linear_gradient("L").resize(rec.size)
    corte = grad.point(lambda v: 255 if v < 150 else max(0, int(255 * (255 - v) / 105)))
    rec.putalpha(Image.composite(a, Image.new("L", rec.size, 0), corte))
    ox, oy = 1650, SEGURA[1] - int(55 * esc) - 10
    contorno = rec.getchannel("A").filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(4))
    aura = Image.new("RGBA", rec.size, (*NEVOA, 0))
    aura.putalpha(contorno.point(lambda v: int(v * 0.85)))
    bg.alpha_composite(aura, (ox, oy))
    bg.alpha_composite(rec, (ox, oy))

    # Textos, dentro da área segura.
    x0 = SEGURA[0] + 40
    f1 = ImageFont.truetype(str(FONTE), 132)
    f2 = ImageFont.truetype(str(FONTE_M), 46)
    f3 = ImageFont.truetype(str(FONTE), 34)
    f0 = ImageFont.truetype(str(FONTE), 38)
    _texto(bg, (x0 + 6, SEGURA[1] + 14), " ".join(NOME), f0, DOURADO, NOITE, 2)
    _texto(bg, (x0, SEGURA[1] + 62), TITULO, f1, NEVOA, VIOLETA, 6)
    _texto(bg, (x0 + 4, SEGURA[1] + 232), SUB, f2, LILAS, NOITE, 2)

    # Selo dourado.
    d = ImageDraw.Draw(bg)
    tb = d.textbbox((0, 0), SELO, font=f3)
    sx, sy = x0 + 4, SEGURA[1] + 318
    d.rounded_rectangle((sx, sy, sx + tb[2] + 64, sy + 64), radius=32, fill=(*NOITE, 220), outline=DOURADO, width=3)
    _estrela(d, sx + 30, sy + 32, 15, DOURADO)
    d.text((sx + 52, sy + 32 - (tb[1] + tb[3]) / 2), SELO, font=f3, fill=NEVOA)

    # Estrelinhas douradas espalhadas (presilhas dela).
    est = Image.new("RGBA", (W, H))
    de = ImageDraw.Draw(est)
    for cx, cy, r in [(1505, 560, 26), (1460, 640, 12), (2140, 585, 20), (2120, 860, 13), (560, 545, 10)]:
        _estrela(de, cx, cy, r, (*DOURADO, 255))
    bg.alpha_composite(est.filter(ImageFilter.GaussianBlur(6)))
    bg.alpha_composite(est)

    saida.parent.mkdir(parents=True, exist_ok=True)
    bg.convert("RGB").save(saida, quality=95) if saida.suffix == ".jpg" else bg.convert("RGB").save(saida, optimize=True)
    return saida


def perfil(fundo: str, pose: str, saida: Path, lado: int = 1024) -> Path:
    """Foto do canal: rosto da Shion sobre a mesma rua do banner, em círculo."""
    bg = _cobrir(Image.open(FUNDOS / f"{fundo}.png").convert("RGB"), lado * 2, lado * 2 * 1152 // 2016)
    bg = bg.crop((bg.width // 2 - lado // 2 + lado // 3, 0, bg.width // 2 + lado // 2 + lado // 3, lado))
    bg = bg.filter(ImageFilter.GaussianBlur(6)).convert("RGBA")
    bg.alpha_composite(Image.new("RGBA", bg.size, (*NOITE, 70)))
    brilho = Image.new("RGBA", bg.size)
    ImageDraw.Draw(brilho).ellipse((lado * .12, lado * .08, lado * .88, lado * .9), fill=(*LAVANDA, 170))
    bg.alpha_composite(brilho.filter(ImageFilter.GaussianBlur(lado // 10)))

    rec = Image.open(FUNDOS / f"recorte_{pose}.png").convert("RGBA")
    caixa = (20, 130, 1260, 1370)  # topo do cabelo até os ombros, rosto no centro
    rec = rec.crop(caixa).resize((lado, lado), Image.LANCZOS)
    contorno = rec.getchannel("A").filter(ImageFilter.MaxFilter(11)).filter(ImageFilter.GaussianBlur(5))
    aura = Image.new("RGBA", rec.size, (*NEVOA, 0))
    aura.putalpha(contorno.point(lambda v: int(v * 0.8)))
    bg.alpha_composite(aura, (0, 0))
    bg.alpha_composite(rec, (0, 0))

    est = Image.new("RGBA", bg.size)
    de = ImageDraw.Draw(est)
    for cx, cy, r in [(.17, .25, .045), (.86, .3, .03), (.12, .4, .018)]:
        _estrela(de, lado * cx, lado * cy, lado * r, (*DOURADO, 255))
    bg.alpha_composite(est.filter(ImageFilter.GaussianBlur(4)))
    bg.alpha_composite(est)

    quad = bg.convert("RGB")
    quad.save(saida)
    m = Image.new("L", (lado, lado), 0)
    ImageDraw.Draw(m).ellipse((0, 0, lado - 1, lado - 1), fill=255)
    red = Image.new("RGBA", (lado, lado))
    red.paste(quad, (0, 0), m)
    ImageDraw.Draw(red).ellipse((6, 6, lado - 7, lado - 7), outline=(*LILAS, 255), width=10)
    red.save(saida.with_name(saida.stem + "_redondo.png"))
    return saida


def previa(banner_png: Path, saida: Path) -> Path:
    """Mostra como o banner aparece na TV, no computador e no celular."""
    b = Image.open(banner_png).convert("RGB")
    tv = b.resize((1280, 720), Image.LANCZOS)
    pc = b.crop((0, SEGURA[1], W, SEGURA[3])).resize((1280, 212), Image.LANCZOS)
    cel = b.crop(SEGURA).resize((1280, int(1280 * 423 / 1546)), Image.LANCZOS)
    f = ImageFont.truetype(str(FONTE), 28)
    blocos = [("TV (imagem inteira)", tv), ("Computador", pc), ("Celular (área segura)", cel)]
    alt = sum(im.height + 60 for _, im in blocos) + 20
    c = Image.new("RGB", (1320, alt), NOITE)
    d = ImageDraw.Draw(c)
    y = 20
    for nome, im in blocos:
        d.text((20, y), nome, font=f, fill=LILAS)
        c.paste(im, (20, y + 40))
        y += im.height + 60
    c.save(saida, quality=88)
    return saida


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("modo", choices=["banner", "perfil"])
    ap.add_argument("--fundo", default="rua_33")
    ap.add_argument("--pose", default="animada")
    ap.add_argument("--saida", default=str(CANAL / "banner_youtube.png"))
    a = ap.parse_args()
    if a.modo == "perfil":
        print(perfil(a.fundo, a.pose, CANAL / "perfil.png"))
        return
    out = banner(a.fundo, a.pose, Path(a.saida))
    p = previa(out, out.with_name(out.stem + "_previa.jpg"))
    print(out, p)


if __name__ == "__main__":
    main()

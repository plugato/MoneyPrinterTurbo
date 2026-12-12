"""Prepara os sprites da Shion para aparecer nos vídeos (roda no host, uma vez).

Para cada expressão da folha: gera a variação de boca aberta/fechada só na
região da boca (inpaint no ComfyUI), cola de volta com borda suave (o resto
da imagem fica idêntico) e recorta o fundo com rembg (isnet-anime).

    ~/AI/ComfyUI/.venv/bin/python ferramentas/avatar_sprites.py [expressao ...]

Saída: resource/avatar/sprites/<expressao>_0.png (boca fechada) e _1.png (aberta),
RGBA, só do peito para cima.
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parent))
import avatar as A  # noqa: E402

FOLHA = A.RAIZ / "folha"
SAIDA = A.RAIZ / "sprites"
CORTE_Y = 1420   # corta a imagem (1248x1824) abaixo do peito
LARGURA = 840    # sprite final (o vídeo mostra em ~420 px)

# centro da boca (x, y) em cada imagem da folha, e o estado da boca original
BOCAS = {
    "neutra":   ((645, 990), 0),
    "falando":  ((637, 1012), 1),
    "surpresa": ((635, 1012), 1),
    "pensando": ((632, 1000), 0),
    "feliz":    ((622, 980), 1),
    "misterio": ((612, 982), 0, 100, 62),
}
PROMPT_BOCA = {
    0: "(closed mouth:1.4), light smile",
    1: "(open mouth:1.4), talking, small open mouth",
}


def _mascara(tam: tuple[int, int], centro: tuple[int, int], rx=78, ry=58, borrar=0) -> Image.Image:
    m = Image.new("L", tam, 0)
    x, y = centro
    ImageDraw.Draw(m).ellipse((x - rx, y - ry, x + rx, y + ry), fill=255)
    return m.filter(ImageFilter.GaussianBlur(borrar)) if borrar else m


def _rodar(grafo: dict) -> bytes:
    r = requests.post(f"{A.URL}/prompt", json={"prompt": grafo, "client_id": str(uuid.uuid4())})
    r.raise_for_status()
    pid = r.json()["prompt_id"]
    while True:
        h = requests.get(f"{A.URL}/history/{pid}").json()
        if pid in h:
            if h[pid].get("status", {}).get("status_str") == "error":
                raise RuntimeError(json.dumps(h[pid]["status"])[:800])
            img = h[pid]["outputs"]["9"]["images"][0]
            return requests.get(f"{A.URL}/view", params=img).content
        time.sleep(1)


def boca(base: Path, centro: tuple[int, int], estado: int, seed: int, tmp: Path, rx=78, ry=58) -> Image.Image:
    """Inpaint só na boca e cola de volta com borda suave."""
    orig = Image.open(base).convert("RGB")
    mpath = tmp / f"mask_{base.stem}.png"
    _mascara(orig.size, centro, rx, ry).save(mpath)
    nome_img, nome_m = A._enviar(base), A._enviar(mpath)
    pos = f"{A.PERSONAGEM}, {PROMPT_BOCA[estado]}, face, {A.QUALIDADE}"
    g = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": A.CKPT}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["1", 1], "text": pos}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["1", 1], "text": A.NEGATIVO}},
        "10": {"class_type": "LoadImage", "inputs": {"image": nome_img}},
        "11": {"class_type": "LoadImageMask", "inputs": {"image": nome_m, "channel": "red"}},
        "12": {"class_type": "VAEEncode", "inputs": {"pixels": ["10", 0], "vae": ["1", 2]}},
        "4": {"class_type": "SetLatentNoiseMask", "inputs": {"samples": ["12", 0], "mask": ["11", 0]}},
        "5": {"class_type": "KSampler", "inputs": {
            "model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["4", 0],
            "seed": seed, "steps": 26, "cfg": 5.5, "sampler_name": "euler_ancestral",
            "scheduler": "normal", "denoise": float(os.environ.get("AVATAR_DENOISE", 0.82))}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "9": {"class_type": "SaveImage", "inputs": {"images": ["8", 0], "filename_prefix": "boca"}},
    }
    novo = Image.open(__import__("io").BytesIO(_rodar(g))).convert("RGB").resize(orig.size)
    # a volta pelo VAE muda levemente o tom da pele: iguala a média num anel em volta da boca
    import numpy as np
    anel = np.array(_mascara(orig.size, centro, rx + 6, ry + 6)) > 0
    anel &= ~(np.array(_mascara(orig.size, centro, rx - 14, ry - 14)) > 0)
    a, b = np.asarray(orig, dtype=np.float32), np.asarray(novo, dtype=np.float32)
    b = np.clip(b + (a[anel].mean(0) - b[anel].mean(0)), 0, 255).astype(np.uint8)
    novo = Image.fromarray(b)
    suave = _mascara(orig.size, centro, rx=rx - 8, ry=ry - 8, borrar=9)
    return Image.composite(novo, orig, suave)


def main() -> None:
    from rembg import new_session, remove

    sessao = new_session("isnet-anime")
    SAIDA.mkdir(parents=True, exist_ok=True)
    tmp = SAIDA / "_tmp"
    tmp.mkdir(exist_ok=True)
    nomes = sys.argv[1:] or list(BOCAS)
    for nome in nomes:
        centro, estado, *raio = BOCAS[nome]
        base = FOLHA / f"{nome}.png"
        orig = Image.open(base).convert("RGB")
        outra = boca(base, centro, 1 - estado, seed=int(os.environ.get("AVATAR_SEED", 777)), tmp=tmp, **dict(zip(("rx", "ry"), raio)))
        outra.save(tmp / f"{nome}_{1 - estado}.png")
        # o recorte do fundo vem da original e vale para as duas (bordas idênticas)
        alfa = remove(orig, session=sessao, only_mask=True, post_process_mask=True).convert("L")
        for est, im in ((estado, orig), (1 - estado, outra)):
            rgba = im.copy()
            rgba.putalpha(alfa)
            rgba = rgba.crop((0, 0, rgba.width, CORTE_Y))
            rgba = rgba.resize((LARGURA, round(CORTE_Y * LARGURA / rgba.width)), Image.LANCZOS)
            rgba.save(SAIDA / f"{nome}_{est}.png")
        print(nome, "ok", flush=True)


if __name__ == "__main__":
    main()

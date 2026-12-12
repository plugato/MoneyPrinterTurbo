"""Gera a personagem do canal (Shion) no ComfyUI local com Animagine XL 4.0.

Roda no host (precisa do ComfyUI em 127.0.0.1:8188 e do modelo
animagine-xl-4.0-opt.safetensors em models/checkpoints).

    python3 ferramentas/avatar.py explorar [n]          # n variações do design base
    python3 ferramentas/avatar.py folha <imagem.png>    # expressões e poses a partir da escolhida
    python3 ferramentas/avatar.py livre "<tags>" [n]    # cena livre com a personagem

As imagens saem em resource/avatar/<modo>/ e uma prancha.jpg com todas.
"""

from __future__ import annotations

import json
import random
import sys
import time
import uuid
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont

URL = "http://127.0.0.1:8188"
CKPT = "animagine-xl-4.0-opt.safetensors"
RAIZ = Path(__file__).resolve().parent.parent / "resource" / "avatar"

# Identidade visual: estas tags definem a Shion. Mexa aqui para mudar o design.
PERSONAGEM = (
    "1girl, solo, original character, adult woman, young adult, slender, "
    "medium hair, wavy bob, (pastel lavender hair:1.2), gradient hair, (vivid violet hair ends:1.2), "
    "side-swept bangs, one long ahoge, two gold four-pointed star hairclips on right side, "
    "lavender sprig hair ornament on left side, "
    "violet eyes, long eyelashes, purple four-pointed sparkle facial mark under left eye, "
    "purple and white headphones around neck, black choker with gold star pendant, "
    "oversized dark indigo hoodie, white drawstrings"
)
QUALIDADE = "masterpiece, best quality, high score, great score, absurdres, newest, anime coloring, clean lineart"
ESTILO = "purple theme, soft violet lighting, lilac and indigo color palette"
NEGATIVO = (
    "lowres, bad anatomy, bad hands, extra digits, fewer digits, missing fingers, text, error, "
    "cropped, worst quality, low quality, low score, bad score, average score, signature, "
    "watermark, username, blurry, child, loli, nsfw, cleavage, multiple girls, multiple views"
)
# para expressões de personalidade: tira o ar de susto/preocupação
SEM_SUSTO = (
    ", scared, frightened, worried, nervous, shocked, wide-eyed, constricted pupils, tears, frown, sad, anxious"
)

FOLHA = {
    "neutra": "gentle smile, looking at viewer, upper body, simple background, lavender background",
    "falando": "(open mouth:1.3), talking, explaining, raised index finger, looking at viewer, upper body, simple background",
    "surpresa": "(surprised:1.4), (wide eyes:1.2), (open mouth:1.3), (hands on own cheeks:1.2), upper body, simple background",
    "pensando": "(thinking:1.3), (hand on own chin:1.3), looking up, curious, upper body, simple background",
    "feliz": "(happy:1.3), (closed eyes:1.3), (open mouth smile:1.2), (peace sign:1.3), upper body, simple background",
    "misterio": "(smirk:1.2), (index finger to lips:1.4), (shushing:1.3), half-closed eyes, mysterious, dim purple light, upper body, dark background",
    # personalidade: fã animada, confiante e sapeca (nunca assustada)
    "animada": "(excited:1.3), (sparkling eyes:1.3), (:d:1.2), open mouth smile, light blush, leaning forward, energetic, looking at viewer, upper body, simple background",
    "explicando": "(confident smile:1.4), (smug:1.1), (raised index finger:1.3), explaining, closed mouth, looking at viewer, upper body, simple background",
    "sapeca": "(one eye closed:1.4), (wink:1.4), (playful smirk:1.3), tongue out, mischievous, looking at viewer, upper body, simple background",
    "curiosa": "(curious:1.3), (head tilt:1.4), light smile, (raised eyebrow:1.2), interested, looking at viewer, upper body, simple background",
    "corpo": "full body, standing, waving, sneakers, black shorts, black thighhighs, simple background",
    "estudio": "sitting at desk, microphone, streaming setup, monitors, cozy room at night, neon purple lights, upper body",
}


def _grafo(positivo: str, seed: int, w: int, h: int, imagem: str | None = None, denoise: float = 1.0) -> dict:
    g: dict = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": CKPT}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["1", 1], "text": positivo}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["1", 1], "text": NEGATIVO}},
        "5": {"class_type": "KSampler", "inputs": {
            "model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["4", 0],
            "seed": seed, "steps": 28, "cfg": 5.0, "sampler_name": "euler_ancestral",
            "scheduler": "normal", "denoise": denoise}},
        # hires fix: amplia em pixels (lanczos) 1.5x e refina; no latente "nearest" deixava o traço serrilhado (rosto e cabelo mais nítidos)
        "12": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "13": {"class_type": "ImageScaleBy", "inputs": {"image": ["12", 0], "upscale_method": "lanczos", "scale_by": 1.5}},
        "6": {"class_type": "VAEEncode", "inputs": {"pixels": ["13", 0], "vae": ["1", 2]}},
        "7": {"class_type": "KSampler", "inputs": {
            "model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["6", 0],
            "seed": seed, "steps": 18, "cfg": 5.0, "sampler_name": "euler_ancestral",
            "scheduler": "normal", "denoise": 0.45}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["1", 2]}},
        "9": {"class_type": "SaveImage", "inputs": {"images": ["8", 0], "filename_prefix": "avatar"}},
    }
    if imagem:
        g["10"] = {"class_type": "LoadImage", "inputs": {"image": imagem}}
        g["11"] = {"class_type": "ImageScale", "inputs": {"image": ["10", 0], "upscale_method": "lanczos", "width": w, "height": h, "crop": "center"}}
        g["4"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["11", 0], "vae": ["1", 2]}}
    else:
        g["4"] = {"class_type": "EmptyLatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}}
    return g


def _enviar(caminho: Path) -> str:
    with open(caminho, "rb") as f:
        r = requests.post(f"{URL}/upload/image", files={"image": (caminho.name, f, "image/png")}, data={"overwrite": "true"})
    r.raise_for_status()
    return r.json()["name"]


def gerar(positivo: str, destino: Path, seed: int | None = None, w: int = 832, h: int = 1216,
          imagem: str | None = None, denoise: float = 1.0) -> Path:
    seed = seed if seed is not None else random.randint(1, 2**31)
    cid = str(uuid.uuid4())
    r = requests.post(f"{URL}/prompt", json={"prompt": _grafo(positivo, seed, w, h, imagem, denoise), "client_id": cid})
    r.raise_for_status()
    pid = r.json()["prompt_id"]
    while True:
        hist = requests.get(f"{URL}/history/{pid}").json()
        if pid in hist:
            st = hist[pid].get("status", {})
            if st.get("status_str") == "error":
                raise RuntimeError(json.dumps(st)[:800])
            outs = hist[pid]["outputs"]["9"]["images"]
            break
        time.sleep(1.5)
    img = outs[0]
    dados = requests.get(f"{URL}/view", params={"filename": img["filename"], "subfolder": img["subfolder"], "type": img["type"]}).content
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_bytes(dados)
    destino.with_suffix(".json").write_text(json.dumps({"seed": seed, "prompt": positivo, "denoise": denoise, "base": imagem}, ensure_ascii=False, indent=1))
    print(f"{destino.name}  seed={seed}", flush=True)
    return destino


def prancha(pasta: Path, colunas: int = 4) -> Path:
    imgs = sorted(p for p in pasta.glob("*.png"))
    if not imgs:
        raise SystemExit("nada gerado")
    tw, th = 300, 438
    linhas = (len(imgs) + colunas - 1) // colunas
    folha = Image.new("RGB", (colunas * tw, linhas * (th + 28)), (24, 16, 36))
    d = ImageDraw.Draw(folha)
    try:
        fonte = ImageFont.truetype("resource/fonts/STHeitiMedium.ttc", 20)
    except OSError:
        fonte = ImageFont.load_default()
    for i, p in enumerate(imgs):
        im = Image.open(p).convert("RGB")
        im.thumbnail((tw, th))
        x, y = (i % colunas) * tw, (i // colunas) * (th + 28)
        folha.paste(im, (x + (tw - im.width) // 2, y))
        d.text((x + 8, y + th + 2), p.stem, fill=(220, 200, 255), font=fonte)
    saida = pasta / "prancha.jpg"
    folha.save(saida, quality=88)
    return saida


def main() -> None:
    modo = sys.argv[1] if len(sys.argv) > 1 else "explorar"
    if modo == "explorar":
        n = int(sys.argv[2]) if len(sys.argv) > 2 else 8
        pasta = RAIZ / "explorar"
        enquadres = ["upper body, looking at viewer, gentle smile, simple background, lavender background",
                     "cowboy shot, looking at viewer, smile, hand on hip, simple background, gradient background"]
        for i in range(n):
            gerar(f"{PERSONAGEM}, {enquadres[i % 2]}, {ESTILO}, {QUALIDADE}", pasta / f"v{i + 1:02d}.png")
        print(prancha(pasta))
    elif modo == "folha":
        base = Path(sys.argv[2])
        info = json.loads(base.with_suffix(".json").read_text())
        nome = _enviar(base)
        pasta = RAIZ / "folha"
        for chave, pose in FOLHA.items():
            # mesma semente e a imagem escolhida como ponto de partida = mesma personagem
            refazer = chave in ("corpo", "estudio")
            gerar(f"{PERSONAGEM}, {pose}, {ESTILO}, {QUALIDADE}", pasta / f"{chave}.png", seed=info["seed"],
                  imagem=None if refazer else nome, denoise=1.0 if refazer else 0.78)
        print(prancha(pasta))
    elif modo == "livre":
        tags = sys.argv[2]
        n = int(sys.argv[3]) if len(sys.argv) > 3 else 4
        pasta = RAIZ / "livre"
        for i in range(n):
            gerar(f"{PERSONAGEM}, {tags}, {ESTILO}, {QUALIDADE}", pasta / f"{int(time.time())}_{i}.png")
        print(prancha(pasta))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()

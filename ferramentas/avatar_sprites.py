"""Prepara os sprites da Shion para aparecer nos vídeos (roda no host).

Para cada expressão da folha, gera por inpaint no ComfyUI só a região da boca
(fechada / entreaberta / aberta) e a dos olhos (fechados, para piscar), cola de
volta com borda suave (o resto da imagem fica idêntico) e recorta o fundo com
rembg (isnet-anime).

    ~/AI/ComfyUI/.venv/bin/python ferramentas/avatar_sprites.py gerar [expressao ...]
    ~/AI/ComfyUI/.venv/bin/python ferramentas/avatar_sprites.py montar
    ~/AI/ComfyUI/.venv/bin/python ferramentas/avatar_sprites.py conferir   # prancha das bocas/olhos

"gerar" salva as imagens inteiras em resource/avatar/sprites/_fontes/ (a melhor de
cada uma pode ser trocada à mão); "montar" combina e recorta em
resource/avatar/sprites/<expressao>_b<0|1|2>_o<0|1>.png
(b = boca 0 fechada, 1 entreaberta, 2 aberta; o = olhos 0 abertos, 1 fechados).
"""

from __future__ import annotations

import io
import json
import sys
import time
import uuid
from pathlib import Path

import numpy as np
import requests
from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parent))
import avatar as A  # noqa: E402

FOLHA = A.RAIZ / "folha"
SAIDA = A.RAIZ / "sprites"
FONTES = SAIDA / "_fontes"
CORTE_Y = 1420   # corta a imagem (1248x1824) abaixo do peito
LARGURA = 840    # sprite final (o vídeo mostra em ~440 px)

# boca: centro, raio x/y, estado da boca na imagem original
# olhos: centros dos dois olhos (None = expressão já de olhos fechados, não pisca)
REGIOES = {
    "neutra":   {"boca": ((645, 990), (78, 58)), "orig": 0, "olhos": [(465, 816), (775, 795)]},
    "falando":  {"boca": ((637, 1012), (78, 58)), "orig": 2, "olhos": [(463, 831), (759, 787)]},
    "surpresa": {"boca": ((635, 1012), (78, 58)), "orig": 2, "olhos": [(476, 824), (765, 802)]},
    "pensando": {"boca": ((632, 1000), (78, 58)), "orig": 0, "olhos": [(472, 822), (768, 786)]},
    "feliz":    {"boca": ((622, 982), (112, 72)), "orig": 2, "olhos": None},
    "misterio": {"boca": ((612, 982), (100, 62)), "orig": 0, "olhos": [(469, 829), (765, 786)]},
    "animada":    {"boca": ((627, 1013), (88, 62)), "orig": 2, "olhos": [(453, 840), (767, 800)]},
    "explicando": {"boca": ((643, 993), (98, 58)), "orig": 0, "olhos": [(473, 827), (780, 793)]},
    "sapeca":     {"boca": ((613, 995), (98, 62)), "orig": 0, "olhos": [(480, 833), (800, 800)]},
    "curiosa":    {"boca": ((633, 983), (92, 56)), "orig": 0, "olhos": [(480, 827), (773, 793)]},
}
PROMPT = {
    "b0": "(closed mouth:1.4), light smile",
    # boca falando sempre sorrindo: o "O" redondo deixava cara de susto
    "b1": "(smile:1.3), (parted lips:1.3), slightly open mouth, cheerful",
    "b2": "(open mouth smile:1.4), :d, happy, cheerful talking",
    "o1": "(closed eyes:1.5), eyelashes, calm",
}
# sementes/força que deram certo em cada uma (o resto usa o padrão)
AJUSTE = {  # sementes escolhidas à mão
    ("surpresa", "b0"): (33, 1.0), ("feliz", "b0"): (5, 1.0), ("feliz", "b1"): (6, 1.0), ("misterio", "b2"): (11, 1.0), ("pensando", "b2"): (4242, 0.9)}
OLHO_R = (96, 66)


def _mascara(tam, elipses, borrar=0) -> Image.Image:
    m = Image.new("L", tam, 0)
    d = ImageDraw.Draw(m)
    for (x, y), (rx, ry) in elipses:
        d.ellipse((x - rx, y - ry, x + rx, y + ry), fill=255)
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


def inpaint(base: Path, elipses, prompt: str, seed: int, denoise: float) -> Image.Image:
    """Refaz só as elipses e devolve a imagem inteira já colada sobre a original."""
    orig = Image.open(base).convert("RGB")
    mpath = FONTES / f"_mask_{base.stem}.png"
    _mascara(orig.size, elipses).save(mpath)
    nome_img, nome_m = A._enviar(base), A._enviar(mpath)
    g = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": A.CKPT}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["1", 1], "text": f"{A.PERSONAGEM}, {prompt}, face, {A.QUALIDADE}"}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["1", 1], "text": A.NEGATIVO}},
        "10": {"class_type": "LoadImage", "inputs": {"image": nome_img}},
        "11": {"class_type": "LoadImageMask", "inputs": {"image": nome_m, "channel": "red"}},
        "12": {"class_type": "VAEEncode", "inputs": {"pixels": ["10", 0], "vae": ["1", 2]}},
        "4": {"class_type": "SetLatentNoiseMask", "inputs": {"samples": ["12", 0], "mask": ["11", 0]}},
        "5": {"class_type": "KSampler", "inputs": {
            "model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["4", 0],
            "seed": seed, "steps": 26, "cfg": 5.5, "sampler_name": "euler_ancestral",
            "scheduler": "normal", "denoise": denoise}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "9": {"class_type": "SaveImage", "inputs": {"images": ["8", 0], "filename_prefix": "inpaint"}},
    }
    novo = Image.open(io.BytesIO(_rodar(g))).convert("RGB").resize(orig.size)
    # a volta pelo VAE muda levemente o tom da pele: iguala a média num anel em volta
    grande = [(c, (rx + 6, ry + 6)) for c, (rx, ry) in elipses]
    peq = [(c, (rx - 14, ry - 14)) for c, (rx, ry) in elipses]
    anel = (np.array(_mascara(orig.size, grande)) > 0) & ~(np.array(_mascara(orig.size, peq)) > 0)
    a, b = np.asarray(orig, dtype=np.float32), np.asarray(novo, dtype=np.float32)
    b = np.clip(b + (a[anel].mean(0) - b[anel].mean(0)), 0, 255).astype(np.uint8)
    return Image.fromarray(b)


def gerar(nomes: list[str]) -> None:
    FONTES.mkdir(parents=True, exist_ok=True)
    for nome in nomes:
        r = REGIOES[nome]
        base = FOLHA / f"{nome}.png"
        for k in (0, 1, 2):
            if k == r["orig"]:
                continue
            seed, dn = AJUSTE.get((nome, f"b{k}"), (777, 0.85 if k == 1 else 0.82))
            inpaint(base, [r["boca"]], PROMPT[f"b{k}"], seed, dn).save(FONTES / f"{nome}_b{k}.png")
        if r["olhos"]:
            seed, dn = AJUSTE.get((nome, "o1"), (99, 1.0))
            inpaint(base, [(c, OLHO_R) for c in r["olhos"]], PROMPT["o1"], seed, dn).save(FONTES / f"{nome}_o1.png")
        print(nome, "gerado", flush=True)


def _suave(tam, elipses) -> Image.Image:
    return _mascara(tam, [(c, (rx - 8, ry - 8)) for c, (rx, ry) in elipses], borrar=9)


def montar() -> None:
    from rembg import new_session, remove

    sessao = new_session("isnet-anime")
    for nome, r in REGIOES.items():
        orig = Image.open(FOLHA / f"{nome}.png").convert("RGB")
        alfa = remove(orig, session=sessao, only_mask=True, post_process_mask=True).convert("L")
        m_boca = _suave(orig.size, [r["boca"]])
        bocas = {k: (orig if k == r["orig"] else Image.open(FONTES / f"{nome}_b{k}.png").convert("RGB")) for k in (0, 1, 2)}
        olhos = None
        if r["olhos"]:
            olhos = (Image.open(FONTES / f"{nome}_o1.png").convert("RGB"), _suave(orig.size, [(c, OLHO_R) for c in r["olhos"]]))
        for k, img_b in bocas.items():
            com_boca = Image.composite(img_b, orig, m_boca)
            for o in (0, 1):
                im = com_boca
                if o and olhos:
                    im = Image.composite(olhos[0], com_boca, olhos[1])
                rgba = im.copy()
                rgba.putalpha(alfa)
                rgba = rgba.crop((0, 0, rgba.width, CORTE_Y))
                rgba = rgba.resize((LARGURA, round(CORTE_Y * LARGURA / rgba.width)), Image.Resampling.LANCZOS)
                rgba.save(SAIDA / f"{nome}_b{k}_o{o}.png")
        print(nome, "montado", flush=True)


def conferir(destino: str) -> None:
    linhas = []
    for nome, r in REGIOES.items():
        (bx, by), _ = r["boca"]
        cel = []
        for k in (0, 1, 2):
            im = Image.open(SAIDA / f"{nome}_b{k}_o0.png")
            s = im.width / 1248
            cel.append(im.crop((int((bx - 140) * s), int((by - 110) * s), int((bx + 140) * s), int((by + 110) * s))).resize((210, 165)))
        im = Image.open(SAIDA / f"{nome}_b0_o1.png")
        s = im.width / 1248
        cel.append(im.crop((int(380 * s), int(700 * s), int(880 * s), int(920 * s))).resize((375, 165)))
        linhas.append(cel)
    f = Image.new("RGB", (3 * 210 + 375, 165 * len(linhas)), (40, 30, 60))
    for i, cel in enumerate(linhas):
        x = 0
        for c in cel:
            f.paste(c, (x, i * 165), c)
            x += c.width
    f.save(destino)


if __name__ == "__main__":
    modo = sys.argv[1] if len(sys.argv) > 1 else "gerar"
    if modo == "gerar":
        gerar(sys.argv[2:] or list(REGIOES))
    elif modo == "montar":
        montar()
    elif modo == "conferir":
        conferir(sys.argv[2] if len(sys.argv) > 2 else str(SAIDA / "_conferir.jpg"))
    else:
        raise SystemExit(__doc__)

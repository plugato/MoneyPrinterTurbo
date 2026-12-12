"""Anima as imagens das cenas com IA local (ComfyUI + Wan 2.1 Fun InP 1.3B).

A imagem escolhida pelo editor vira o primeiro quadro de um clipe curto com
movimento de verdade (cabelo, roupa, partículas, câmera leve). O personagem
continua o mesmo da imagem, ao contrário do texto→vídeo, que inventa a cena.

Os clipes ficam em <pasta da tarefa>/anim/ com um nome que depende da imagem e
dos parâmetros: o re-render reaproveita o que já foi gerado. Qualquer falha
deixa a cena como imagem parada (o slideshow faz o movimento de câmera).

Configuração ([app] do config.toml):
    comfyui_animate_scenes   0 = desligado, N = até N cenas por vídeo, -1 = todas
    comfyui_i2v_unet_name    padrão wan2.1_fun_inp_1.3B_bf16.safetensors
    comfyui_clip_vision_name padrão clip_vision_h.safetensors
    comfyui_animate_steps    padrão 20
    comfyui_animate_width    largura do clipe em retrato (padrão 480)
"""

from __future__ import annotations

import hashlib
import math
import os
import time
import uuid

import requests
from loguru import logger
from PIL import Image

from app.config import config
from app.services import comfyui_local

FPS = comfyui_local.FPS  # 16
MAX_FRAMES = 81  # ~5 s, limite do Wan
# Prompt neutro: só movimento, sem pedir elementos novos (pedir "cabelo",
# "piscar" fazia a IA inventar personagens que não estavam na imagem).
PROMPT = (
    "the exact same image comes alive with subtle motion, gentle wind, slight ambient movement, "
    "very slow smooth camera push in, the scene and every character stay exactly the same, "
    "same composition, same art style, same colors, stable, high quality"
)
NEGATIVE = (
    "new character, new person, face change, morphing, transformation, deformed, extra limbs, "
    "distorted, flicker, fast motion, scene change, blurry, low quality, watermark, text, "
    "subtitles, color shift, overexposed"
)


def max_scenes() -> int:
    try:
        return int(config.app.get("comfyui_animate_scenes", 0) or 0)
    except (TypeError, ValueError):
        return 0


def enabled() -> bool:
    return max_scenes() != 0 and comfyui_local.is_enabled()


def _size(target: tuple[int, int]) -> tuple[int, int]:
    """Resolução do clipe: mesma proporção do vídeo final, múltiplos de 16."""
    short = int(config.app.get("comfyui_animate_width", 480) or 480)
    w, h = target
    if w <= h:
        cw, ch = short, short * h / w
    else:
        cw, ch = short * w / h, short
    return int(round(cw / 16)) * 16, int(round(ch / 16)) * 16


def _frames_for(seconds: float) -> int:
    n = min(MAX_FRAMES, max(17, math.ceil(seconds * FPS) + 1))
    return ((n - 1) // 4) * 4 + 1


def _cover(path: str, size: tuple[int, int]) -> Image.Image:
    img = Image.open(path).convert("RGB")
    scale = max(size[0] / img.width, size[1] / img.height)
    img = img.resize((math.ceil(img.width * scale), math.ceil(img.height * scale)), Image.Resampling.LANCZOS)
    left, top = (img.width - size[0]) // 2, (img.height - size[1]) // 2
    return img.crop((left, top, left + size[0], top + size[1]))


def _workflow(image_name: str, width: int, height: int, frames: int, seed: int, steps: int) -> dict:
    s = comfyui_local.load_settings()
    unet = str(config.app.get("comfyui_i2v_unet_name", "") or "wan2.1_fun_inp_1.3B_bf16.safetensors")
    vision = str(config.app.get("comfyui_clip_vision_name", "") or "clip_vision_h.safetensors")
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": unet, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": s.clip, "type": "wan", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": s.vae}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": PROMPT, "clip": ["2", 0]}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": NEGATIVE, "clip": ["2", 0]}},
        "6": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "7": {"class_type": "CLIPVisionLoader", "inputs": {"clip_name": vision}},
        "8": {"class_type": "CLIPVisionEncode", "inputs": {"clip_vision": ["7", 0], "image": ["6", 0], "crop": "none"}},
        "9": {"class_type": "WanFunInpaintToVideo", "inputs": {
            "positive": ["4", 0], "negative": ["5", 0], "vae": ["3", 0], "width": width, "height": height,
            "length": frames, "batch_size": 1, "clip_vision_output": ["8", 0], "start_image": ["6", 0]}},
        "10": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": 8.0}},
        "11": {"class_type": "KSampler", "inputs": {
            "model": ["10", 0], "positive": ["9", 0], "negative": ["9", 1], "latent_image": ["9", 2],
            "seed": seed, "steps": steps, "cfg": 6.0, "sampler_name": "uni_pc", "scheduler": "simple", "denoise": 1.0}},
        "12": {"class_type": "VAEDecode", "inputs": {"samples": ["11", 0], "vae": ["3", 0]}},
        "13": {"class_type": "CreateVideo", "inputs": {"images": ["12", 0], "fps": float(FPS)}},
        "14": {"class_type": "SaveVideo", "inputs": {"video": ["13", 0], "filename_prefix": "video/mpt_anim", "format": "mp4", "codec": "h264"}},
    }


def animate_image(image_path: str, out_path: str, size: tuple[int, int], seconds: float, steps: int = 20) -> str:
    """Gera ``out_path`` (mp4, 16 fps) a partir de ``image_path``."""
    s = comfyui_local.load_settings()
    width, height = size
    frames = _frames_for(seconds)
    tmp = out_path + ".start.png"
    _cover(image_path, size).save(tmp)
    try:
        with open(tmp, "rb") as fh:
            up = requests.post(f"{s.base_url}/upload/image",
                               files={"image": (f"mpt_{uuid.uuid4().hex[:10]}.png", fh, "image/png")},
                               data={"overwrite": "true"}, timeout=60)
        up.raise_for_status()
        name = up.json()["name"]
    finally:
        os.remove(tmp)
    seed = int(hashlib.md5(image_path.encode()).hexdigest()[:8], 16) % 2**31
    resp = requests.post(f"{s.base_url}/prompt",
                         json={"prompt": _workflow(name, width, height, frames, seed, steps)}, timeout=30)
    if not resp.ok:
        raise comfyui_local.ComfyUIError(f"ComfyUI recusou o fluxo: {resp.text[:300]}")
    prompt_id = resp.json()["prompt_id"]
    deadline = time.time() + s.timeout
    while True:
        if time.time() > deadline:
            requests.post(f"{s.base_url}/interrupt", timeout=5)
            raise comfyui_local.ComfyUIError(f"timeout de {s.timeout}s animando {os.path.basename(image_path)}")
        entry = requests.get(f"{s.base_url}/history/{prompt_id}", timeout=15).json().get(prompt_id)
        if entry:
            break
        time.sleep(3)
    status = entry.get("status", {})
    if status.get("status_str") != "success":
        msgs = [m[1].get("exception_message", "") for m in status.get("messages", []) if m and m[0] == "execution_error"]
        raise comfyui_local.ComfyUIError(f"ComfyUI falhou: {' '.join(msgs)[:300]}")
    for node in entry["outputs"].values():
        for item in node.get("videos", []) + node.get("images", []):
            r = requests.get(f"{s.base_url}/view", params={"filename": item["filename"],
                             "subfolder": item.get("subfolder", ""), "type": item.get("type", "output")}, timeout=120)
            r.raise_for_status()
            with open(out_path + ".part", "wb") as fh:
                fh.write(r.content)
            os.replace(out_path + ".part", out_path)
            return out_path
    raise comfyui_local.ComfyUIError("ComfyUI não devolveu vídeo")


def _free_vram() -> None:
    try:
        requests.post(f"{comfyui_local.load_settings().base_url}/free",
                      json={"unload_models": True, "free_memory": True}, timeout=10)
        time.sleep(2)
    except Exception:
        pass


def _smaller(size: tuple[int, int], factor: float) -> tuple[int, int]:
    return tuple(max(256, int(round(v * factor / 16)) * 16) for v in size)  # type: ignore[return-value]


def _animate_with_retry(image: str, out: str, size: tuple[int, int], seconds: float, steps: int, label: int) -> bool:
    """Falta de memória na placa (apps abertos usam VRAM): libera e tenta menor."""
    for attempt, factor in enumerate((1.0, 1.0, 0.85)):
        try:
            animate_image(image, out, _smaller(size, factor), seconds, steps)
            return True
        except Exception as exc:
            oom = "memory" in str(exc).lower()
            if not oom or attempt == 2:
                logger.warning(f"animação: cena {label} fica parada: {exc}")
                return False
            logger.info(f"animação: cena {label} sem memória na placa, liberando e tentando de novo")
            _free_vram()
    return False


def _choose(scenes: list[tuple[str, float]], limit: int) -> list[int]:
    """A primeira cena (gancho) sempre; depois as mais longas, onde a câmera parada mais cansa."""
    # Só imagens paradas: trechos de episódio já se mexem.
    idx = [i for i, (p, _) in enumerate(scenes) if not p.lower().endswith((".mp4", ".mkv", ".webm", ".mov"))]
    if not idx:
        return []
    if limit < 0 or limit >= len(idx):
        return idx
    rest = sorted(idx[1:], key=lambda i: -scenes[i][1])
    return sorted([idx[0]] + rest[: limit - 1])


def prepare(scenes: list[tuple[str, float]], work_dir: str, target: tuple[int, int]) -> list[tuple[str, float]]:
    """Troca as imagens escolhidas por clipes animados (as outras ficam como estão)."""
    limit = max_scenes()
    if limit == 0 or not scenes:
        return scenes
    if not comfyui_local.is_enabled():
        logger.warning("animação: ComfyUI fora do ar, cenas ficam como imagem")
        return scenes
    size = _size(target)
    steps = int(config.app.get("comfyui_animate_steps", 20) or 20)
    out_dir = os.path.join(work_dir, "anim")
    os.makedirs(out_dir, exist_ok=True)
    if comfyui_local.load_settings().unload_ollama:
        comfyui_local._unload_ollama()
    _free_vram()  # começa com a placa limpa
    result = list(scenes)
    chosen = _choose(scenes, limit)
    t0 = time.time()
    for n, i in enumerate(chosen, 1):
        image, dur = scenes[i]
        seconds = dur + 0.4  # cobre a transição
        key = hashlib.md5(f"{os.path.abspath(image)}|{os.path.getsize(image)}|{size}|{_frames_for(seconds)}|{steps}".encode()).hexdigest()[:16]
        out = os.path.join(out_dir, f"{key}.mp4")
        if not os.path.isfile(out):
            logger.info(f"animação: cena {i + 1} ({n}/{len(chosen)}) {os.path.basename(image)}")
            if not _animate_with_retry(image, out, size, seconds, steps, i + 1):
                continue
        result[i] = (out, dur)
    _free_vram()  # solta a VRAM para o Ollama e para o resto do PC
    logger.info(f"animação: {sum(1 for a, b in zip(result, scenes) if a != b)}/{len(scenes)} cenas animadas em {time.time() - t0:.0f}s")
    return result

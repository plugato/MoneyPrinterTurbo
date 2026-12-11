"""Fonte de video "comfyui_local": gera clipes com Wan 2.1 T2V 1.3B num ComfyUI local.

Sem custo por clipe e sem chave de API. O ComfyUI roda no host (GPU); o app, em
Docker, o alcanca por ``comfyui_base_url`` (ponte socat em 172.20.0.1:8188, igual
a do Ollama). Antes de gerar, descarrega os modelos do Ollama: o Wan precisa de
quase toda a VRAM de uma placa de 8 GB.

Configuracao (secao [app] do config.toml), todas opcionais:
    comfyui_base_url, comfyui_unet_name, comfyui_clip_name, comfyui_vae_name,
    comfyui_frames, comfyui_steps, comfyui_timeout, comfyui_style_suffix,
    comfyui_unload_ollama
"""

from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import dataclass
from typing import Any, List, Mapping
from urllib.parse import urlparse

import requests
from loguru import logger

from app.config import config
from app.models.schema import VideoAspect
from app.utils import utils

DEFAULT_BASE_URL = "http://host.docker.internal:8188"
DEFAULT_UNET = "wan2.1_t2v_1.3B_fp16.safetensors"
DEFAULT_CLIP = "umt5_xxl_fp8_e4m3fn_scaled.safetensors"
DEFAULT_VAE = "wan_2.1_vae.safetensors"
NEGATIVE = "blurry, low quality, distorted, watermark, text, subtitles, static, worst quality"
FPS = 16


class ComfyUIError(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    base_url: str
    unet: str
    clip: str
    vae: str
    frames: int
    steps: int
    timeout: int
    style_suffix: str
    unload_ollama: bool


def _cfg(key: str, default: Any, settings: Mapping[str, Any] | None = None) -> Any:
    source = settings if settings is not None else config.app
    value = source.get(key, default)
    return default if value in (None, "") else value


def _default_base_url() -> str:
    """Mesmo host que o app usa para o Ollama (host.docker.internal / gateway do Docker), porta 8188."""
    try:
        host = urlparse(config.get_default_ollama_base_url()).hostname
        return f"http://{host}:8188" if host else DEFAULT_BASE_URL
    except Exception:
        return DEFAULT_BASE_URL


def load_settings(settings: Mapping[str, Any] | None = None) -> Settings:
    base = str(_cfg("comfyui_base_url", "", settings) or os.environ.get("COMFYUI_BASE_URL", "") or _default_base_url())
    # Wan trabalha com 4n+1 quadros (17, 25, 33, 41, 49...).
    frames = max(5, min(int(_cfg("comfyui_frames", 33, settings)), 81))
    frames = ((frames - 1) // 4) * 4 + 1
    return Settings(
        base_url=base.rstrip("/"),
        unet=str(_cfg("comfyui_unet_name", DEFAULT_UNET, settings)),
        clip=str(_cfg("comfyui_clip_name", DEFAULT_CLIP, settings)),
        vae=str(_cfg("comfyui_vae_name", DEFAULT_VAE, settings)),
        frames=frames,
        steps=max(4, min(int(_cfg("comfyui_steps", 20, settings)), 50)),
        timeout=max(60, int(_cfg("comfyui_timeout", 900, settings))),
        style_suffix=str(_cfg("comfyui_style_suffix", "cinematic, smooth motion, high quality", settings)),
        unload_ollama=str(_cfg("comfyui_unload_ollama", True, settings)).lower() not in ("0", "false", "no"),
    )


def is_enabled(settings: Mapping[str, Any] | None = None) -> bool:
    """Disponivel quando o ComfyUI responde (a UI so oferece a fonte nesse caso)."""
    try:
        s = load_settings(settings)
        return requests.get(f"{s.base_url}/system_stats", timeout=2).ok
    except Exception:
        return False


def _resolution(aspect: VideoAspect) -> tuple[int, int]:
    # Multiplos de 16; ~400k pixels cabem em 8 GB com --lowvram.
    if aspect == VideoAspect.portrait:
        return 480, 832
    if aspect == VideoAspect.square:
        return 640, 640
    return 832, 480


def _unload_ollama() -> None:
    """Pede ao Ollama para soltar os modelos carregados (libera a VRAM)."""
    base = (str(config.app.get("ollama_base_url", "") or "") or config.get_default_ollama_base_url()).rstrip("/")
    base = base[:-3] if base.endswith("/v1") else base
    try:
        loaded = requests.get(f"{base}/api/ps", timeout=3).json().get("models", [])
        for m in loaded:
            requests.post(f"{base}/api/generate", json={"model": m["name"], "keep_alive": 0}, timeout=15)
            logger.info(f"comfyui_local: modelo Ollama descarregado para liberar VRAM: {m['name']}")
        if loaded:
            time.sleep(2)
    except Exception as exc:  # Ollama ausente nao deve impedir a geracao
        logger.debug(f"comfyui_local: nao foi possivel descarregar o Ollama: {exc}")


def _workflow(prompt: str, width: int, height: int, seed: int, s: Settings) -> dict:
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": s.unet, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": s.clip, "type": "wan", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": s.vae}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": NEGATIVE, "clip": ["2", 0]}},
        "6": {"class_type": "EmptyHunyuanLatentVideo", "inputs": {"width": width, "height": height, "length": s.frames, "batch_size": 1}},
        "7": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": 8.0}},
        "8": {"class_type": "KSampler", "inputs": {"model": ["7", 0], "positive": ["4", 0], "negative": ["5", 0], "latent_image": ["6", 0], "seed": seed, "steps": s.steps, "cfg": 6.0, "sampler_name": "uni_pc", "scheduler": "simple", "denoise": 1.0}},
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        "10": {"class_type": "CreateVideo", "inputs": {"images": ["9", 0], "fps": float(FPS)}},
        "11": {"class_type": "SaveVideo", "inputs": {"video": ["10", 0], "filename_prefix": "video/mpt", "format": "mp4", "codec": "h264"}},
    }


def generate_clip(search_term: str, video_aspect: VideoAspect, save_dir: str, seed: int | None = None,
                  settings: Mapping[str, Any] | None = None) -> str:
    """Gera um clipe para ``search_term`` e devolve o caminho do MP4 salvo em ``save_dir``."""
    s = load_settings(settings)
    width, height = _resolution(video_aspect)
    prompt = f"{search_term}, {s.style_suffix}".strip(", ")
    seed = int(seed if seed is not None else uuid.uuid4().int % 2**31)
    try:
        queued = requests.post(f"{s.base_url}/prompt", json={"prompt": _workflow(prompt, width, height, seed, s)}, timeout=30)
        queued.raise_for_status()
        prompt_id = queued.json()["prompt_id"]
    except Exception as exc:
        raise ComfyUIError(f"ComfyUI inacessivel em {s.base_url}: {exc}") from exc

    deadline = time.time() + s.timeout
    while True:
        if time.time() > deadline:
            requests.post(f"{s.base_url}/interrupt", timeout=5)
            raise ComfyUIError(f"timeout de {s.timeout}s gerando '{search_term}'")
        entry = requests.get(f"{s.base_url}/history/{prompt_id}", timeout=15).json().get(prompt_id)
        if entry:
            break
        time.sleep(3)
    status = entry.get("status", {})
    if status.get("status_str") != "success":
        msgs = [m[1].get("exception_message", "") for m in status.get("messages", []) if m and m[0] == "execution_error"]
        raise ComfyUIError(f"ComfyUI falhou: {' '.join(msgs)[:300] or json.dumps(status)[:300]}")

    for node in entry["outputs"].values():
        for item in node.get("images", []) + node.get("videos", []):
            r = requests.get(f"{s.base_url}/view", params={"filename": item["filename"], "subfolder": item.get("subfolder", ""), "type": item.get("type", "output")}, timeout=120)
            r.raise_for_status()
            os.makedirs(save_dir, exist_ok=True)
            path = os.path.join(save_dir, f"comfyui-{uuid.uuid4().hex[:12]}.mp4")
            with open(path, "wb") as f:
                f.write(r.content)
            return path
    raise ComfyUIError("ComfyUI nao devolveu nenhum video")


def generate_videos(search_terms: List[str], video_aspect: VideoAspect, audio_duration: float,
                    save_dir: str | None = None, progress_callback=None) -> List[str]:
    """Gera clipes em sequencia ate cobrir ``audio_duration`` segundos (ciclando os termos)."""
    s = load_settings()
    if not search_terms:
        return []
    if s.unload_ollama:
        _unload_ollama()
    save_dir = save_dir or utils.storage_dir("cache_videos", create=True)
    clip_seconds = (s.frames - 1) / FPS
    needed = max(1, int(-(-float(audio_duration) // clip_seconds))) if audio_duration and audio_duration > 0 else len(search_terms)
    needed = min(needed, max(len(search_terms), needed))
    paths: List[str] = []
    for i in range(needed):
        term = search_terms[i % len(search_terms)]
        logger.info(f"comfyui_local: gerando clipe {i + 1}/{needed}: {term!r}")
        try:
            paths.append(generate_clip(term, video_aspect, save_dir, seed=1000 + i))
        except ComfyUIError as exc:
            logger.error(f"comfyui_local: {exc}")
            if not paths:
                raise
            break
        if progress_callback:
            progress_callback((i + 1) / needed)
    return paths

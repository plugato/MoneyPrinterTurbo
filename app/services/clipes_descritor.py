"""Descreve cada clipe de anime olhando 3 quadros dele (modelo de visão local no Ollama).

Os clipes do animeclips.online vêm com nome genérico ("Dandadan - S1E01 (37)").
Para o editor escolher o clipe certo para cada frase, cada um ganha um .txt ao
lado com a descrição (quem aparece, o que faz, plano, clima). Só descreve o que
ainda não tem .txt, então rodar de novo é barato.

Uso: python -m app.services.clipes_descritor [pasta]   (padrão: storage/clipes)
"""
from __future__ import annotations

import base64
import os
import subprocess
import sys
import tempfile
import urllib.request
import json

from loguru import logger

MODELO = "qwen3.5:4b"
VIDEO_EXTS = (".mp4", ".mkv", ".webm", ".mov", ".m4v")


def _ollama_url() -> str:
    from app.config import config

    base = str(config.app.get("ollama_base_url") or "").rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3]
    if not base:
        from app.config.config import get_default_ollama_base_url

        base = get_default_ollama_base_url().rstrip("/").removesuffix("/v1")
    return base


def _quadros(video: str, n: int = 3) -> list[bytes]:
    try:
        dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                    video], capture_output=True, text=True, timeout=30).stdout.strip() or 0)
    except ValueError:
        dur = 0
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        for i in range(n):
            t = dur * (i + 1) / (n + 1) if dur else i
            p = os.path.join(tmp, f"{i}.jpg")
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{t:.2f}", "-i", video, "-frames:v", "1",
                            "-vf", "scale=448:-2", "-q:v", "4", p], timeout=60)
            if os.path.isfile(p):
                out.append(open(p, "rb").read())
    return out


def _personagens(anime: str) -> str:
    """Lista de personagens do anime (AniList), para o modelo chamar pelo nome."""
    try:
        q = """query($s:String){Media(search:$s,type:ANIME){characters(perPage:15,sort:ROLE){nodes{name{full}}}}}"""
        req = urllib.request.Request("https://graphql.anilist.co", json.dumps({"query": q, "variables": {"s": anime}}).encode(),
                                     {"Content-Type": "application/json", "Accept": "application/json",
                                      "User-Agent": "Mozilla/5.0"})
        data = json.load(urllib.request.urlopen(req, timeout=20))
        return ", ".join(n["name"]["full"] for n in data["data"]["Media"]["characters"]["nodes"])
    except Exception:
        return ""


def descrever(video: str, anime: str, personagens: str = "") -> str:
    imgs = _quadros(video)
    if not imgs:
        return ""
    prompt = (f"These are 3 frames, in order, from one short clip of the anime {anime}. "
              + (f"Main characters: {personagens}. " if personagens else "")
              + "In ONE line (max 25 words, in Portuguese), describe the clip: who appears (use the character name "
                "only if you are confident, otherwise describe them, e.g. 'garota de cabelo castanho'), what they do, "
                "the shot (close no rosto, plano aberto, ação) and the mood. Reply with the line only.")
    body = {"model": MODELO, "stream": False, "think": False, "options": {"temperature": 0.2, "num_predict": 80},
            "messages": [{"role": "user", "content": prompt,
                          "images": [base64.b64encode(b).decode() for b in imgs]}]}
    req = urllib.request.Request(_ollama_url() + "/api/chat", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    resp = json.load(urllib.request.urlopen(req, timeout=300))
    return (resp.get("message") or {}).get("content", "").strip().strip('"').splitlines()[0][:220] if resp else ""


def descrever_pasta(pasta: str) -> int:
    """Descreve os clipes sem .txt de cada subpasta de anime. Retorna quantos fez."""
    feitos = 0
    for anime in sorted(os.listdir(pasta)):
        base = os.path.join(pasta, anime)
        if not os.path.isdir(base):
            continue
        nomes = None
        for dirpath, _, files in os.walk(base):
            for f in sorted(files):
                if not f.lower().endswith(VIDEO_EXTS):
                    continue
                video = os.path.join(dirpath, f)
                txt = os.path.splitext(video)[0] + ".txt"
                if os.path.isfile(txt):
                    continue
                if nomes is None:
                    nomes = _personagens(anime)
                try:
                    d = descrever(video, anime, nomes)
                except Exception as exc:
                    logger.warning(f"descritor: {f}: {exc}")
                    continue
                if d:
                    ep = ""
                    import re
                    m = re.search(r"S(\d+)E(\d+)", f, re.I)
                    if m:
                        ep = f"(T{int(m.group(1))} ep {int(m.group(2))}) "
                    with open(txt, "w", encoding="utf-8") as fh:
                        fh.write(ep + d)
                    feitos += 1
                    logger.info(f"descritor: {f}: {d}")
    return feitos


if __name__ == "__main__":
    from app.services import trechos_short

    alvo = sys.argv[1] if len(sys.argv) > 1 else trechos_short.clipes_root()
    print(f"{descrever_pasta(alvo)} clipe(s) descrito(s)")

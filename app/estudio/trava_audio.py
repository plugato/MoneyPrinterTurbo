"""Trava final: nenhum vídeo com a instrução de voz lida em voz alta sai do Estúdio.

O Gemini TTS às vezes lê o prompt de estilo ("Leia o texto a seguir em português
brasileiro…") no começo da narração. A geração da voz já confere, mas esta trava
olha o VÍDEO PRONTO, de forma independente, em dois pontos:

- no fim da produção (producer.produce): o vídeo com problema nem chega à revisão;
- antes de qualquer envio (YouTube/Instagram): barra o que já estava na revisão
  ou foi aprovado antes da trava existir.

Falha fechada: se não der para ouvir o áudio, o vídeo também não passa.
"""
from __future__ import annotations

import os
import subprocess

from loguru import logger

from app.config import config
from app.services import voice

CHECK_SECONDS = 30
# Trechos que só aparecem se a instrução foi lida (além do prompt configurado).
FRASES_FIXAS = ["leia o texto a seguir", "sem acrescentar nada", "sotaque japones leve",
                "voz jovem doce animada"]


class AudioProblem(RuntimeError):
    pass


def _grams(words: list[str], n: int) -> set[tuple]:
    return {tuple(words[i:i + n]) for i in range(len(words) - n + 1)}


def _ok_file(video_path: str) -> str:
    return video_path + ".audio-ok"


def _first_seconds_mp3(video_path: str) -> bytes:
    r = subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-i", video_path, "-t", str(CHECK_SECONDS), "-vn",
         "-ac", "1", "-ar", "16000", "-f", "mp3", "-"],
        capture_output=True, timeout=120)
    return r.stdout if r.returncode == 0 else b""


def problema(video_path: str, roteiro: str = "") -> str:
    """"" se o começo do áudio está limpo; senão, o motivo."""
    if not os.path.isfile(video_path):
        return "arquivo do vídeo não encontrado"
    marca = _ok_file(video_path)
    if os.path.isfile(marca) and os.path.getmtime(marca) >= os.path.getmtime(video_path):
        return ""
    audio = _first_seconds_mp3(video_path)
    if not audio:
        return "não consegui extrair o áudio do vídeo"
    heard = voice._whisper_heard(audio)
    if not heard:
        return "não consegui ouvir o começo do áudio para conferir"
    script = voice._normalized_words(roteiro)
    estilo = voice._normalized_words(str(config.app.get("gemini_tts_style_prompt") or ""))
    lido = _grams(heard, 4) & _grams(estilo, 4)
    for frase in FRASES_FIXAS:
        w = voice._normalized_words(frase)
        lido |= _grams(heard, len(w)) & {tuple(w)}
    if lido - (_grams(script, 4) if script else set()):
        return "a narração começa lendo a instrução de voz"
    open(marca, "w").close()
    return ""


def garantir(video_path: str, roteiro: str = "") -> None:
    """Levanta AudioProblem se o vídeo não pode seguir."""
    motivo = problema(video_path, roteiro)
    if motivo:
        logger.error(f"estudio: trava de áudio barrou {video_path}: {motivo}")
        raise AudioProblem(motivo)

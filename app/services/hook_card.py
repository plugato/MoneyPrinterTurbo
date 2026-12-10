"""Cartela do gancho: texto grande e animado nos primeiros segundos do vídeo.

`make_hook_text()` resume a primeira frase do roteiro em poucas palavras (LLM,
com recorte simples como reserva). `render_hook_image()` desenha a cartela em
RGBA com PIL; o video.py transforma em clipe com animação "pop" e fade.
"""

import re

import numpy as np
from loguru import logger
from PIL import Image, ImageDraw, ImageFont

from app.services import llm

MAX_WORDS = 7
HOOK_FILE = "hook.txt"
DEFAULT_DURATION = 2.8


def _first_sentence(script: str) -> str:
    text = re.sub(r"\s+", " ", script or "").strip()
    return re.split(r"(?<=[.!?…])\s", text, maxsplit=1)[0] if text else ""


def _trim(text: str, max_words: int = MAX_WORDS) -> str:
    words = text.replace('"', "").strip().split()
    out = " ".join(words[:max_words])
    return out.rstrip(",;:") + ("..." if len(words) > max_words else "")


def make_hook_text(script: str, app_config=None) -> str:
    first = _first_sentence(script)
    if not first:
        return ""
    prompt = (
        "Transforme a frase de abertura deste vídeo curto em um texto de tela "
        f"de no máximo {MAX_WORDS} palavras, impactante, que gere curiosidade, "
        "no mesmo idioma, sem emojis, sem aspas, sem hashtags. "
        "Responda só com o texto.\n\n"
        f"Frase: {first}\n\nRoteiro completo (contexto): {script[:1500]}"
    )
    try:
        response = llm._generate_response(prompt=prompt, app_config=app_config)
        if isinstance(response, str) and response and not response.startswith("Error: "):
            line = llm._strip_code_fence(response).strip().splitlines()[0]
            line = line.strip().strip('"“”*').strip()
            if line:
                return _trim(line, MAX_WORDS + 2)
    except Exception as exc:
        logger.warning(f"hook_card: LLM falhou, usando a primeira frase: {exc}")
    return _trim(first)


def _wrap(draw, text, font, max_width, stroke):
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=font) + 2 * stroke <= max_width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def render_hook_image(
    text: str,
    font_path: str,
    video_width: int,
    font_size: int = 92,
    text_color: str = "#FFFFFF",
    accent_color: str = "#FFE000",
    stroke_color: str = "#000000",
) -> np.ndarray:
    """RGBA (H, W, 4) com a cartela; a largura é a do vídeo."""
    text = text.upper()
    stroke = max(4, font_size // 14)
    max_w = int(video_width * 0.86)
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    size = font_size
    while True:
        font = ImageFont.truetype(font_path, size)
        lines = _wrap(probe, text, font, max_w, stroke)
        if len(lines) <= 3 or size <= 56:
            break
        size -= 6
    line_h = int(size * 1.18)
    pad_x, pad_y = int(size * 0.45), int(size * 0.35)
    text_w = max(int(probe.textlength(l, font=font)) for l in lines) + 2 * stroke
    box_w = min(video_width - 40, text_w + 2 * pad_x)
    box_h = line_h * len(lines) + 2 * pad_y
    img = Image.new("RGBA", (video_width, box_h + 20), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    x0 = (video_width - box_w) // 2
    draw.rounded_rectangle(
        (x0, 10, x0 + box_w, 10 + box_h), radius=int(size * 0.35), fill=(0, 0, 0, 175)
    )
    # Faixa de destaque na borda inferior da caixa.
    draw.rounded_rectangle(
        (x0 + box_w * 0.3, 10 + box_h - 8, x0 + box_w * 0.7, 10 + box_h),
        radius=4,
        fill=accent_color,
    )
    y = 10 + pad_y
    for i, line in enumerate(lines):
        w = probe.textlength(line, font=font)
        color = accent_color if i == 0 and len(lines) > 1 else text_color
        draw.text(
            ((video_width - w) / 2, y),
            line,
            font=font,
            fill=color,
            stroke_width=stroke,
            stroke_fill=stroke_color,
        )
        y += line_h
    return np.array(img)

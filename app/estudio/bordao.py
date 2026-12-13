"""Bordão da Shion no começo da narração: "Ne, você sabia?".

"Ne" (ね) é o "ei / né?" japonês. Liga/desliga com estudio_bordao no
config.toml (padrão: ligado).
"""
from __future__ import annotations

import re

BORDAO = "Ne, você sabia?"


def ligado() -> bool:
    from app.config import config

    return bool(config.app.get("estudio_bordao", True))


def aplicar(texto: str) -> str:
    """Põe o bordão antes da primeira frase (sem duplicar)."""
    t = (texto or "").lstrip()
    if not t or not ligado() or re.match(r"ne[,!]?\s", t, flags=re.I):
        return texto
    m = re.match(r"(e\s+)?voc[eê]\s+sabia\b", t, flags=re.I)
    if m:  # "Você sabia que..." vira "Ne, você sabia que..."
        return "Ne, você sabia" + t[m.end():]
    return f"{BORDAO} {t}"

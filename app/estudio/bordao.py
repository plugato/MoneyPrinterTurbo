"""Bordão da Shion logo depois do gancho: "Ne, você sabia?".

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
    """Põe o bordão logo DEPOIS do gancho (sem duplicar).

    O gancho fica no primeiro segundo, que é quando a pessoa decide se pula o Short;
    o bordão entra em seguida, como marca da Shion.
    """
    t = (texto or "").strip()
    if not t or not ligado() or re.search(r"\bne,\s+voc[eê]\s+sabia", t, flags=re.I):
        return texto
    m = re.match(r"(e\s+)?voc[eê]\s+sabia\b", t, flags=re.I)
    if m:  # "Você sabia que..." já é o gancho: vira "Ne, você sabia que..."
        return "Ne, você sabia" + t[m.end():]
    partes = re.split(r"(?<=[.!?…])\s+", t, maxsplit=1)
    if len(partes) == 1:
        return f"{t} {BORDAO}"
    return f"{partes[0]} {BORDAO} {partes[1]}"

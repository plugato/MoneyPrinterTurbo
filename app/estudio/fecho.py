"""Fim dos shorts: a Shion pede inscrição e a última frase emenda no começo.

Ordem do fim: ... pergunta do roteiro? -> pedido de inscrição -> ponte.
A ponte termina "aberta" e o vídeo recomeça no gancho, então quem
assiste até o fim tende a ver de novo sem perceber o corte (bom para o Shorts).
Nenhuma frase daqui tem "?": a pergunta do comentário continua sendo a do roteiro.
Desliga com estudio_fecho = false no config.toml.
"""
from __future__ import annotations

import zlib

INSCRICAO = [
    "Se inscreve que amanhã eu te conto outra!",
    "Se inscreve aí, que amanhã tem mais!",
    "Se inscreve, que amanhã eu volto com outra dessas!",
]
# terminam abertas, para emendar no gancho (a primeira frase do vídeo)
PONTE = [
    "E é por isso que...",
    "E agora você entende por que...",
    "Então lembra disso, porque...",
]
MARCAS = ("se inscreve",)  # para o avatar achar o momento do aceno


def ligado() -> bool:
    from app.config import config

    return bool(config.app.get("estudio_fecho", True))


def aplicar(roteiro: str, chave: str) -> str:
    """chave: algo estável do vídeo (id/tema) para variar as frases entre vídeos."""

    t = (roteiro or "").rstrip()
    if not t or not ligado() or "se inscreve" in t.lower():
        return roteiro
    n = zlib.crc32(chave.encode())
    fim = f"{t} {INSCRICAO[n % len(INSCRICAO)]}"
    fim += f" {PONTE[(n // 7) % len(PONTE)]}"  # emenda no gancho quando o Short recomeça
    return fim

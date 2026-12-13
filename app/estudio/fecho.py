"""Fim dos shorts: a Shion pede inscrição e a última frase emenda no começo.

Ordem do fim: ... pergunta do roteiro? -> pedido de inscrição -> ponte.
A ponte termina "aberta" e o vídeo recomeça em "Ne, você sabia?", então quem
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
# terminam abertas, para emendar no "Ne, você sabia?" do começo
PONTE = [
    "E é por isso que eu sempre pergunto...",
    "Então presta atenção de novo, porque...",
    "E agora que você sabe, volta comigo...",
]
MARCAS = ("se inscreve",)  # para o avatar achar o momento do aceno


def ligado() -> bool:
    from app.config import config

    return bool(config.app.get("estudio_fecho", True))


def aplicar(roteiro: str, chave: str) -> str:
    """chave: algo estável do vídeo (id/tema) para variar as frases entre vídeos."""
    from app.estudio import bordao

    t = (roteiro or "").rstrip()
    if not t or not ligado() or "se inscreve" in t.lower():
        return roteiro
    n = zlib.crc32(chave.encode())
    fim = f"{t} {INSCRICAO[n % len(INSCRICAO)]}"
    if bordao.ligado():  # a ponte só faz sentido se o vídeo começa com o bordão
        fim += f" {PONTE[(n // 7) % len(PONTE)]}"
    return fim

"""Configurações do Estúdio em storage/estudio/settings.json.

Relidas a cada uso, para que o que a página salva valha no worker na hora
(o config.toml só é lido quando o processo inicia).
"""

import json
import os

from app.estudio import db

DEFAULTS = {
    # piloto automático
    "ativo": False,
    "hora": "08:00",
    "quantidade": 2,
    "foco": "",
    "ultima_execucao": "",
    # publicação
    "horarios": ["12:00", "19:00"],
    "timezone": "America/Sao_Paulo",
    "plataformas": ["youtube", "instagram"],
    # vídeo longo (horizontal, ~10 min): pauta e publicação semanais
    "longo_ativo": True,
    "longo_dia_pauta": 3,  # 0 = segunda ... 6 = domingo
    "longo_dia": 5,
    "longo_hora": "15:00",
    "ultima_execucao_longo": "",
}


def _path() -> str:
    return os.path.join(os.path.dirname(db.db_path()), "settings.json")


def load() -> dict:
    try:
        with open(_path(), encoding="utf-8") as fh:
            return {**DEFAULTS, **json.load(fh)}
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save(values: dict) -> None:
    data = {**load(), **values}
    tmp = _path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, _path())

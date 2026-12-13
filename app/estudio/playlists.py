"""Playlists automáticas por anime no YouTube.

Quando um vídeo sai no YouTube, entra na playlist do anime dele (criada na
primeira vez). Temporadas e grafias diferentes caem na mesma playlist
("Black Clover 2nd Season" e "BLEACH" viram "Black Clover" e "Bleach").
Os ids ficam em storage/estudio/playlists.json. Desliga com
estudio_playlists = false no config.toml.
"""
from __future__ import annotations

import json
import os
import re

from loguru import logger

from app.estudio import db

# Nome com que o público brasileiro procura (o resto usa o romaji limpo).
NOMES_BR = {
    "kusuriya no hitorigoto": "Diários de uma Apotecária",
    "tensei shitara ken deshita": "Reencarnei como uma Espada",
    "shingeki no kyojin": "Attack on Titan",
    "kimetsu no yaiba": "Demon Slayer",
    "boku no hero academia": "My Hero Academia",
    "dandadan": "Dandadan",
    "one piece": "One Piece",
    "bleach": "Bleach",
}
SEM_ANIME = "Você sabia? Curiosidades do mundo"


def _arquivo() -> str:
    return os.path.join(os.path.dirname(db.db_path()), "playlists.json")


def _carregar() -> dict:
    try:
        with open(_arquivo(), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _salvar(dados: dict) -> None:
    with open(_arquivo(), "w", encoding="utf-8") as fh:
        json.dump(dados, fh, ensure_ascii=False, indent=1)


def nome_da_serie(anime: str) -> str:
    """'Black Clover 2nd Season' -> 'Black Clover'; 'ONE PIECE' -> 'One Piece'."""
    n = (anime or "").strip()
    if not n:
        return SEM_ANIME
    n = n.split(":")[0].strip()
    n = re.sub(r"\s+(\d+(st|nd|rd|th)\s+Season|Season\s+\d+|Part\s+\d+|\d+)$", "", n, flags=re.I).strip()
    if n.lower() in NOMES_BR:
        return NOMES_BR[n.lower()]
    if n.isupper():
        n = n.title()
    return n


def _titulo(serie: str) -> str:
    if serie == SEM_ANIME:
        return serie
    return f"{serie}: curiosidades, teorias e segredos"[:150]


def _descricao(serie: str) -> str:
    if serie == SEM_ANIME:
        return "Curiosidades de tudo um pouco, explicadas pela Shion. 💜 Vídeo novo todo dia no Ne, Shion!"
    return (f"Tudo o que a Shion descobriu sobre {serie}: detalhes escondidos, rankings e teorias. "
            "💜 Vídeo novo todo dia no Ne, Shion!")


def _playlist_id(serie: str) -> str:
    from app.estudio import direct

    dados = _carregar()
    if serie in dados:
        return dados[serie]
    titulo = _titulo(serie)
    # Já existe no canal (criada à mão ou antes do arquivo)? Reaproveita.
    pagina = None
    while True:
        params = {"part": "snippet", "mine": "true", "maxResults": 50}
        if pagina:
            params["pageToken"] = pagina
        r = direct._yt("GET", "/playlists", params=params)
        for p in r.get("items") or []:
            if p["snippet"]["title"].strip().lower() == titulo.lower():
                dados[serie] = p["id"]
                _salvar(dados)
                return p["id"]
        pagina = r.get("nextPageToken")
        if not pagina:
            break
    r = direct._yt("POST", "/playlists", params={"part": "snippet,status"}, json={
        "snippet": {"title": titulo, "description": _descricao(serie), "defaultLanguage": "pt-BR"},
        "status": {"privacyStatus": "public"},
    })
    dados[serie] = r["id"]
    _salvar(dados)
    logger.info(f"estudio: playlist criada '{titulo}' → {r['id']}")
    return r["id"]


def adicionar(item: dict, video_id: str) -> str:
    """Põe o vídeo na playlist do anime. Retorna o id da playlist."""
    from app.estudio import direct

    pid = _playlist_id(nome_da_serie(item.get("anime") or ""))
    direct._yt("POST", "/playlistItems", params={"part": "snippet"}, json={
        "snippet": {"playlistId": pid, "resourceId": {"kind": "youtube#video", "videoId": video_id}}})
    return pid


def organizar(item: dict, state: dict) -> bool:
    """Chamado ao publicar: põe na playlist uma vez só. True se mudou o estado."""
    from app.config import config

    yt = state.get("youtube") or {}
    if (not config.app.get("estudio_playlists", True) or yt.get("estado") != "publicado"
            or not yt.get("id") or "playlist" in yt or "playlist_erro" in yt):
        return False
    try:
        yt["playlist"] = adicionar(item, yt["id"])
        logger.info(f"estudio: #{item['id']} entrou na playlist {yt['playlist']}")
    except Exception as exc:
        yt["playlist_erro"] = str(exc)[:300]
        logger.warning(f"estudio: playlist falhou em #{item['id']}: {exc}")
    return True

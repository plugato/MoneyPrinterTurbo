"""Onde as pessoas saem do vídeo (curva de retenção do YouTube Analytics).

`quedas()` cruza a curva com as legendas do vídeo e diz em qual frase o público
mais caiu. `licoes()` junta as quedas dos últimos vídeos num texto curto que o
roteirista e o revisor de roteiro recebem, para não repetir os mesmos erros.
"""
from __future__ import annotations

import os
import re

from app.estudio import db

INICIO = 3.0  # segundos: o que sai antes disso é "pulou o Short" (gancho), não o meio


def _legendas(item: dict) -> list[tuple[float, float, str]]:
    path = os.path.join("storage", "tasks", item.get("task_id") or "-", "subtitle.srt")
    try:
        texto = open(path, encoding="utf-8").read()
    except OSError:
        return []

    def seg(t: str) -> float:
        h, m, rest = t.split(":")
        return int(h) * 3600 + int(m) * 60 + float(rest.replace(",", "."))

    out = []
    for bloco in re.split(r"\n\s*\n", texto.strip()):
        linhas = bloco.strip().splitlines()
        if len(linhas) >= 3 and "-->" in linhas[1]:
            a, b = (x.strip() for x in linhas[1].split("-->"))
            out.append((seg(a), seg(b), " ".join(linhas[2:]).strip()))
    return out


def _frase(legendas, t: float) -> str:
    for a, b, txt in legendas:
        if a <= t <= b + 0.2:
            return txt
    perto = min(legendas, key=lambda x: abs(x[0] - t), default=None)
    return perto[2] if perto else ""


def quedas(item: dict, curva: list[tuple[float, float]], duracao: float | None) -> dict:
    """{"ficou_3s": % que passou do gancho, "quedas": [{"seg", "perda", "frase"}] (as 3 maiores)}."""
    if not curva or not duracao:
        return {}
    legendas = _legendas(item)
    pontos = [(r * duracao, v) for r, v in sorted(curva)]
    base = pontos[0][1] or 1.0
    ficou = next((v for t, v in pontos if t >= INICIO), pontos[-1][1])
    perdas = []
    for (t0, v0), (t1, v1) in zip(pontos, pontos[1:]):
        if t0 >= INICIO and v0 > v1:
            perdas.append(((t0 + t1) / 2, (v0 - v1) / base))
    # junta quedas vizinhas (mesma frase) e pega as 3 maiores
    juntas: dict[str, list] = {}
    for t, p in perdas:
        f = _frase(legendas, t) or f"segundo {t:.0f}"
        j = juntas.setdefault(f, [t, 0.0])
        j[1] += p
    top = sorted(juntas.items(), key=lambda kv: -kv[1][1])[:3]
    return {
        "ficou_3s": round(100 * ficou / base, 1),
        "quedas": [{"seg": round(t, 1), "perda": round(100 * p, 1), "frase": f} for f, (t, p) in top if p >= 0.02],
    }


def licoes(limite: int = 8) -> str:
    """Texto para o roteirista: em que tipo de frase o público vai embora."""
    itens = [i for i in db.list_by_status(db.STATUS_PUBLICADO) if (i.get("extra") or {}).get("quedas")]
    itens.sort(key=lambda i: i.get("atualizado_em") or 0, reverse=True)
    linhas = []
    for i in itens[:limite]:
        q = i["extra"]["quedas"]
        partes = [f"{x['perda']:.0f}% saíram no segundo {x['seg']:.0f}, na frase \"{x['frase']}\""
                  for x in q.get("quedas", [])[:2]]
        linhas.append(f"- \"{i.get('titulo') or i['tema']}\": {q.get('ficou_3s', 0):.0f}% passaram dos 3 primeiros "
                      f"segundos" + ("; " + "; ".join(partes) if partes else ""))
    if not linhas:
        return ""
    return ("Onde o público abandonou os últimos vídeos do canal (curva de retenção do YouTube). "
            "Evite repetir o tipo de frase que fez as pessoas saírem:\n" + "\n".join(linhas))

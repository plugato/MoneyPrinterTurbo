"""Banco do Estúdio (SQLite em storage/estudio/estudio.db).

Cada linha é um vídeo, da ideia até a publicação:

    ideia → fila → produzindo → revisao → aprovado → agendado → publicado
                        ↘ erro            ↘ descartado

WebUI e worker abrem conexões próprias; WAL deixa ler enquanto o outro grava.
"""

import json
import os
import sqlite3
import time
from contextlib import contextmanager

from app.utils import utils

STATUS_IDEIA = "ideia"
STATUS_FILA = "fila"
STATUS_PRODUZINDO = "produzindo"
STATUS_REVISAO = "revisao"
STATUS_APROVADO = "aprovado"
STATUS_AGENDADO = "agendado"
STATUS_PUBLICADO = "publicado"
STATUS_ERRO = "erro"
STATUS_DESCARTADO = "descartado"

STATUS_LABELS = {
    STATUS_IDEIA: "💡 Ideia",
    STATUS_FILA: "⏳ Na fila",
    STATUS_PRODUZINDO: "⚙️ Produzindo",
    STATUS_REVISAO: "👀 Para revisar",
    STATUS_APROVADO: "✅ Aprovado",
    STATUS_AGENDADO: "📅 Agendado",
    STATUS_PUBLICADO: "🚀 Publicado",
    STATUS_ERRO: "❌ Erro",
    STATUS_DESCARTADO: "🗑️ Descartado",
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS videos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    criado_em REAL NOT NULL,
    atualizado_em REAL NOT NULL,
    status TEXT NOT NULL,
    anime TEXT NOT NULL DEFAULT '',
    tema TEXT NOT NULL,
    gancho TEXT NOT NULL DEFAULT '',
    formato TEXT NOT NULL DEFAULT '',
    por_que TEXT NOT NULL DEFAULT '',
    task_id TEXT NOT NULL DEFAULT '',
    video_path TEXT NOT NULL DEFAULT '',
    roteiro TEXT NOT NULL DEFAULT '',
    titulo TEXT NOT NULL DEFAULT '',
    descricao TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '[]',
    agendado_para TEXT NOT NULL DEFAULT '',
    job_id TEXT NOT NULL DEFAULT '',
    erro TEXT NOT NULL DEFAULT '',
    tentativas INTEGER NOT NULL DEFAULT 0,
    extra TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS videos_status ON videos(status);
"""


def db_path() -> str:
    folder = os.path.join(utils.storage_dir("", create=True), "estudio")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "estudio.db")


@contextmanager
def connect():
    conn = sqlite3.connect(db_path(), timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(_SCHEMA)
        yield conn
        conn.commit()
    finally:
        conn.close()


def _row(r) -> dict:
    d = dict(r)
    d["tags"] = json.loads(d.get("tags") or "[]")
    d["extra"] = json.loads(d.get("extra") or "{}")
    return d


def add_ideas(ideas: list[dict], status: str = STATUS_IDEIA) -> list[int]:
    now = time.time()
    ids = []
    with connect() as c:
        for i in ideas:
            cur = c.execute(
                "INSERT INTO videos (criado_em, atualizado_em, status, anime, tema, gancho, formato, por_que)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (now, now, status, i.get("anime", ""), i["tema"], i.get("gancho", ""),
                 i.get("formato", ""), i.get("por_que", "")),
            )
            ids.append(cur.lastrowid)
    return ids


def update(video_id: int, **fields) -> None:
    if not fields:
        return
    for key in ("tags", "extra"):
        if key in fields and not isinstance(fields[key], str):
            fields[key] = json.dumps(fields[key], ensure_ascii=False)
    fields["atualizado_em"] = time.time()
    cols = ", ".join(f"{k}=?" for k in fields)
    with connect() as c:
        c.execute(f"UPDATE videos SET {cols} WHERE id=?", (*fields.values(), video_id))


def get(video_id: int) -> dict | None:
    with connect() as c:
        r = c.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()
    return _row(r) if r else None


def list_by_status(*statuses: str, order: str = "criado_em") -> list[dict]:
    marks = ",".join("?" * len(statuses))
    with connect() as c:
        rows = c.execute(
            f"SELECT * FROM videos WHERE status IN ({marks}) ORDER BY {order}", statuses
        ).fetchall()
    return [_row(r) for r in rows]


def counts() -> dict[str, int]:
    with connect() as c:
        rows = c.execute("SELECT status, COUNT(*) FROM videos GROUP BY status").fetchall()
    return {s: n for s, n in rows}


def claim_next() -> dict | None:
    """Pega o próximo da fila e marca como produzindo (atômico)."""
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        r = c.execute(
            "SELECT * FROM videos WHERE status=? ORDER BY atualizado_em LIMIT 1", (STATUS_FILA,)
        ).fetchone()
        if not r:
            return None
        c.execute(
            "UPDATE videos SET status=?, atualizado_em=?, tentativas=tentativas+1, erro='' WHERE id=?",
            (STATUS_PRODUZINDO, time.time(), r["id"]),
        )
    return get(r["id"])


def requeue_stuck() -> int:
    """Itens 'produzindo' de um worker que morreu voltam para a fila."""
    with connect() as c:
        cur = c.execute(
            "UPDATE videos SET status=?, atualizado_em=? WHERE status=?",
            (STATUS_FILA, time.time(), STATUS_PRODUZINDO),
        )
        return cur.rowcount

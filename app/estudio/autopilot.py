"""Piloto automático do Estúdio.

Uma vez por dia, no horário configurado, gera a pauta (animes em alta + o que
funcionou no canal) e já manda os N melhores temas para a produção. A revisão
continua manual: nada é publicado sem você aprovar.

Configuração em storage/estudio/settings.json (app/estudio/settings.py).
"""

from datetime import datetime

from loguru import logger

from app.estudio import db, publisher, settings
from app.services import episodes, topic_ideas

def load() -> dict:
    return settings.load()


def save(cfg: dict) -> None:
    settings.save(cfg)


def recent_topics(limit: int = 60) -> list[str]:
    with db.connect() as c:
        rows = c.execute(
            "SELECT tema FROM videos WHERE status != ? ORDER BY criado_em DESC LIMIT ?",
            (db.STATUS_DESCARTADO, limit),
        ).fetchall()
    return [r[0] for r in rows]


def make_pauta(count: int, focus: str = "", anime: str = "", queue: int = 0, longo: bool = False) -> list[int]:
    """Gera ideias (com feedback de desempenho) e põe `queue` delas na fila."""
    preferidos = list(episodes.library()) if longo else None
    ideas, animes = topic_ideas.generate_ideas(
        count=count,
        language="pt-BR",
        focus=focus,
        anime=anime,
        performance=publisher.performance_summary(),
        avoid=recent_topics(),
        longo=longo,
        preferidos=preferidos,
    )
    if not longo and not anime:
        ideas = _variar(ideas, animes, queue)
    ids = db.add_ideas(ideas)
    if longo:
        for vid in ids:
            db.update(vid, extra={"tipo": "longo"})
    for vid in ids[:queue]:
        db.update(vid, status=db.STATUS_FILA)
    return ids


def _variar(ideas: list[dict], animes: list[dict], n: int) -> list[dict]:
    """Reordena para as `n` primeiras (as que vão para a fila) serem de animes
    diferentes, com pelo menos uma de anime passando agora."""
    no_ar = {a["titulo"].lower() for a in animes if a.get("status") == "RELEASING"}
    resto, escolhidas, vistos = list(ideas), [], set()
    def pega(cond):
        for i in resto:
            nome = (i.get("anime") or "").lower()
            if nome not in vistos and cond(nome):
                resto.remove(i); escolhidas.append(i); vistos.add(nome)
                return True
        return False
    if n > 0:
        pega(lambda nome: nome in no_ar)
    while len(escolhidas) < n and pega(lambda nome: True):
        pass
    return escolhidas + resto


def long_due(cfg: dict, now: datetime | None = None) -> bool:
    if not (cfg.get("ativo") and cfg.get("longo_ativo")):
        return False
    now = now or datetime.now(publisher.tz())
    if now.weekday() != int(cfg.get("longo_dia_pauta", 3)) % 7:
        return False
    week = now.strftime("%G-%V")
    if cfg.get("ultima_execucao_longo") == week:
        return False
    try:
        h, m = (int(x) for x in str(cfg.get("hora", "08:00")).split(":"))
    except ValueError:
        h, m = 8, 0
    return (now.hour, now.minute) >= (h, m)


def run_long_if_due() -> bool:
    cfg = load()
    if not long_due(cfg):
        return False
    save({"ultima_execucao_longo": datetime.now(publisher.tz()).strftime("%G-%V")})
    try:
        ids = make_pauta(count=4, focus=cfg.get("foco", ""), queue=1, longo=True)
        logger.success(f"estudio: piloto automático gerou {len(ids)} ideias de vídeo longo e pôs 1 na fila")
    except Exception as exc:
        logger.error(f"estudio: pauta de vídeo longo falhou: {exc}")
    return True


def due(cfg: dict, now: datetime | None = None) -> bool:
    if not cfg.get("ativo"):
        return False
    now = now or datetime.now(publisher.tz())
    today = now.strftime("%Y-%m-%d")
    if cfg.get("ultima_execucao") == today:
        return False
    try:
        h, m = (int(x) for x in str(cfg.get("hora", "08:00")).split(":"))
    except ValueError:
        h, m = 8, 0
    return (now.hour, now.minute) >= (h, m)


def run_if_due() -> bool:
    cfg = load()
    if not due(cfg):
        return False
    today = datetime.now(publisher.tz()).strftime("%Y-%m-%d")
    cfg["ultima_execucao"] = today
    save(cfg)  # marca antes: uma falha não vira loop de chamadas ao LLM
    qtd = max(1, int(cfg.get("quantidade") or 2))
    # Dia sim, dia não, uma das vagas vai para a parte 2 de um vídeo campeão.
    partes = []
    if qtd >= 2 and cfg.get("ultima_parte2") != (datetime.now(publisher.tz()).date().toordinal() - 1):
        try:
            from app.estudio import continuacao

            partes = continuacao.criar(limite=1)
            if partes:
                cfg["ultima_parte2"] = datetime.now(publisher.tz()).date().toordinal()
                save(cfg)
        except Exception as exc:
            logger.warning(f"estudio: parte 2 falhou: {exc}")
    try:
        fila = qtd - len(partes)
        ids = make_pauta(count=max(6, qtd * 3), focus=cfg.get("foco", ""), queue=fila)
        logger.success(f"estudio: piloto automático gerou {len(ids)} ideias e pôs {fila} na fila"
                       + (f" (+ parte 2 de #{partes[0][0]})" if partes else ""))
    except Exception as exc:
        logger.error(f"estudio: piloto automático falhou: {exc}")
    return True

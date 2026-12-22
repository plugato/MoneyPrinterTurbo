"""Piloto automático do Estúdio.

Uma vez por dia, no horário configurado, gera a pauta (animes em alta + o que
funcionou no canal) e já manda os N melhores temas para a produção. A revisão
continua manual: nada é publicado sem você aprovar.

Configuração em storage/estudio/settings.json (app/estudio/settings.py).
"""

from datetime import datetime

from loguru import logger

from app.estudio import db, publisher, relevancia, settings
from app.services import episodes, topic_ideas, trechos_short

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
    preferidos = list(episodes.library()) if longo else _com_clipes()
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
        if preferidos:
            com = [i for i in ideas if _tem_clipes(i.get("anime") or "")]
            if com:  # o LLM às vezes foge da lista: ideia sem clipes não entra
                ideas = com
        ideas = _variar(ideas, animes, queue)
    if not longo:
        ideas = _so_ilustraveis(ideas, queue)
    ids = db.add_ideas(ideas)
    for vid, idea in zip(ids, ideas):
        if idea.get("tema_validado"):
            db.update(vid, extra={"tema_validado": idea["tema_validado"]})
    if longo:
        for vid in ids:
            db.update(vid, extra={"tipo": "longo"})
    for vid in ids[:queue]:
        db.update(vid, status=db.STATUS_FILA)
    return ids


def _so_ilustraveis(ideas: list[dict], queue: int) -> list[dict]:
    """Tira da pauta o tema que exige mostrar o que os clipes não têm (relevancia.tema_ilustravel).

    Só as `queue` primeiras ideias (as que vão para a fila) são validadas aqui, e a barrada cede o lugar
    à seguinte: a conta é de um LLM local, então não vale gastá-la nas que só ficam guardadas; essas
    passam pela mesma barreira quando forem produzidas (producer.produce)."""
    if queue <= 0:
        return ideas
    boas, resto = [], []
    for idea in ideas:
        if len(boas) >= queue:
            resto.append(idea)
            continue
        veredito = relevancia.tema_ilustravel(idea.get("anime") or "", idea["tema"], idea.get("gancho") or "")
        if veredito["ok"]:
            boas.append({**idea, "tema_validado": veredito})
        else:
            logger.info(f"estudio: tema fora da pauta ({veredito['motivo'][:200]}): {idea['tema'][:100]}")
    if not boas and ideas:
        logger.warning("estudio: nenhum tema da pauta é ilustrável pelos clipes; nada entra na fila hoje")
    return boas + resto


def _tem_clipes(nome: str) -> bool:
    try:
        return len(trechos_short.clipes(nome)) >= 40
    except Exception:
        return False


def _com_clipes() -> list[str]:
    """Animes com pelo menos 40 clipes reais descritos em storage/clipes/<anime>/."""
    import os

    raiz = trechos_short.clipes_root()
    out = []
    try:
        for nome in sorted(os.listdir(raiz)):
            pasta = os.path.join(raiz, nome)
            if os.path.isdir(pasta) and sum(f.endswith(".txt") for f in os.listdir(pasta)) >= 40:
                out.append(nome)
    except OSError:
        pass
    return out


def _variar(ideas: list[dict], animes: list[dict], n: int) -> list[dict]:
    """Reordena para as `n` primeiras (as que vão para a fila) serem de animes
    diferentes. Prefere anime com clipes reais (vídeo no estilo edit de anime) e,
    entre eles, o que está passando agora."""
    no_ar = {a["titulo"].lower() for a in animes if a.get("status") == "RELEASING"}
    resto, escolhidas, vistos = list(ideas), [], set()

    def tem_clipes(nome: str) -> bool:
        try:
            return bool(trechos_short.clipes(nome))
        except Exception:
            return False

    def pega(cond):
        for i in resto:
            nome = (i.get("anime") or "").lower()
            if nome not in vistos and cond(nome):
                resto.remove(i); escolhidas.append(i); vistos.add(nome)
                return True
        return False
    if n > 0:
        pega(lambda nome: nome in no_ar and tem_clipes(nome)) or pega(tem_clipes) or pega(lambda nome: nome in no_ar)
    while len(escolhidas) < n and (pega(tem_clipes) or pega(lambda nome: True)):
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

            partes = continuacao.criar(limite=1, aceita=_tem_clipes if _com_clipes() else None)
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

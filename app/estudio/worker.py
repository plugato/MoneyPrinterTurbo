"""Worker do Estúdio: piloto automático, agendamento, métricas e produção.

    python -m app.estudio.worker

Roda no container `estudio-worker` (docker-compose.yml). Em cada volta:
1. piloto automático (uma vez por dia, se ativo);
2. agenda os vídeos aprovados no próximo horário livre;
3. confere o que já foi publicado e atualiza métricas (de hora em hora);
4. produz o próximo vídeo da fila.
Os passos 1-3 rodam numa thread própria, sem esperar a produção (passo 4).
Ao iniciar, devolve para a fila o que ficou "produzindo" de uma execução
interrompida.
"""

import threading
import time
import traceback

from loguru import logger

from app.estudio import auto_revisao, autopilot, db, longform, producer, publisher
from app.explicador import estudio as explicativo

POLL_SECONDS = 15
MAX_TENTATIVAS = 2
METRICS_EVERY = 3600
SYNC_EVERY = 300

_last = {"metrics": 0.0, "sync": 0.0, "respostas": 0.0}
RESPOSTAS_EVERY = 1800


def produce_next() -> bool:
    item = db.claim_next()
    if not item:
        return False
    logger.info(f"estudio: produzindo #{item['id']} - {item['tema']}")
    try:
        if explicativo.is_explicativo(item):
            fields = explicativo.produce(item)
        elif longform.is_long(item):
            fields = longform.produce(item)
        else:
            fields = producer.produce(item)
        db.update(item["id"], status=db.STATUS_REVISAO, **fields)
        logger.success(f"estudio: #{item['id']} pronto para revisão: {fields['video_path']}")
    except producer.TemaBarrado as exc:
        logger.warning(f"estudio: #{item['id']} barrado antes de produzir: {exc}")
        db.update(item["id"], status=db.STATUS_IDEIA, erro=f"Barrado antes de produzir: {exc}"[:1000])
    except Exception as exc:
        logger.error(f"estudio: #{item['id']} falhou: {exc}\n{traceback.format_exc()}")
        status = db.STATUS_FILA if item["tentativas"] < MAX_TENTATIVAS else db.STATUS_ERRO
        db.update(item["id"], status=status, erro=str(exc)[:1000])
    return True


def housekeeping() -> None:
    """Tarefas rápidas que não devem esperar uma produção de 5 minutos."""
    autopilot.run_if_due()
    autopilot.run_long_if_due()
    try:
        auto_revisao.varrer()
    except Exception as exc:
        logger.warning(f"estudio: auto-revisão falhou: {exc}")
    publisher.schedule_approved()
    publisher.publish_due()
    now = time.time()
    if now - _last["sync"] > SYNC_EVERY:
        _last["sync"] = now
        publisher.sync_published()
    if now - _last["metrics"] > METRICS_EVERY:
        _last["metrics"] = now
        publisher.refresh_post_metrics()
        publisher.refresh_tokens()
    if now - _last["respostas"] > RESPOSTAS_EVERY:
        _last["respostas"] = now
        try:
            from app.estudio import respostas
            n = respostas.buscar()
            if n:
                logger.info(f"estudio: {n} comentário(s) novo(s) com resposta da Shion para aprovar")
        except Exception as exc:
            logger.warning(f"estudio: respostas aos comentários falharam: {exc}")


def _housekeeping_loop():
    """Roda em paralelo à produção: publicar no horário não espera um vídeo de 5 min."""
    while True:
        _heartbeat()
        try:
            housekeeping()
        except Exception as exc:
            logger.error(f"estudio: erro nas tarefas periódicas: {exc}")
        time.sleep(POLL_SECONDS)


def _heartbeat():
    """A página do Estúdio usa este arquivo para saber se o worker está vivo."""
    try:
        with open(db.db_path() + ".heartbeat", "w") as fh:
            fh.write(str(time.time()))
    except OSError as exc:
        logger.warning(f"estudio: heartbeat falhou: {exc}")


def main():
    back = db.requeue_stuck()
    if back:
        logger.info(f"estudio: {back} item(ns) interrompido(s) voltaram para a fila")
    logger.info("estudio: worker no ar")
    threading.Thread(target=_housekeeping_loop, name="estudio-housekeeping", daemon=True).start()
    while True:
        try:
            if not produce_next():
                time.sleep(POLL_SECONDS)
        except Exception as exc:
            logger.error(f"estudio: erro no loop: {exc}")
            time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()

"""Worker do Estúdio: piloto automático, agendamento, métricas e produção.

    python -m app.estudio.worker

Roda no container `estudio-worker` (docker-compose.yml). Em cada volta:
1. piloto automático (uma vez por dia, se ativo);
2. agenda os vídeos aprovados no próximo horário livre;
3. confere o que já foi publicado e atualiza métricas (de hora em hora);
4. produz o próximo vídeo da fila.
Ao iniciar, devolve para a fila o que ficou "produzindo" de uma execução
interrompida.
"""

import time
import traceback

from loguru import logger

from app.estudio import autopilot, db, producer, publisher

POLL_SECONDS = 15
MAX_TENTATIVAS = 2
METRICS_EVERY = 3600
SYNC_EVERY = 300

_last = {"metrics": 0.0, "sync": 0.0}


def produce_next() -> bool:
    item = db.claim_next()
    if not item:
        return False
    logger.info(f"estudio: produzindo #{item['id']} - {item['tema']}")
    try:
        fields = producer.produce(item)
        db.update(item["id"], status=db.STATUS_REVISAO, **fields)
        logger.success(f"estudio: #{item['id']} pronto para revisão: {fields['video_path']}")
    except Exception as exc:
        logger.error(f"estudio: #{item['id']} falhou: {exc}\n{traceback.format_exc()}")
        status = db.STATUS_FILA if item["tentativas"] < MAX_TENTATIVAS else db.STATUS_ERRO
        db.update(item["id"], status=status, erro=str(exc)[:1000])
    return True


def housekeeping() -> None:
    """Tarefas rápidas que não devem esperar uma produção de 5 minutos."""
    autopilot.run_if_due()
    publisher.schedule_approved()
    now = time.time()
    if now - _last["sync"] > SYNC_EVERY:
        _last["sync"] = now
        publisher.sync_published()
    if now - _last["metrics"] > METRICS_EVERY:
        _last["metrics"] = now
        publisher.refresh_post_metrics()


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
    while True:
        _heartbeat()
        try:
            housekeeping()
        except Exception as exc:
            logger.error(f"estudio: erro nas tarefas periódicas: {exc}")
        try:
            if not produce_next():
                time.sleep(POLL_SECONDS)
        except Exception as exc:
            logger.error(f"estudio: erro no loop: {exc}")
            time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()

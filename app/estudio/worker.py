"""Worker do Estúdio: produz um vídeo da fila por vez, para sempre.

    python -m app.estudio.worker

Roda no container `estudio-worker` (docker-compose.yml). Ao iniciar, devolve
para a fila o que ficou "produzindo" de uma execução interrompida.
"""

import time
import traceback

from loguru import logger

from app.estudio import db, producer

POLL_SECONDS = 15
MAX_TENTATIVAS = 2


def run_once() -> bool:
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
        if item["tentativas"] < MAX_TENTATIVAS:
            db.update(item["id"], status=db.STATUS_FILA, erro=str(exc)[:1000])
        else:
            db.update(item["id"], status=db.STATUS_ERRO, erro=str(exc)[:1000])
    return True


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
            if not run_once():
                time.sleep(POLL_SECONDS)
        except Exception as exc:
            logger.error(f"estudio: erro no loop: {exc}")
            time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()

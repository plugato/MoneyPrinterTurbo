"""Agendamento e métricas do Estúdio.

Dois destinos (settings "destino"):
- "direto" (padrão): APIs oficiais do YouTube e do Instagram (app/estudio/direct.py);
- "upload_post": o vídeo sobe no agendamento e o Upload-Post publica no horário.
Itens agendados por um destino continuam nele (job_id == "direto" marca o direto).

Horários, fuso e plataformas ficam em storage/estudio/settings.json
(app/estudio/settings.py), editáveis na aba Piloto automático.
"""

import json
import os
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests
from loguru import logger

from app.config import config
from app.estudio import db, direct, settings

API = "https://api.upload-post.com"
DEFAULT_SLOTS = ["12:00", "19:00"]
DEFAULT_TZ = "America/Sao_Paulo"
DEFAULT_PLATFORMS = ["youtube", "instagram"]
MIN_LEAD = timedelta(minutes=20)
DIRECT_JOB = "direto"
RETRY_SCHEDULE_AFTER = timedelta(minutes=30)


class PublishError(RuntimeError):
    pass


# ------------------------------------------------------------------ config
def slots() -> list[str]:
    raw = settings.load().get("horarios") or DEFAULT_SLOTS
    out = []
    for s in raw:
        try:
            h, m = (int(x) for x in str(s).split(":"))
            out.append(f"{h:02d}:{m:02d}")
        except ValueError:
            continue
    return sorted(set(out)) or DEFAULT_SLOTS


def tz() -> ZoneInfo:
    return ZoneInfo(settings.load().get("timezone") or DEFAULT_TZ)


def platforms() -> list[str]:
    return list(settings.load().get("plataformas") or DEFAULT_PLATFORMS)


def destino() -> str:
    return settings.load().get("destino") or "direto"


def _is_direct(item: dict) -> bool:
    return item.get("job_id") == DIRECT_JOB


def _key() -> str:
    key = config.app.get("upload_post_api_key") or ""
    if not key:
        raise PublishError("Upload-Post sem API key configurada")
    return key


def _user() -> str:
    return config.app.get("upload_post_username") or "default"


def _headers() -> dict:
    return {"Authorization": f"Apikey {_key()}"}


def _check(resp: requests.Response) -> dict:
    try:
        data = resp.json()
    except ValueError:
        data = {"raw": resp.text[:300]}
    if resp.status_code >= 400 or (isinstance(data, dict) and data.get("success") is False):
        msg = data.get("message") or data.get("error") or data if isinstance(data, dict) else data
        raise PublishError(f"Upload-Post {resp.status_code}: {str(msg)[:300]}")
    return data


# ------------------------------------------------------------------- slots
def _parse_local(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value).replace(tzinfo=tz())
    except (TypeError, ValueError):
        return None


def taken_slots() -> set[str]:
    return {
        i["agendado_para"]
        for i in db.list_by_status(db.STATUS_AGENDADO, db.STATUS_PUBLICADO)
        if i["agendado_para"]
    }


def next_free_slot(after: datetime | None = None) -> str:
    """Próximo horário livre ('YYYY-MM-DDTHH:MM:00', hora local)."""
    zone = tz()
    start = max(after or datetime.now(zone), datetime.now(zone) + MIN_LEAD)
    taken = taken_slots()
    day = start.date()
    for _ in range(366):
        for s in slots():
            h, m = (int(x) for x in s.split(":"))
            when = datetime(day.year, day.month, day.day, h, m, tzinfo=zone)
            key = when.strftime("%Y-%m-%dT%H:%M:00")
            if when >= start and key not in taken:
                return key
        day += timedelta(days=1)
    raise PublishError("sem horário livre no próximo ano")


def is_long(item: dict) -> bool:
    return (item.get("extra") or {}).get("tipo") == "longo"


def next_free_long_slot(after: datetime | None = None) -> str:
    """Próximo dia/horário semanal dos vídeos longos ainda livre."""
    cfg = settings.load()
    zone = tz()
    try:
        h, m = (int(x) for x in str(cfg.get("longo_hora") or "15:00").split(":"))
    except ValueError:
        h, m = 15, 0
    weekday = int(cfg.get("longo_dia", 5)) % 7
    start = max(after or datetime.now(zone), datetime.now(zone) + MIN_LEAD)
    taken = taken_slots()
    day = start.date()
    for _ in range(400):
        when = datetime(day.year, day.month, day.day, h, m, tzinfo=zone)
        key = when.strftime("%Y-%m-%dT%H:%M:00")
        if day.weekday() == weekday and when >= start and key not in taken:
            return key
        day += timedelta(days=1)
    raise PublishError("sem horário livre para vídeo longo")


# --------------------------------------------------------------- publicar
def _hashtags(tags: list[str]) -> str:
    return " ".join(f"#{t}" for t in tags if t)


def _form(item: dict) -> list[tuple[str, str]]:
    """Campos do envio (iguais para agendar e para lançar agora)."""
    tags = item.get("tags") or []
    descricao = f"{item['descricao']}\n\n{_hashtags(tags)}".strip()
    plats = platforms()
    data = [
        ("user", _user()),
        ("title", item["titulo"][:100]),
        ("description", descricao),
        ("external_id", f"estudio-{item['id']}"),
    ]
    data += [("platform[]", p) for p in plats]
    if "youtube" in plats:
        data += [
            ("youtube_title", item["titulo"][:100]),
            ("youtube_description", descricao),
            ("privacyStatus", config.app.get("upload_post_youtube_privacy_status") or "public"),
            ("selfDeclaredMadeForKids", "false"),
            ("containsSyntheticMedia", "true"),
            ("categoryId", "1"),  # Film & Animation
        ]
        data += [("tags[]", t) for t in tags[:15]]
    if "instagram" in plats:
        data += [
            ("instagram_description", f"{item['titulo']}\n\n{descricao}"),
            ("media_type", "REELS"),
            ("share_to_feed", "true"),
        ]
    return data


def _post_video(item: dict, extra_fields: list[tuple[str, str]]) -> dict:
    if not os.path.isfile(item["video_path"]):
        raise PublishError("arquivo do vídeo não existe mais")
    with open(item["video_path"], "rb") as fh:
        resp = requests.post(
            f"{API}/api/upload", headers=_headers(), data=_form(item) + extra_fields,
            files={"video": fh}, timeout=600,
        )
    return _check(resp)


def schedule(item: dict, when: str | None = None) -> dict:
    """Sobe o vídeo e agenda. Retorna campos para gravar no banco."""
    longo = is_long(item)
    when = when or (next_free_long_slot() if longo else next_free_slot())
    if longo and destino() != "direto":
        raise PublishError("vídeo longo só sai pela publicação direta (aba Contas)")
    if destino() == "direto":
        # Vídeo longo é horizontal: só YouTube (Instagram não serve para 10 min).
        state = direct.schedule(item, _parse_local(when), ["youtube"] if longo else platforms())
        extra = dict(item.get("extra") or {})
        extra.pop("erro_agendamento", None)
        extra.pop("erro_agendamento_em", None)
        extra["direto"] = state
        logger.info(f"estudio: #{item['id']} agendado para {when} (direto: {', '.join(state)})")
        return {"status": db.STATUS_AGENDADO, "agendado_para": when, "job_id": DIRECT_JOB,
                "erro": "", "extra": extra}
    result = _post_video(item, [("scheduled_date", when), ("timezone", str(tz()))])
    job_id = result.get("job_id") or ""
    if not job_id:
        raise PublishError(f"agendamento sem job_id: {json.dumps(result)[:300]}")
    logger.info(f"estudio: #{item['id']} agendado para {when} (job {job_id})")
    return {"status": db.STATUS_AGENDADO, "agendado_para": when, "job_id": job_id, "erro": ""}


def publish_now(item: dict) -> None:
    """Cancela o agendamento (créditos voltam) e publica imediatamente.

    O Upload-Post não tem "publicar agora" para um job agendado, então o
    vídeo é enviado de novo sem data. O item continua "agendado" com o
    horário de agora; o sync_published marca como publicado quando sair.
    No destino direto, o worker publica em segundos (lancar_agora).
    """
    if _is_direct(item):
        extra = dict(item.get("extra") or {})
        extra["lancar_agora"] = True
        now = datetime.now(tz()).strftime("%Y-%m-%dT%H:%M:00")
        db.update(item["id"], agendado_para=now, extra=extra)
        logger.info(f"estudio: #{item['id']} marcado para lançar agora (direto)")
        return
    if item.get("job_id"):
        resp = requests.delete(
            f"{API}/api/uploadposts/schedule/{item['job_id']}", headers=_headers(), timeout=60
        )
        if resp.status_code != 404:
            _check(resp)
        db.update(item["id"], job_id="")
    request_id = str(uuid.uuid4())
    _post_video(item, [("async_upload", "true"), ("request_id", request_id)])
    now = datetime.now(tz()).strftime("%Y-%m-%dT%H:%M:00")
    extra = dict(item.get("extra") or {})
    extra["request_id"] = request_id
    extra["lancado_agora"] = True
    db.update(item["id"], status=db.STATUS_AGENDADO, agendado_para=now, job_id="", extra=extra)
    logger.info(f"estudio: #{item['id']} lançado agora (request {request_id})")


def cancel(item: dict) -> None:
    if _is_direct(item):
        direct.cancel(item)
        extra = dict(item.get("extra") or {})
        extra.pop("direto", None)
        extra.pop("lancar_agora", None)
        db.update(item["id"], status=db.STATUS_APROVADO, job_id="", agendado_para="", extra=extra)
        return
    if item.get("job_id"):
        resp = requests.delete(
            f"{API}/api/uploadposts/schedule/{item['job_id']}", headers=_headers(), timeout=60
        )
        if resp.status_code != 404:
            _check(resp)
    db.update(item["id"], status=db.STATUS_APROVADO, job_id="", agendado_para="")


def reschedule(item: dict, when: str) -> None:
    if _is_direct(item):
        direct.reschedule(item, _parse_local(when))
        db.update(item["id"], agendado_para=when)
        return
    resp = requests.patch(
        f"{API}/api/uploadposts/schedule/{item['job_id']}",
        headers=_headers(),
        json={"scheduled_date": when, "timezone": str(tz())},
        timeout=60,
    )
    _check(resp)
    db.update(item["id"], agendado_para=when)


def schedule_approved(limit: int = 4) -> int:
    """Agenda os aprovados (mais antigos primeiro). Usado pelo worker."""
    done = 0
    now = datetime.now(tz())
    for item in db.list_by_status(db.STATUS_APROVADO, order="atualizado_em")[:limit]:
        last = (item.get("extra") or {}).get("erro_agendamento_em")
        if last and now - datetime.fromisoformat(last) < RETRY_SCHEDULE_AFTER:
            continue  # não gastar cota repetindo o mesmo erro a cada volta
        try:
            db.update(item["id"], **schedule(item))
            done += 1
        except Exception as exc:
            logger.error(f"estudio: falha ao agendar #{item['id']}: {exc}")
            extra = dict(item.get("extra") or {})
            extra["erro_agendamento"] = str(exc)[:500]
            extra["erro_agendamento_em"] = now.isoformat(timespec="seconds")
            db.update(item["id"], extra=extra)
    return done


# ------------------------------------------------------------- resultados
def _get(path: str, **params) -> dict:
    resp = requests.get(f"{API}{path}", headers=_headers(), params=params, timeout=60)
    return _check(resp)


def publish_due() -> int:
    """Destino direto: publica o que venceu. Só o worker chama (evita duplicar)."""
    done = 0
    now = datetime.now(tz())
    for item in db.list_by_status(db.STATUS_AGENDADO, order="agendado_para"):
        if not _is_direct(item):
            continue
        force = bool((item.get("extra") or {}).get("lancar_agora"))
        when = _parse_local(item["agendado_para"])
        if not force and when and when > now:
            continue
        try:
            direct.publish_due(item, force=force)
            done += 1
        except Exception as exc:
            logger.error(f"estudio: publicação direta de #{item['id']} falhou: {exc}")
    return done


def refresh_tokens() -> None:
    try:
        direct.instagram_refresh_token()
    except Exception as exc:
        logger.warning(f"estudio: não deu para renovar o token do Instagram: {exc}")


def sync_published() -> int:
    """Upload-Post: marca como publicado o que já saiu e guarda links e request_id."""
    changed = 0
    now = datetime.now(tz())
    for item in db.list_by_status(db.STATUS_AGENDADO):
        if _is_direct(item):
            continue
        when = _parse_local(item["agendado_para"])
        if when and when > now:
            continue
        try:
            rows = _get("/api/uploadposts/history", external_id=f"estudio-{item['id']}", limit=10)
        except Exception as exc:
            logger.warning(f"estudio: histórico de #{item['id']} indisponível: {exc}")
            continue
        rows = rows.get("history") or []
        ok = [r for r in rows if r.get("success")]
        failed = [r for r in rows if r.get("success") is False]
        if not rows:
            continue
        extra = dict(item.get("extra") or {})
        extra["links"] = {r["platform"]: r.get("post_url") for r in ok}
        extra["request_id"] = next((r.get("request_id") for r in rows if r.get("request_id")), "")
        if failed:
            extra["falhas"] = {r["platform"]: r.get("error_message") for r in failed}
        db.update(item["id"], status=db.STATUS_PUBLICADO if ok else db.STATUS_ERRO,
                  erro="" if ok else "publicação falhou", extra=extra)
        changed += 1
    return changed


def refresh_post_metrics(max_items: int = 30) -> int:
    """Atualiza as métricas por vídeo publicado (guardadas em extra.metricas)."""
    done = 0
    items = db.list_by_status(db.STATUS_PUBLICADO, order="atualizado_em")[:max_items]
    diretos = [i for i in items if (i.get("extra") or {}).get("direto")]
    if diretos:
        done += direct.refresh_metrics(diretos)
    for item in items:
        if (item.get("extra") or {}).get("direto"):
            continue
        rid = (item.get("extra") or {}).get("request_id")
        if not rid:
            continue
        try:
            data = _get(f"/api/uploadposts/post-analytics/{rid}")
        except Exception as exc:
            logger.warning(f"estudio: métricas de #{item['id']} indisponíveis: {exc}")
            continue
        metricas = {}
        for plat, info in (data.get("platforms") or {}).items():
            m = (info or {}).get("post_metrics") or {}
            metricas[plat] = {
                k: m.get(k) for k in ("views", "likes", "comments", "shares", "saves", "reach")
                if isinstance(m.get(k), (int, float))
            }
        extra = dict(item.get("extra") or {})
        extra["metricas"] = metricas
        extra["metricas_em"] = datetime.now(tz()).isoformat(timespec="minutes")
        db.update(item["id"], extra=extra)
        done += 1
    return done


def account_analytics() -> dict:
    if destino() == "direto":
        return direct.account_analytics(platforms(), db.list_by_status(db.STATUS_PUBLICADO))
    return _get(f"/api/analytics/{_user()}", platforms=",".join(platforms()))


def total_views(item: dict) -> int:
    m = (item.get("extra") or {}).get("metricas") or {}
    return int(sum((v.get("views") or 0) for v in m.values()))


def performance_summary(limit: int = 30) -> str:
    """O que funcionou e o que não funcionou, para a próxima pauta aprender.
    Inclui ganchos dos campeões e dos fracassos e regras por formato tiradas dos números."""
    items = [i for i in db.list_by_status(db.STATUS_PUBLICADO) if (i.get("extra") or {}).get("metricas")]
    if len(items) < 3:
        return ""
    items.sort(key=total_views, reverse=True)
    items = items[:limit]
    top = items[:5]
    low = [i for i in items[-4:] if i not in top]
    by_fmt: dict[str, list[int]] = {}
    by_anime: dict[str, list[int]] = {}
    for i in items:
        by_fmt.setdefault((i["formato"] or "?").lower(), []).append(total_views(i))
        by_anime.setdefault(i["anime"] or "?", []).append(total_views(i))
    media = sum(total_views(i) for i in items) / len(items)

    def avg(d):
        return ", ".join(
            f"{k}: {sum(v) // len(v)} views/vídeo ({len(v)} vídeos)"
            for k, v in sorted(d.items(), key=lambda kv: -sum(kv[1]) / len(kv[1]))
        )

    def ret(i):  # YouTube Analytics; sem ele ainda, o do Instagram (sai na hora)
        m = (i.get("extra") or {}).get("metricas") or {}
        yt = (m.get("youtube") or {}).get("retencao")
        return yt if yt is not None else (m.get("instagram") or {}).get("retencao")

    def linha(i):
        r = ret(i)
        return (f"\"{i['tema']}\" (gancho: \"{i.get('gancho') or ''}\") = {total_views(i)} views"
                + (f", {r:.0f}% assistido em média" if r is not None else ""))

    com_ret = sorted((i for i in items if ret(i) is not None), key=ret, reverse=True)
    retencao = ""
    if len(com_ret) >= 3:
        retencao = (
            "RETENÇÃO (o que o YouTube usa para mostrar o Short a mais gente; acima de 80% é bom):\n"
            + "Mais assistidos até o fim: " + "; ".join(f"\"{i['tema']}\" {ret(i):.0f}%" for i in com_ret[:3]) + "\n"
            + "Mais abandonados: " + "; ".join(f"\"{i['tema']}\" {ret(i):.0f}%" for i in com_ret[-3:]) + "\n"
            + "Dê mais peso à retenção do que às views ao escolher o estilo.\n"
        )

    regras = []
    for fmt, v in by_fmt.items():
        m = sum(v) / len(v)
        if len(v) >= 2 and m < 0.5 * media:
            regras.append(f"- \"{fmt}\" está indo mal (média {int(m)} contra {int(media)} do canal): "
                          "no máximo 1 ideia nesse formato a cada 5.")
        elif m > 1.3 * media:
            regras.append(f"- \"{fmt}\" está indo bem (média {int(m)} contra {int(media)}): priorize.")
    return (
        "Desempenho dos vídeos já publicados no canal (aprenda com isso):\n"
        + "CAMPEÕES:\n" + "\n".join(linha(i) for i in top) + "\n"
        + "FRACASSOS:\n" + "\n".join(linha(i) for i in low) + "\n"
        + "Média por formato: " + avg(by_fmt) + "\n"
        + "Média por anime: " + avg(by_anime) + "\n"
        + retencao
        + ("Regras tiradas dos números:\n" + "\n".join(regras) + "\n" if regras else "")
        + "Copie o que os campeões têm em comum (tipo de tema, jeito do gancho, anime) e evite o padrão "
          "dos fracassos. Mantenha alguma variedade para continuar testando."
    )

"""Publicação direta no YouTube (Data API v3) e no Instagram (API do Instagram).

Sem intermediário pago:
- YouTube: o vídeo sobe na hora do agendamento como privado com `publishAt`;
  o próprio YouTube o torna público no horário.
- Instagram: a API não agenda. O vídeo fica "pendente" e o worker do Estúdio
  publica quando chega a hora (upload direto do arquivo, sem link público).

Credenciais em storage/estudio/contas.json (fora do git, relido a cada uso
para valer no worker e na WebUI sem reiniciar).
"""

import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlencode, urlparse

import requests
from loguru import logger

from app.estudio import comentario, db, playlists
from app.estudio import trava_audio

GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
YT_API = "https://www.googleapis.com/youtube/v3"
YT_UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos"
# force-ssl é exigido para comentar (commentThreads.insert)
YT_SCOPE = ("https://www.googleapis.com/auth/youtube https://www.googleapis.com/auth/youtube.force-ssl "
            "https://www.googleapis.com/auth/yt-analytics.readonly")
YT_REDIRECT = "http://localhost:8501"
OAUTH_STATE = "estudio-youtube"
IG_DEFAULT_HOST = "graph.instagram.com"
IG_DEFAULT_VERSION = "v23.0"
IG_REFRESH_BEFORE = timedelta(days=15)
IG_MAX_TRIES = 3
IG_RETRY_AFTER = timedelta(minutes=10)


class DirectError(RuntimeError):
    pass


# ----------------------------------------------------------------- contas
def _path() -> str:
    return os.path.join(os.path.dirname(db.db_path()), "contas.json")


def load_accounts() -> dict:
    try:
        with open(_path(), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = {}
    data.setdefault("youtube", {})
    data.setdefault("instagram", {})
    return data


def save_accounts(data: dict) -> None:
    tmp = _path() + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, _path())


def _update_account(platform: str, **values) -> dict:
    data = load_accounts()
    data[platform] = {**data[platform], **values}
    save_accounts(data)
    return data[platform]


def youtube_ready() -> bool:
    yt = load_accounts()["youtube"]
    return bool(yt.get("client_id") and yt.get("client_secret") and yt.get("refresh_token"))


def instagram_ready() -> bool:
    ig = load_accounts()["instagram"]
    return bool(ig.get("access_token") and ig.get("user_id"))


def _check(resp: requests.Response, who: str) -> dict:
    try:
        data = resp.json() if resp.content else {}
    except ValueError:
        data = {"raw": resp.text[:300]}
    if resp.status_code >= 400:
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            msg = err.get("message") or err
        else:
            msg = data.get("error_description") or err or data
        raise DirectError(f"{who} {resp.status_code}: {str(msg)[:400]}")
    return data


# ---------------------------------------------------------------- YouTube
def youtube_auth_url(client_id: str, client_secret: str) -> str:
    _update_account("youtube", client_id=client_id.strip(), client_secret=client_secret.strip())
    return GOOGLE_AUTH + "?" + urlencode({
        "client_id": client_id.strip(),
        "redirect_uri": YT_REDIRECT,
        "response_type": "code",
        "scope": YT_SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "state": OAUTH_STATE,
    })


def youtube_finish_auth(code_or_url: str) -> dict:
    """Troca o código (ou a URL inteira para onde o Google redirecionou)."""
    code = code_or_url.strip()
    if "code=" in code:
        code = (parse_qs(urlparse(code).query).get("code") or [""])[0]
    if not code:
        raise DirectError("código de autorização não encontrado na URL")
    yt = load_accounts()["youtube"]
    data = _check(requests.post(GOOGLE_TOKEN, data={
        "code": code,
        "client_id": yt.get("client_id", ""),
        "client_secret": yt.get("client_secret", ""),
        "redirect_uri": YT_REDIRECT,
        "grant_type": "authorization_code",
    }, timeout=60), "Google")
    if not data.get("refresh_token"):
        raise DirectError("o Google não devolveu refresh_token; tente conectar de novo")
    _update_account(
        "youtube",
        refresh_token=data["refresh_token"],
        access_token=data.get("access_token", ""),
        expires_at=time.time() + int(data.get("expires_in", 3600)) - 60,
    )
    canal = youtube_channel()
    _update_account("youtube", canal={"id": canal.get("id"), "titulo": canal.get("titulo")})
    return canal


def _yt_token() -> str:
    yt = load_accounts()["youtube"]
    if not yt.get("refresh_token"):
        raise DirectError("YouTube não conectado (aba Contas)")
    if yt.get("access_token") and time.time() < float(yt.get("expires_at") or 0):
        return yt["access_token"]
    data = _check(requests.post(GOOGLE_TOKEN, data={
        "client_id": yt["client_id"],
        "client_secret": yt["client_secret"],
        "refresh_token": yt["refresh_token"],
        "grant_type": "refresh_token",
    }, timeout=60), "Google")
    _update_account(
        "youtube",
        access_token=data["access_token"],
        expires_at=time.time() + int(data.get("expires_in", 3600)) - 60,
    )
    return data["access_token"]


def _yt(method: str, path: str, **kwargs) -> dict:
    headers = {"Authorization": f"Bearer {_yt_token()}", **kwargs.pop("headers", {})}
    resp = requests.request(method, f"{YT_API}{path}", headers=headers, timeout=60, **kwargs)
    return _check(resp, "YouTube")


def youtube_channel() -> dict:
    data = _yt("GET", "/channels", params={"part": "snippet,statistics", "mine": "true"})
    items = data.get("items") or []
    if not items:
        raise DirectError("essa conta Google não tem canal do YouTube")
    ch = items[0]
    st = ch.get("statistics") or {}
    return {
        "id": ch["id"],
        "titulo": (ch.get("snippet") or {}).get("title", ""),
        "inscritos": int(st.get("subscriberCount") or 0),
        "views": int(st.get("viewCount") or 0),
        "videos": int(st.get("videoCount") or 0),
    }


def _utc(when_local: datetime) -> str:
    return when_local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _yt_status(publish_at: datetime | None) -> dict:
    status: dict[str, object] = {"selfDeclaredMadeForKids": False, "containsSyntheticMedia": True}
    if publish_at:
        status.update(privacyStatus="private", publishAt=_utc(publish_at))
    else:
        status["privacyStatus"] = "public"
    return status


def youtube_upload(item: dict, description: str, publish_at: datetime | None) -> str:
    trava_audio.garantir(item["video_path"], item.get("roteiro") or "")
    path = item["video_path"]
    if not os.path.isfile(path):
        raise DirectError("arquivo do vídeo não existe mais")
    size = os.path.getsize(path)
    body = {
        "snippet": {
            "title": item["titulo"][:100],
            "description": description[:4900],
            "tags": (item.get("tags") or [])[:15],
            "categoryId": "1",  # Film & Animation
            "defaultLanguage": "pt-BR",
            "defaultAudioLanguage": "pt-BR",
        },
        "status": _yt_status(publish_at),
    }
    start = requests.post(
        YT_UPLOAD,
        params={"uploadType": "resumable", "part": "snippet,status"},
        headers={
            "Authorization": f"Bearer {_yt_token()}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": "video/mp4",
            "X-Upload-Content-Length": str(size),
        },
        data=json.dumps(body),
        timeout=60,
    )
    _check(start, "YouTube")
    location = start.headers.get("Location")
    if not location:
        raise DirectError("YouTube não devolveu o endereço de upload")
    with open(path, "rb") as fh:
        resp = requests.put(
            location, data=fh,
            headers={"Content-Type": "video/mp4", "Content-Length": str(size)},
            timeout=1800,
        )
    video = _check(resp, "YouTube")
    logger.info(f"estudio: YouTube recebeu #{item['id']} → {video.get('id')}")
    return video["id"]


def youtube_set_schedule(video_id: str, publish_at: datetime | None) -> None:
    _yt("PUT", "/videos", params={"part": "status"},
        json={"id": video_id, "status": _yt_status(publish_at)})


def youtube_delete(video_id: str) -> None:
    resp = requests.delete(f"{YT_API}/videos", params={"id": video_id},
                           headers={"Authorization": f"Bearer {_yt_token()}"}, timeout=60)
    if resp.status_code != 404:
        _check(resp, "YouTube")


def youtube_videos(ids: list[str]) -> dict:
    out = {}
    for i in range(0, len(ids), 50):
        data = _yt("GET", "/videos", params={"part": "statistics,status", "id": ",".join(ids[i:i + 50])})
        for v in data.get("items") or []:
            out[v["id"]] = v
    return out


def youtube_set_thumbnail(video_id: str, path: str) -> None:
    with open(path, "rb") as fh:
        resp = requests.post(
            "https://www.googleapis.com/upload/youtube/v3/thumbnails/set",
            params={"videoId": video_id, "uploadType": "media"},
            headers={"Authorization": f"Bearer {_yt_token()}", "Content-Type": "image/jpeg"},
            data=fh.read(), timeout=120,
        )
    _check(resp, "YouTube")


def youtube_link(video_id: str) -> str:
    return f"https://www.youtube.com/shorts/{video_id}"


# -------------------------------------------------------------- Instagram
def _ig_base() -> str:
    ig = load_accounts()["instagram"]
    host = ig.get("graph_host") or IG_DEFAULT_HOST
    return f"https://{host}/{ig.get('api_version') or IG_DEFAULT_VERSION}"


def _ig_token() -> str:
    token = load_accounts()["instagram"].get("access_token")
    if not token:
        raise DirectError("Instagram não conectado (aba Contas)")
    return token


def _ig(method: str, path: str, **kwargs) -> dict:
    params = {**kwargs.pop("params", {}), "access_token": _ig_token()}
    resp = requests.request(method, f"{_ig_base()}{path}", params=params, timeout=120, **kwargs)
    return _check(resp, "Instagram")


def instagram_connect(token: str) -> dict:
    """Confere o token (gerado no painel do app da Meta) e só então guarda."""
    token = re.sub(r"\s+", "", token or "")
    if re.fullmatch(r"[0-9a-f]{32}", token):
        raise DirectError("isso é a Chave Secreta do app (32 letras/números), não o token. O token começa "
                          "com IGAA e é bem mais longo: gere em Casos de uso › API do Instagram › "
                          "Configuração da API com login do Instagram › Gerar tokens de acesso.")
    if re.fullmatch(r"\d{10,20}", token):
        raise DirectError("isso é um ID (só números), não o token. O token começa com IGAA e é bem mais longo.")
    if token.startswith("EAA"):
        return _instagram_connect_facebook(token)
    if len(token) < 100:
        raise DirectError(f"o token está curto demais ({len(token)} caracteres): copie ele inteiro (começa com IGAA).")
    host = load_accounts()["instagram"].get("graph_host") or IG_DEFAULT_HOST
    resp = requests.get(f"https://{host}/{IG_DEFAULT_VERSION}/me", timeout=60, params={
        "fields": "user_id,username,account_type,followers_count,media_count", "access_token": token})
    me = _check(resp, "Instagram")
    user_id = str(me.get("user_id") or me.get("id") or "")
    if not user_id:
        raise DirectError(f"resposta inesperada do Instagram: {me}")
    _update_account("instagram", access_token=token, expires_at=time.time() + 60 * 86400,
                    obtido_em=time.time(), user_id=user_id, username=me.get("username", ""),
                    graph_host=IG_DEFAULT_HOST, tipo="instagram")
    return me


def _instagram_connect_facebook(token: str) -> dict:
    """Apps novos da Meta (login unificado): token do Facebook (EAA...).
    Acha a Página ligada à conta profissional do Instagram e guarda o token da
    Página, que não vence se o token do usuário for de longa duração."""
    base = f"https://graph.facebook.com/{IG_DEFAULT_VERSION}"
    contas = _check(requests.get(f"{base}/me/accounts", timeout=60, params={
        "fields": "name,access_token,instagram_business_account{id,username}", "access_token": token}),
        "Facebook")
    paginas = [p for p in contas.get("data") or [] if p.get("instagram_business_account")]
    if not paginas:
        raise DirectError("o token não enxerga nenhuma Página do Facebook ligada a uma conta profissional do "
                          "Instagram. Ligue o Instagram a uma Página (Instagram › Configurações › Central de "
                          "contas, ou na Página › Configurações › Contas vinculadas) e gere o token marcando "
                          "pages_show_list, pages_read_engagement, instagram_basic, instagram_content_publish, "
                          "instagram_manage_comments e instagram_manage_insights.")
    pag = paginas[0]
    ig = pag["instagram_business_account"]
    page_token = pag.get("access_token") or token
    info = _check(requests.get(f"{base}/debug_token", timeout=60, params={
        "input_token": page_token, "access_token": page_token}), "Facebook").get("data") or {}
    vence = float(info.get("expires_at") or 0)
    if 0 < vence < time.time() + 7 * 86400:
        raise DirectError("o token é de curta duração (vence em horas). No Depurador de token de acesso "
                          "(developers.facebook.com/tools/debug/accesstoken) clique em \"Estender token de "
                          "acesso\" e cole o token novo.")
    _update_account("instagram", access_token=page_token, obtido_em=time.time(),
                    expires_at=vence or time.time() + 3650 * 86400, user_id=ig["id"],
                    username=ig.get("username", ""), graph_host="graph.facebook.com", tipo="facebook",
                    pagina=pag.get("name", ""))
    return {"username": ig.get("username", ""), "user_id": ig["id"], "pagina": pag.get("name", "")}


def instagram_refresh_token(force: bool = False) -> bool:
    """Renova o token de 60 dias quando faltam menos de 15 (token precisa ter 24 h)."""
    ig = load_accounts()["instagram"]
    if not ig.get("access_token") or ig.get("tipo") == "facebook":  # token da Página não precisa renovar
        return False
    left = float(ig.get("expires_at") or 0) - time.time()
    age = time.time() - float(ig.get("obtido_em") or 0)
    if not force and (left > IG_REFRESH_BEFORE.total_seconds() or age < 86400):
        return False
    data = _check(requests.get(
        "https://graph.instagram.com/refresh_access_token",
        params={"grant_type": "ig_refresh_token", "access_token": ig["access_token"]},
        timeout=60,
    ), "Instagram")
    _update_account("instagram", access_token=data["access_token"], obtido_em=time.time(),
                    expires_at=time.time() + int(data.get("expires_in", 60 * 86400)))
    logger.info("estudio: token do Instagram renovado")
    return True


def instagram_publish(item: dict, caption: str) -> tuple[str, str]:
    trava_audio.garantir(item["video_path"], item.get("roteiro") or "")
    """Cria o contêiner de Reels, envia o arquivo, espera processar e publica."""
    path = item["video_path"]
    if not os.path.isfile(path):
        raise DirectError("arquivo do vídeo não existe mais")
    uid = load_accounts()["instagram"]["user_id"]
    container = _ig("POST", f"/{uid}/media", data={
        "media_type": "REELS",
        "upload_type": "resumable",
        "caption": caption[:2200],
        "share_to_feed": "true",
    })
    cid = container["id"]
    uri = container.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{_ig_base().rsplit('/', 1)[1]}/{cid}"
    size = os.path.getsize(path)
    # O contêiner recém-criado costuma recusar o 1º envio (ProcessingFailedError) e
    # aceitar o mesmo envio logo depois. Às vezes o envio "falha" mas o vídeo chegou:
    # por isso, depois de cada erro, confere o estado do contêiner.
    def _pronto() -> bool:
        return _ig("GET", f"/{cid}", params={"fields": "status_code"}).get("status_code") == "FINISHED"

    for tentativa in range(5):
        time.sleep(5 + 10 * tentativa)
        with open(path, "rb") as fh:
            resp = requests.post(uri, data=fh, timeout=1800, headers={
                "Authorization": f"OAuth {_ig_token()}",
                "offset": "0",
                "file_size": str(size),
            })
        if resp.ok or _pronto():
            break
        logger.warning(f"estudio: envio ao Instagram recusado (tentativa {tentativa + 1}): {resp.text[:200]}")
    else:
        _check(resp, "Instagram upload")
    deadline = time.time() + 900
    while True:
        st = _ig("GET", f"/{cid}", params={"fields": "status_code,status"})
        code = st.get("status_code")
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            raise DirectError(f"Instagram recusou o vídeo: {st.get('status') or code}")
        if time.time() > deadline:
            raise DirectError("Instagram demorou demais para processar o vídeo")
        time.sleep(8)
    media = _ig("POST", f"/{uid}/media_publish", data={"creation_id": cid})
    mid = media["id"]
    try:
        link = _ig("GET", f"/{mid}", params={"fields": "permalink"}).get("permalink", "")
    except DirectError:
        link = ""
    logger.info(f"estudio: Instagram publicou #{item['id']} → {mid}")
    return mid, link


def instagram_insights(media_id: str) -> dict:
    data = _ig("GET", f"/{media_id}/insights",
               params={"metric": "views,reach,likes,comments,shares,saved,ig_reels_avg_watch_time"})
    out = {}
    for row in data.get("data") or []:
        values = row.get("values") or [{}]
        value = (row.get("total_value") or {}).get("value", values[0].get("value"))
        if not isinstance(value, (int, float)):
            continue
        if row["name"] == "ig_reels_avg_watch_time":  # vem em milissegundos
            out["seg_medios"] = round(value / 1000, 1)
        else:
            out["saves" if row["name"] == "saved" else row["name"]] = value
    return out


def duracao_video(item: dict) -> float | None:
    """Duração do vídeo em segundos (guardada em extra["duracao"] depois da 1ª leitura)."""
    extra = item.get("extra") or {}
    if extra.get("duracao"):
        return float(extra["duracao"])
    path = item.get("video_path") or ""
    if not os.path.isfile(path):
        return None
    import subprocess
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                             capture_output=True, text=True, timeout=30).stdout.strip()
        return round(float(out), 1)
    except (ValueError, OSError, subprocess.SubprocessError):
        return None


def instagram_account() -> dict:
    ig = load_accounts()["instagram"]
    alvo = f"/{ig['user_id']}" if ig.get("tipo") == "facebook" else "/me"  # no Facebook, /me é a Página
    return _ig("GET", alvo, params={"fields": "username,followers_count,media_count"})


# ------------------------------------------------- fluxo do Estúdio (item)
def caption_for(item: dict) -> tuple[str, str]:
    """(descrição do YouTube, legenda do Instagram)."""
    tags = " ".join(f"#{t}" for t in (item.get("tags") or []) if t)
    descricao = f"{item.get('descricao') or ''}\n\n{tags}".strip()
    return descricao, f"{item['titulo']}\n\n{descricao}"


def _state(item: dict) -> dict:
    return dict((item.get("extra") or {}).get("direto") or {})


def _save_state(item: dict, state: dict, **fields) -> dict:
    extra = dict(item.get("extra") or {})
    extra["direto"] = state
    db.update(item["id"], extra=extra, **fields)
    return db.get(item["id"]) or item


def schedule(item: dict, when: datetime, plats: list[str]) -> dict:
    """Prepara a publicação. Retorna o novo estado (gravado pelo chamador)."""
    # Checa todas as contas ANTES de enviar qualquer coisa: se o Instagram
    # faltar depois do upload, o item volta a "aprovado" e subiria de novo.
    if not plats:
        raise DirectError("Nenhuma plataforma marcada (aba Contas)")
    if "youtube" in plats and not youtube_ready():
        raise DirectError("YouTube não conectado (aba Contas)")
    if "instagram" in plats and not instagram_ready():
        raise DirectError("Instagram não conectado (aba Contas)")
    state = {}
    desc, _ = caption_for(item)
    if "instagram" in plats:
        state["instagram"] = {"estado": "pendente", "tentativas": 0}
    if "youtube" in plats:
        publish_at = when if when > datetime.now(when.tzinfo) + timedelta(minutes=2) else None
        vid = youtube_upload(item, desc, publish_at)
        longo = (item.get("extra") or {}).get("tipo") == "longo"
        link = f"https://www.youtube.com/watch?v={vid}" if longo else youtube_link(vid)
        state["youtube"] = {"id": vid, "estado": "agendado", "link": link}
        thumb = (item.get("extra") or {}).get("miniatura")
        if thumb and os.path.isfile(thumb):
            try:
                youtube_set_thumbnail(vid, thumb)
            except Exception as exc:  # canal sem verificação por telefone não aceita miniatura
                logger.warning(f"estudio: miniatura não enviada para #{item['id']}: {exc}")
                state["youtube"]["miniatura_erro"] = str(exc)[:200]
    return state


def cancel(item: dict) -> None:
    yt = _state(item).get("youtube") or {}
    if yt.get("id") and yt.get("estado") != "publicado":
        youtube_delete(yt["id"])


def reschedule(item: dict, when: datetime) -> None:
    yt = _state(item).get("youtube") or {}
    if yt.get("id") and yt.get("estado") == "agendado":
        youtube_set_schedule(yt["id"], when)


def publish_due(item: dict, force: bool = False) -> dict:
    """Publica o que venceu (Instagram) e fecha o item quando tudo terminou."""
    state = _state(item)
    _, caption = caption_for(item)
    yt = state.get("youtube")
    if yt and yt.get("estado") == "agendado":
        if force:
            youtube_set_schedule(yt["id"], None)
        yt["estado"] = "publicado"
    ig = state.get("instagram")
    if ig and ig.get("estado") == "pendente":
        last = float(ig.get("ultima_tentativa") or 0)
        if force or time.time() - last > IG_RETRY_AFTER.total_seconds():
            ig["tentativas"] = int(ig.get("tentativas") or 0) + 1
            ig["ultima_tentativa"] = time.time()
            item = _save_state(item, state)  # marca antes: evita publicar duas vezes
            try:
                mid, link = instagram_publish(item, caption)
                ig.update(estado="publicado", id=mid, link=link, erro="")
            except Exception as exc:
                logger.error(f"estudio: Instagram falhou em #{item['id']}: {exc}")
                ig["erro"] = str(exc)[:400]
                if ig["tentativas"] >= IG_MAX_TRIES:
                    ig["estado"] = "erro"
    comentario.comentar(item, state)
    playlists.organizar(item, state)
    pending = [p for p, s in state.items() if s.get("estado") in ("agendado", "pendente")]
    if pending:
        return _save_state(item, state)
    ok = {p: s.get("link") for p, s in state.items() if s.get("estado") == "publicado"}
    falhas = {p: s.get("erro") for p, s in state.items() if s.get("estado") == "erro"}
    extra = dict(item.get("extra") or {})
    extra.update(direto=state, links=ok)
    if falhas:
        extra["falhas"] = falhas
    db.update(item["id"], extra=extra,
              status=db.STATUS_PUBLICADO if ok else db.STATUS_ERRO,
              erro="" if ok else "publicação falhou: " + "; ".join(f"{p}: {e}" for p, e in falhas.items()))
    return db.get(item["id"]) or item


def youtube_retention(ids: list[str]) -> dict:
    """Retenção por vídeo (YouTube Analytics): {id: {"retencao": % médio assistido,
    "seg_medios": segundos médios, "inscritos": inscritos ganhos}}. Precisa do escopo
    yt-analytics.readonly (reconectar o YouTube uma vez)."""
    out: dict = {}
    for k in range(0, len(ids), 50):
        lote = ids[k:k + 50]
        resp = requests.get("https://youtubeanalytics.googleapis.com/v2/reports", params={
            "ids": "channel==MINE", "startDate": "2020-01-01",
            "endDate": datetime.now().strftime("%Y-%m-%d"),
            "metrics": "averageViewPercentage,averageViewDuration,subscribersGained",
            "dimensions": "video", "filters": "video==" + ",".join(lote),
        }, headers={"Authorization": f"Bearer {_yt_token()}"}, timeout=60)
        data = _check(resp, "YouTube Analytics")
        for row in data.get("rows") or []:
            out[row[0]] = {"retencao": round(float(row[1]), 1), "seg_medios": int(row[2]),
                           "inscritos": int(row[3])}
    return out


def youtube_curve(video_id: str) -> list[tuple[float, float]]:
    """Curva de retenção: [(fração do vídeo 0-1, fração do público ainda assistindo)].
    Vazia enquanto o YouTube não junta dados suficientes do vídeo."""
    resp = requests.get("https://youtubeanalytics.googleapis.com/v2/reports", params={
        "ids": "channel==MINE", "startDate": "2020-01-01", "endDate": datetime.now().strftime("%Y-%m-%d"),
        "metrics": "audienceWatchRatio", "dimensions": "elapsedVideoTimeRatio", "filters": f"video=={video_id}",
    }, headers={"Authorization": f"Bearer {_yt_token()}"}, timeout=60)
    return [(float(a), float(b)) for a, b in (_check(resp, "YouTube Analytics").get("rows") or [])]


def refresh_metrics(items: list[dict]) -> int:
    yt_ids = {}
    for it in items:
        vid = ((_state(it).get("youtube") or {}).get("id"))
        if vid:
            yt_ids[vid] = it["id"]
    yt_data = {}
    if yt_ids and youtube_ready():
        try:
            yt_data = youtube_videos(list(yt_ids))
        except Exception as exc:
            logger.warning(f"estudio: métricas do YouTube indisponíveis: {exc}")
    yt_ret = {}
    if yt_data:
        try:
            yt_ret = youtube_retention(list(yt_data))
        except Exception as exc:  # sem o escopo de Analytics: segue só com views
            logger.info(f"estudio: retenção do YouTube indisponível (reconecte o YouTube): {str(exc)[:150]}")
    done = 0
    for it in items:
        state = _state(it)
        metricas = dict((it.get("extra") or {}).get("metricas") or {})
        extra = dict(it.get("extra") or {})
        vid = (state.get("youtube") or {}).get("id")
        if vid in yt_data:
            st = yt_data[vid].get("statistics") or {}
            metricas["youtube"] = {k: int(st[s]) for k, s in
                                   (("views", "viewCount"), ("likes", "likeCount"), ("comments", "commentCount"))
                                   if st.get(s) is not None}
            antes = (it.get("extra") or {}).get("metricas", {}).get("youtube") or {}
            metricas["youtube"].update({k: antes[k] for k in ("retencao", "seg_medios", "inscritos") if k in antes})
            metricas["youtube"].update(yt_ret.get(vid) or {})
            if yt_ret.get(vid):  # a curva muda nos primeiros dias: atualiza junto
                try:
                    from app.estudio import retencao
                    curva = youtube_curve(vid)
                    if curva:
                        extra["curva"] = curva
                        extra["quedas"] = retencao.quedas(it, curva, duracao_video(it))
                except Exception as exc:
                    logger.info(f"estudio: curva de retenção de #{it['id']} indisponível: {str(exc)[:120]}")
            status = yt_data[vid].get("status") or {}
            if status.get("privacyStatus") == "private" and not status.get("publishAt"):
                extra.setdefault("falhas", {})["youtube"] = (
                    "o vídeo continua privado: projeto do Google Cloud ainda sem auditoria da "
                    "API do YouTube (deixe público no YouTube Studio)"
                )
        mid = (state.get("instagram") or {}).get("id")
        if mid and instagram_ready():
            try:
                metricas["instagram"] = instagram_insights(mid)
                dur = duracao_video(it)
                if dur:
                    extra["duracao"] = dur
                    seg = metricas["instagram"].get("seg_medios")
                    if seg:
                        metricas["instagram"]["retencao"] = round(min(100.0, 100 * seg / dur), 1)
            except Exception as exc:
                logger.warning(f"estudio: métricas do Instagram de #{it['id']} indisponíveis: {exc}")
        if metricas:
            extra["metricas"] = metricas
            extra["metricas_em"] = datetime.now().isoformat(timespec="minutes")
            db.update(it["id"], extra=extra)
            done += 1
    return done


def account_analytics(plats: list[str], items: list[dict]) -> dict:
    out = {}

    def total(plat, key):
        return sum(int(((i.get("extra") or {}).get("metricas") or {}).get(plat, {}).get(key) or 0) for i in items)

    if "youtube" in plats and youtube_ready():
        ch = youtube_channel()
        out["youtube"] = {"followers": ch["inscritos"], "views": ch["views"],
                          "likes": total("youtube", "likes"), "comments": total("youtube", "comments")}
    if "instagram" in plats and instagram_ready():
        acc = instagram_account()
        out["instagram"] = {"followers": acc.get("followers_count"), "views": total("instagram", "views"),
                            "reach": total("instagram", "reach"), "likes": total("instagram", "likes"),
                            "comments": total("instagram", "comments")}
    return out

"""🎬 Estúdio: pauta → produção → revisão → agenda → resultados.

A produção, o agendamento e o piloto automático rodam no container
`estudio-worker`; esta página lê e grava no banco do Estúdio
(app/estudio/db.py) e consulta as plataformas para métricas.
"""

import os
import time
from datetime import date, datetime, timedelta

import pandas as pd
import streamlit as st

from app.config import config
from app.estudio import autopilot, comentario, db, direct, publisher, settings
from app.explicador import estudio as explicativo
from app.explicador import ui as explicativo_ui
from app.services import comfyui_local, episodes

st.set_page_config(page_title="Estúdio", page_icon="🎬", layout="wide")

st.title("🎬 Estúdio")
st.caption(
    "Escolha os temas, o resto é automático. Você só revisa; os aprovados são "
    f"agendados sozinhos às {' e '.join(publisher.slots())} em {', '.join(publisher.platforms())}."
)

WEEKDAYS = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]


def _when(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%d/%m %H:%M")


def _slot_label(value: str) -> str:
    try:
        d = datetime.fromisoformat(value)
    except ValueError:
        return value or "?"
    return f"{WEEKDAYS[d.weekday()]} {d:%d/%m} às {d:%H:%M}"


def _worker_alive() -> bool:
    try:
        return time.time() - os.path.getmtime(db.db_path() + ".heartbeat") < 600
    except OSError:
        return False


def _fmt_int(v) -> str:
    try:
        return f"{int(v):,}".replace(",", ".")
    except (TypeError, ValueError):
        return "–"


def _render_equipe(equipe: dict):
    """Relatório da equipe de IA (pesquisador, editor, revisor)."""
    if not equipe:
        return
    rev = equipe.get("revisao") or {}
    pesquisa = equipe.get("pesquisa") or {}
    if rev.get("nota_visual") is not None:
        c1, c2, c3 = st.columns(3)
        c1.metric("🎞️ Visual", f"{rev.get('nota_visual')}/10")
        c2.metric("📝 Roteiro", f"{rev.get('nota_roteiro')}/10")
        c3.metric("🔧 Cenas corrigidas", equipe.get("correcoes", 0))
    with st.expander("🤖 Relatório da equipe de IA", expanded=bool(rev.get("cenas_erradas") or rev.get("fatos_duvidosos"))):
        if rev.get("comentario"):
            st.markdown(f"**Revisor:** {rev['comentario']}")
        if rev.get("fatos_duvidosos"):
            st.warning("Fatos para conferir: " + "; ".join(rev["fatos_duvidosos"]))
        if rev.get("cenas_erradas"):
            st.markdown("**Cenas que ainda podem melhorar:** " + "; ".join(
                f"cena {c['cena']}: {c.get('problema', '')}" for c in rev["cenas_erradas"]))
        if rev.get("erro") or rev.get("pulado"):
            st.caption(f"Revisor não rodou: {rev.get('erro') or rev.get('pulado')}")
        rot = equipe.get("roteiro") or {}
        if rot.get("mudancas"):
            st.markdown("**Revisor de roteiro corrigiu:**\n" + "\n".join(f"- {m}" for m in rot["mudancas"]))
        if pesquisa.get("novos") or pesquisa.get("reais"):
            st.markdown("**Pesquisador buscou:** " + ", ".join(
                list(pesquisa.get("novos") or []) + [r["nome"] for r in pesquisa.get("reais") or []]))
        if pesquisa.get("falhas"):
            st.caption("Sem imagem encontrada: " + ", ".join(pesquisa["falhas"]))
        inicial = equipe.get("revisao_inicial") or {}
        if equipe.get("correcoes"):
            st.caption(
                f"1ª revisão: visual {inicial.get('nota_visual')}/10 com "
                f"{len(inicial.get('cenas_erradas') or [])} cena(s) errada(s) → editor corrigiu e o vídeo foi remontado."
            )


counts = db.counts()
cols = st.columns(6)
cols[0].metric("💡 Ideias", counts.get(db.STATUS_IDEIA, 0))
cols[1].metric("⏳ Produção", counts.get(db.STATUS_FILA, 0) + counts.get(db.STATUS_PRODUZINDO, 0))
cols[2].metric("👀 Revisar", counts.get(db.STATUS_REVISAO, 0))
cols[3].metric("📅 Agendados", counts.get(db.STATUS_AGENDADO, 0) + counts.get(db.STATUS_APROVADO, 0))
cols[4].metric("🚀 Publicados", counts.get(db.STATUS_PUBLICADO, 0))
cols[5].metric("❌ Erros", counts.get(db.STATUS_ERRO, 0))
if not _worker_alive():
    st.warning(
        "O produtor (container `estudio-worker`) não está respondendo. "
        "Produção, agendamento e piloto automático só andam com ele ligado."
    )

tabs = st.tabs(["💡 Pauta", "🧊 Explicativo 3D", "⏳ Produção", "👀 Revisão", "📅 Agenda", "📈 Resultados",
                "🤖 Piloto automático", "🔗 Contas", "📼 Episódios", "💬 Comentários", "📱 TikTok"])

if publisher.destino() == "direto":
    _faltam = [n for n, ok in (("YouTube", direct.youtube_ready()), ("Instagram", direct.instagram_ready()))
               if n.lower() in publisher.platforms() and not ok]
    if _faltam:
        st.info(f"Conecte {' e '.join(_faltam)} na aba 🔗 Contas para os vídeos aprovados serem agendados.")

# --------------------------------------------------------------------- Pauta
with tabs[0]:
    with st.form("pauta_form"):
        tipo_pauta = st.radio("Tipo de vídeo", ["Short (vertical, 30-45 s)", "Vídeo longo (horizontal, ~10 min)"],
                              horizontal=True)
        col_a, col_b, col_c = st.columns([2, 2, 1])
        anime = col_a.text_input("Anime específico (opcional)", placeholder="Vazio = em alta agora")
        foco = col_b.text_input("Foco (opcional)", placeholder="Ex.: teorias, vilões")
        qtd = col_c.number_input("Quantas", 3, 15, 10)
        gerar = st.form_submit_button("✨ Gerar pauta", type="primary", width="stretch")
    if gerar:
        with st.spinner("Buscando o que está em alta e pensando nos temas (≈20 s)..."):
            try:
                ids = autopilot.make_pauta(count=int(qtd), focus=foco, anime=anime,
                                           longo=tipo_pauta.startswith("Vídeo longo"))
                st.success(f"{len(ids)} ideias novas na pauta.")
            except Exception as exc:
                st.error(f"Não deu para gerar a pauta: {exc}")
    if publisher.performance_summary():
        st.caption("📈 A pauta já leva em conta o desempenho dos vídeos publicados.")

    ideias = db.list_by_status(db.STATUS_IDEIA, order="criado_em DESC")
    if not ideias:
        st.info("Pauta vazia. Clique em **Gerar pauta**.")
    else:
        st.write("Marque os temas que quer produzir:")
        escolhidos = []
        for item in ideias:
            with st.container(border=True):
                col_chk, col_txt = st.columns([1, 12], vertical_alignment="center")
                if col_chk.checkbox("Escolher", key=f"pick_{item['id']}", label_visibility="collapsed"):
                    escolhidos.append(item["id"])
                col_txt.markdown(
                    ("🎞️ **VÍDEO LONGO** · " if publisher.is_long(item) else "")
                    + f"**{item['tema']}**  \n"
                    f"🎬 *{item['anime']}* · {item['formato']} · 🪝 \"{item['gancho']}\"  \n"
                    f"<small>{item['por_que']}</small>",
                    unsafe_allow_html=True,
                )
        b1, b2 = st.columns(2)
        if b1.button(f"▶️ Produzir {len(escolhidos)} selecionado(s)", type="primary",
                     disabled=not escolhidos, width="stretch"):
            for vid in escolhidos:
                db.update(vid, status=db.STATUS_FILA)
            st.rerun()
        if b2.button(f"🗑️ Descartar {len(escolhidos)} selecionado(s)",
                     disabled=not escolhidos, width="stretch"):
            for vid in escolhidos:
                db.update(vid, status=db.STATUS_DESCARTADO)
            st.rerun()

# ------------------------------------------------------- Explicativo 3D
with tabs[1]:
    explicativo_ui.tab()

# ---------------------------------------------------------------- Produção
with tabs[2]:

    @st.fragment(run_every=10)
    def _fila():
        itens = db.list_by_status(db.STATUS_PRODUZINDO, db.STATUS_FILA, db.STATUS_ERRO, order="atualizado_em")
        if not itens:
            st.info("Nada em produção. Escolha temas na Pauta.")
            return
        for item in itens:
            with st.container(border=True):
                col_s, col_t, col_b = st.columns([2, 8, 2], vertical_alignment="center")
                col_s.write(db.STATUS_LABELS[item["status"]])
                exp = explicativo.is_explicativo(item)
                col_t.markdown(("🎞️ **Longo** · " if publisher.is_long(item) else "")
                               + ("🧊 **Explicativo 3D** · " if exp else "")
                               + f"**{item['tema']}**  \n"
                               + (f"🎬 *{item['anime']}* · " if item['anime'] else "")
                               + f"desde {_when(item['atualizado_em'])}")
                if exp and item["status"] == db.STATUS_PRODUZINDO:
                    col_t.caption("⚙️ " + explicativo_ui.progresso(item))
                    _prev = explicativo_ui.previa(item)
                    if _prev:
                        with col_t.expander("Ver cenas já renderizadas"):
                            st.image(_prev)
                if item["erro"]:
                    col_t.caption(f"Último erro: {item['erro'][:300]}")
                if item["status"] == db.STATUS_ERRO:
                    if col_b.button("🔁 Tentar de novo", key=f"retry_{item['id']}"):
                        db.update(item["id"], status=db.STATUS_FILA, tentativas=0)
                        st.rerun()
                elif item["status"] == db.STATUS_FILA:
                    if col_b.button("✖️ Tirar da fila", key=f"unq_{item['id']}"):
                        db.update(item["id"], status=db.STATUS_IDEIA)
                        st.rerun()
        st.caption("Cada short leva uns 5 minutos; um vídeo longo, de 30 min a 1 h; um explicativo 3D, "
                   "de 40 min a 1 h na GPU (bem mais se a GPU estiver ocupada). "
                   "Esta lista se atualiza sozinha.")

    _fila()

def _capa(video: str) -> str:
    """Quadro do vídeo (aos 3 s) salvo ao lado dele, para a lista de revisão."""
    capa = os.path.splitext(video)[0] + "-capa.jpg"
    ok = os.path.isfile(capa) and os.path.getsize(capa) > 0
    if not ok or os.path.getmtime(capa) < os.path.getmtime(video):
        import subprocess
        tmp = f"{capa}.{os.getpid()}.jpg"  # escreve à parte: duas abas abertas não corrompem a capa
        try:
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", "3", "-i", video,
                            "-frames:v", "1", "-vf", "scale=360:-2", tmp], timeout=60)
            if os.path.isfile(tmp) and os.path.getsize(tmp) > 0:
                os.replace(tmp, capa)
        except Exception:
            pass
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
    return capa if os.path.isfile(capa) and os.path.getsize(capa) > 0 else ""


# ----------------------------------------------------------------- Revisão
with tabs[3]:
    itens = db.list_by_status(db.STATUS_REVISAO, order="atualizado_em")
    if not itens:
        st.info("Nada para revisar agora.")
    for item in itens:
        longo = publisher.is_long(item)
        extra_i = item.get("extra") or {}
        with st.container(border=True):
            col_v, col_info = st.columns([3, 2] if longo else [1, 2])
            if longo and extra_i.get("miniatura") and os.path.isfile(extra_i["miniatura"]):
                col_v.image(extra_i["miniatura"], caption="Miniatura")
            if os.path.isfile(item["video_path"]):
                # Só o vídeo aberto vai para o navegador: com 10+ vídeos de 20-30 MB
                # carregados juntos a página travava.
                if st.session_state.get("rev_aberto") == item["id"]:
                    col_v.video(item["video_path"])
                else:
                    capa = _capa(item["video_path"])
                    if capa:
                        col_v.image(capa)
                    if col_v.button("▶️ Assistir", key=f"ver_{item['id']}", use_container_width=True):
                        st.session_state["rev_aberto"] = item["id"]
                        st.rerun()
            else:
                col_v.error("Arquivo do vídeo não encontrado.")
            with col_info:
                st.markdown(f"#### {item['tema']}")
                st.caption(("🧊 Explicativo 3D" if explicativo.is_explicativo(item) else f"🎬 {item['anime']}")
                           + f" · pronto em {_when(item['atualizado_em'])}"
                           + (f" · 🎞️ vídeo longo, {extra_i.get('duracao', 0) / 60:.1f} min" if longo else ""))
                if longo:
                    cen = extra_i.get("cenas") or {}
                    st.caption(f"Cenas: {cen.get('trechos', 0)} trechos de episódio, {cen.get('imagens', 0)} imagens.")
                    faltam = cen.get("episodios_citados_sem_video") or []
                    if faltam:
                        st.info("Episódios citados que não estão na biblioteca (viraram imagem): "
                                + ", ".join(map(str, faltam[:30])))
                if (item.get("extra") or {}).get("voz_reserva"):
                    st.warning("Feito com a voz reserva (cota do Gemini acabou).")
                _render_equipe((item.get("extra") or {}).get("equipe") or {})
                titulo = st.text_input("Título", item["titulo"], key=f"tit_{item['id']}", max_chars=100) or ""
                descricao = st.text_area("Descrição", item["descricao"], key=f"desc_{item['id']}",
                                         height=260 if longo else 90) or ""
                tags = st.text_input("Hashtags (separadas por espaço)", " ".join(item["tags"]),
                                     key=f"tags_{item['id']}") or ""
                coment = st.text_area(
                    "💬 Comentário da Shion (postado sozinho quando o vídeo sair)",
                    comentario.texto(item), key=f"com_{item['id']}", height=90,
                    help="Vai no YouTube e no Instagram assim que publicar. Deixe vazio para não comentar. "
                         "As APIs não fixam comentário: fixe com 1 toque no app, se quiser.") or ""
                _ar = (item.get("extra") or {}).get("auto_revisao")
                if _ar:
                    st.caption(f"🤖 Auto-revisão: nota {_ar.get('nota')} (mínimo {_ar.get('minimo')}) - "
                               f"{_ar.get('motivo') or 'sem comentário'}"
                               + (f" · defeitos: {', '.join(_ar['defeitos'])}" if _ar.get("defeitos") else ""))
                with st.expander("Roteiro narrado"):
                    st.write(item["roteiro"])
                b1, b2, b3 = st.columns(3)
                if b1.button("✅ Aprovar e agendar", key=f"ok_{item['id']}", type="primary",
                             width="stretch",
                             help="Entra no próximo horário livre: " + _slot_label(
                                 publisher.next_free_long_slot() if longo else publisher.next_free_slot())):
                    db.update(item["id"], status=db.STATUS_APROVADO, titulo=titulo.strip(),
                              descricao=descricao.strip(),
                              extra={**(item.get("extra") or {}), "comentario": coment.strip()},
                              tags=[t.lstrip("#") for t in tags.split() if t.strip("#")])
                    st.toast("Aprovado! O produtor agenda em instantes.")
                    st.rerun()
                if b2.button("🔁 Refazer", key=f"redo_{item['id']}", width="stretch",
                             help="Explicativo 3D: refaz voz e cenas com o mesmo roteiro (para mudar o "
                                  "roteiro, use ✏️ na aba 🧊). Outros: novo roteiro e outra ordem de imagens."
                             if explicativo.is_explicativo(item) else
                             "Gera de novo com outro roteiro e outra ordem de imagens."):
                    if explicativo.is_explicativo(item):
                        explicativo.limpar(item)
                    db.update(item["id"], status=db.STATUS_FILA, tentativas=0)
                    st.rerun()
                if b3.button("🗑️ Descartar", key=f"del_{item['id']}", width="stretch"):
                    db.update(item["id"], status=db.STATUS_DESCARTADO)
                    st.rerun()

# ------------------------------------------------------------------ Agenda
with tabs[4]:
    aguardando = db.list_by_status(db.STATUS_APROVADO, order="atualizado_em")
    for item in aguardando:
        err = (item.get("extra") or {}).get("erro_agendamento")
        with st.container(border=True):
            st.markdown(f"⏳ **{item['titulo']}** — aguardando o produtor agendar")
            if err:
                st.caption(f"Última tentativa falhou: {err}")

    agendados = db.list_by_status(db.STATUS_AGENDADO, order="agendado_para")
    if not agendados and not aguardando:
        st.info("Nada agendado. Aprove vídeos na aba Revisão.")
    dia_atual = ""
    for item in agendados:
        dia = item["agendado_para"][:10]
        if dia != dia_atual:
            dia_atual = dia
            st.subheader(_slot_label(item["agendado_para"]).rsplit(" às", 1)[0])
        with st.container(border=True):
            col_t, col_now, col_h, col_b = st.columns([5, 2, 2, 2], vertical_alignment="center")
            if item.get("job_id"):
                with col_now.popover("🚀 Lançar agora", width="stretch"):
                    st.write("Publicar **agora** no " + " e ".join(publisher.platforms()) + "?")
                    if st.button("Sim, publicar agora", key=f"now_{item['id']}", type="primary"):
                        with st.spinner("Enviando..."):
                            try:
                                publisher.publish_now(item)
                                st.toast("Enviado! Aparece em Publicados em alguns minutos.")
                                time.sleep(0.5)
                                st.rerun()
                            except Exception as exc:
                                st.error(str(exc))
            else:
                col_now.caption("🚀 Enviando...")
            col_t.markdown(f"🕒 **{item['agendado_para'][11:16]}** · {item['titulo']}  \n🎬 *{item['anime']}*")
            _estado = (item.get("extra") or {}).get("direto") or {}
            if _estado:
                _icones = {"agendado": "🕒", "pendente": "⏳", "publicado": "✅", "erro": "❌"}
                col_t.caption(" · ".join(
                    f"{_icones.get(v.get('estado'), '•')} {p}"
                    + (f" (tentativa falhou: {v['erro'][:120]})" if v.get("erro") and v.get("estado") != "publicado" else "")
                    for p, v in _estado.items()))
            if (item.get("extra") or {}).get("lancar_agora"):
                col_t.caption("🚀 Publicando agora...")
            with col_h.popover("✏️ Mudar horário", width="stretch"):
                atual = datetime.fromisoformat(item["agendado_para"])
                d = st.date_input("Dia", atual.date(), min_value=min(date.today(), atual.date()), key=f"d_{item['id']}")
                h = st.time_input("Hora", atual.time(), step=timedelta(minutes=15), key=f"h_{item['id']}")
                if st.button("Salvar", key=f"save_{item['id']}"):
                    novo = datetime.combine(d, h).strftime("%Y-%m-%dT%H:%M:00")
                    try:
                        publisher.reschedule(item, novo)
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))
            if col_b.button("↩️ Cancelar", key=f"cancel_{item['id']}", width="stretch",
                            help="Tira da agenda (apaga o vídeo agendado no YouTube) e volta para Revisão. "
                                 "Para não publicar, cancele e depois descarte."):
                try:
                    publisher.cancel(item)
                    db.update(item["id"], status=db.STATUS_REVISAO)
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))

    publicados = db.list_by_status(db.STATUS_PUBLICADO, order="agendado_para DESC")[:10]
    if publicados:
        st.divider()
        st.subheader("🚀 Publicados recentemente")
        for item in publicados:
            links = (item.get("extra") or {}).get("links") or {}
            st.markdown(
                f"**{item['titulo']}** · {_slot_label(item['agendado_para'])} · "
                + " · ".join(f"[{p}]({u})" for p, u in links.items() if u)
            )

# -------------------------------------------------------------- Resultados
with tabs[5]:

    @st.cache_data(ttl=900, show_spinner="Buscando métricas nas plataformas...")
    def _analytics():
        return publisher.account_analytics()

    col_r, _ = st.columns([1, 4])
    if col_r.button("🔄 Atualizar agora"):
        _analytics.clear()
        with st.spinner("Atualizando métricas dos vídeos..."):
            publisher.sync_published()
            publisher.refresh_post_metrics()
    try:
        data = _analytics()
    except Exception as exc:
        data = {}
        st.error(f"Não deu para buscar as métricas da conta: {exc}")

    nomes = {"youtube": "▶️ YouTube", "instagram": "📸 Instagram"}
    series = {}
    for plat, info in data.items():
        if not isinstance(info, dict):
            continue
        st.markdown(f"#### {nomes.get(plat, plat)}")
        c = st.columns(5)
        c[0].metric("Seguidores", _fmt_int(info.get("followers")))
        c[1].metric("Visualizações" if "views" in info else "Impressões",
                    _fmt_int(info.get("views", info.get("impressions"))))
        c[2].metric("Alcance", _fmt_int(info.get("reach")))
        c[3].metric("Curtidas", _fmt_int(info.get("likes")))
        c[4].metric("Comentários", _fmt_int(info.get("comments")))
        if info.get("stale"):
            st.caption(f"⚠️ Dados atrasados: {info.get('stale_reason') or 'a plataforma ainda não atualizou'}")
        ts = info.get("reach_timeseries") or []
        if ts:
            series[nomes.get(plat, plat)] = {p["date"]: p["value"] for p in ts}
    if series:
        st.markdown("#### Alcance por dia (últimos 30 dias)")
        st.line_chart(pd.DataFrame(series).fillna(0))

    publicados = [i for i in db.list_by_status(db.STATUS_PUBLICADO) if (i.get("extra") or {}).get("metricas")]
    st.markdown("#### Vídeos do Estúdio")
    if not publicados:
        st.info("As métricas por vídeo aparecem aqui depois que os vídeos agendados forem publicados.")
    else:
        linhas = []
        for i in publicados:
            m = i["extra"]["metricas"]
            linhas.append({
                "Vídeo": i["titulo"],
                "Anime": i["anime"],
                "Formato": i["formato"],
                "Publicado": _slot_label(i["agendado_para"]),
                "Views total": publisher.total_views(i),
                "YouTube views": (m.get("youtube") or {}).get("views", 0),
                "Instagram views": (m.get("instagram") or {}).get("views", 0),
                "% assistido (YT)": (m.get("youtube") or {}).get("retencao"),
                "Seg. médios (YT)": (m.get("youtube") or {}).get("seg_medios"),
                "Inscritos ganhos": (m.get("youtube") or {}).get("inscritos"),
                "% assistido (IG)": (m.get("instagram") or {}).get("retencao"),
                "Seg. médios (IG)": (m.get("instagram") or {}).get("seg_medios"),
                "Curtidas": sum((v.get("likes") or 0) for v in m.values()),
                "Comentários": sum((v.get("comments") or 0) for v in m.values()),
            })
        df = pd.DataFrame(linhas).sort_values("Views total", ascending=False)
        st.dataframe(df, hide_index=True, width="stretch", column_config={
            "% assistido (YT)": st.column_config.ProgressColumn(
                "% assistido (YT)", help="Quanto do vídeo as pessoas assistem em média (YouTube Analytics). "
                "Acima de 80% o YouTube mostra o Short para mais gente.", format="%.0f%%", min_value=0, max_value=100),
            "Seg. médios (YT)": st.column_config.NumberColumn("Seg. médios (YT)", format="%d s"),
            "% assistido (IG)": st.column_config.ProgressColumn(
                "% assistido (IG)", help="Tempo médio assistido no Instagram ÷ duração do Reel.",
                format="%.0f%%", min_value=0, max_value=100),
            "Seg. médios (IG)": st.column_config.NumberColumn("Seg. médios (IG)", format="%.1f s"),
        })
        st.caption("Retenção do YouTube (YouTube Analytics) chega 2 a 3 dias depois da publicação; a do "
                   "Instagram sai na hora (tempo médio assistido ÷ duração do Reel). Vazio = ainda não chegou.")
        ret = df.dropna(subset=["% assistido (YT)"])
        if len(ret) >= 2:
            st.markdown("**% assistido por vídeo (YouTube)**")
            st.bar_chart(ret.set_index("Vídeo")["% assistido (YT)"].sort_values(ascending=False))
        c1, c2 = st.columns(2)
        c1.markdown("**Média de views por formato**")
        c1.bar_chart(df.groupby("Formato")["Views total"].mean().sort_values(ascending=False))
        c2.markdown("**Média de views por anime**")
        c2.bar_chart(df.groupby("Anime")["Views total"].mean().sort_values(ascending=False))

# -------------------------------------------------------- Piloto automático
with tabs[6]:
    cfg = autopilot.load()
    st.markdown(
        "Todo dia, no horário escolhido, o Estúdio gera a pauta sozinho (animes em alta + "
        "o que deu certo no canal) e já manda os melhores temas para a produção. "
        "**Auto-revisão:** a LLM local dá nota a cada Short pronto; nota boa aprova e publica sozinho, "
        "o resto espera a sua revisão na aba Revisão."
    )
    with st.form("autopilot_form"):
        ativo = st.toggle("Piloto automático ligado", cfg["ativo"])
        c1, c2 = st.columns(2)
        hora = c1.time_input("Horário da pauta diária",
                             datetime.strptime(cfg["hora"], "%H:%M").time(), step=timedelta(minutes=30))
        quantidade = c2.number_input("Vídeos por dia", 1, 6, int(cfg["quantidade"]))
        foco = st.text_input("Foco fixo (opcional)", cfg["foco"], placeholder="Ex.: só shounen, evitar romance")
        st.markdown("**Horários de publicação**")
        horarios = st.text_input("Horários (separados por vírgula)", ", ".join(publisher.slots()))
        ar_on = st.toggle("Auto-revisão: publicar sozinho se a nota for boa", bool(cfg.get("auto_revisao", True)))
        ar_nota = st.slider("Nota mínima (0 a 10)", 5.0, 10.0, float(cfg.get("auto_revisao_nota", 8.0)), 0.5)
        if st.form_submit_button("💾 Salvar", type="primary"):
            settings.save({"auto_revisao": ar_on, "auto_revisao_nota": float(ar_nota)})
            autopilot.save({"ativo": ativo, "hora": hora.strftime("%H:%M"),
                            "quantidade": int(quantidade), "foco": foco.strip(),
                            "horarios": [h.strip() for h in horarios.split(",") if h.strip()]})
            st.success("Salvo.")
            st.rerun()
    if cfg.get("ultima_execucao"):
        st.caption(f"Última pauta automática: {cfg['ultima_execucao']}")
    st.caption(
        "Limite: a voz do Gemini faz 10 narrações por dia; acima disso os vídeos saem com a voz reserva."
    )

    st.divider()
    st.markdown("**🎞️ Vídeo longo semanal (horizontal, ~10 min, só YouTube)**")
    dias = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]
    with st.form("longo_form"):
        l_ativo = st.toggle("Gerar 1 vídeo longo por semana", bool(cfg.get("longo_ativo", True)),
                            help="Precisa do piloto automático ligado. Você revisa antes, como os shorts.")
        c1, c2, c3 = st.columns(3)
        l_pauta = c1.selectbox("Dia de produzir", dias, int(cfg.get("longo_dia_pauta", 3)) % 7)
        l_dia = c2.selectbox("Dia de publicar", dias, int(cfg.get("longo_dia", 5)) % 7)
        l_hora = c3.time_input("Horário de publicar",
                               datetime.strptime(cfg.get("longo_hora", "15:00"), "%H:%M").time(),
                               step=timedelta(minutes=30))
        if st.form_submit_button("💾 Salvar vídeo longo"):
            settings.save({"longo_ativo": l_ativo, "longo_dia_pauta": dias.index(l_pauta),
                           "longo_dia": dias.index(l_dia), "longo_hora": l_hora.strftime("%H:%M")})
            st.success("Salvo.")
            st.rerun()

    st.divider()
    st.markdown("**🎞️ Animação das cenas com IA local (ComfyUI)**")
    st.caption(
        "Transforma as imagens escolhidas em clipes com movimento de verdade (Wan 2.1 na sua placa). "
        "O personagem continua o mesmo da imagem. Anima o gancho e as cenas mais longas; o resto fica "
        "com o movimento de câmera. Cada cena leva ~3 min, então 6 cenas somam ~18 min por vídeo."
    )
    online = comfyui_local.is_enabled()
    atual = int(config.app.get("comfyui_animate_scenes", 0) or 0)
    opcoes = {"Desligado": 0, "3 cenas": 3, "6 cenas (recomendado)": 6, "10 cenas": 10, "Todas": -1}
    nomes = list(opcoes)
    idx = next((i for i, n in enumerate(nomes) if opcoes[n] == atual), 0)
    escolha = st.radio("Cenas animadas por vídeo", nomes, index=idx, horizontal=True, key="anim_cenas")
    if opcoes[escolha] != atual and st.button("💾 Salvar animação"):
        config.app["comfyui_animate_scenes"] = opcoes[escolha]
        config.save_config()
        st.success("Salvo. Vale para os próximos vídeos e para os re-renders.")
        st.rerun()
    if atual and not online:
        st.warning("O ComfyUI não está respondendo: os vídeos saem sem animação até ele voltar.")

# ------------------------------------------------------------------- Contas
with tabs[7]:
    contas = direct.load_accounts()
    destinos = {"direto": "Direto: APIs do YouTube e do Instagram (grátis)",
                "upload_post": "Upload-Post (limite de 10 envios/mês no plano grátis)"}
    atual = publisher.destino()
    novo = st.radio("Publicar por", list(destinos), format_func=destinos.get,
                    index=list(destinos).index(atual), horizontal=True)
    plats = st.multiselect("Plataformas", ["youtube", "instagram"], publisher.platforms())
    if (novo, plats) != (atual, publisher.platforms()) and st.button("💾 Salvar destino"):
        settings.save({"destino": novo, "plataformas": plats})
        st.rerun()

    st.divider()
    yt = contas["youtube"]
    st.markdown("### ▶️ YouTube")
    if direct.youtube_ready():
        st.success(f"Conectado ao canal **{(yt.get('canal') or {}).get('titulo', '?')}**")
    with st.expander("Conectar / reconectar o YouTube", expanded=not direct.youtube_ready()):
        st.markdown(
            "1. Em [console.cloud.google.com](https://console.cloud.google.com/) crie um projeto e ative a "
            "**YouTube Data API v3**.\n"
            "2. Em *Google Auth Platform* configure a tela de consentimento (tipo **Externo**), adicione o seu "
            "e-mail como usuário de teste e depois clique em **Publicar app** (em modo Teste o login expira "
            "a cada 7 dias).\n"
            "3. Em *Clientes* crie um **ID do cliente OAuth** do tipo **App para computador** e cole abaixo.\n"
            "4. Clique em *Abrir login do Google*. Ao final o navegador vai para `localhost:8501` e conecta "
            "sozinho. Se você estiver usando a WebUI de outro computador, a página vai dar erro: copie a "
            "URL inteira da barra de endereço e cole no campo abaixo.\n\n"
            "⚠️ Até o Google aprovar a [auditoria da API](https://support.google.com/youtube/contact/yt_api_form), "
            "vídeos enviados por projetos novos ficam **privados**. Peça a auditoria; enquanto isso, "
            "torne público no YouTube Studio."
        )
        c1, c2 = st.columns(2)
        cid = c1.text_input("ID do cliente", yt.get("client_id", ""))
        csec = c2.text_input("Chave secreta do cliente", yt.get("client_secret", ""), type="password")
        if cid and csec:
            st.link_button("🔑 Abrir login do Google", direct.youtube_auth_url(cid, csec), type="primary")
        colado = st.text_input("URL de retorno (só se a conexão automática não funcionar)",
                               placeholder="http://localhost:8501/?state=estudio-youtube&code=...")
        if colado and st.button("Conectar com a URL colada"):
            try:
                canal = direct.youtube_finish_auth(colado)
                st.success(f"Conectado: {canal.get('titulo')}")
                st.rerun()
            except Exception as exc:
                st.error(str(exc))

    st.divider()
    ig = contas["instagram"]
    st.markdown("### 📸 Instagram")
    if direct.instagram_ready():
        dias = int((float(ig.get("expires_at") or 0) - time.time()) // 86400)
        st.success(f"Conectado como **@{ig.get('username', '?')}** · token renova sozinho (vence em {dias} dias)")
    with st.expander("Conectar / reconectar o Instagram", expanded=not direct.instagram_ready()):
        st.markdown(
            "1. A conta do Instagram precisa ser **Profissional** (Criador ou Empresa) e estar **ligada a uma "
            "Página do Facebook**.\n"
            "2. Abra o [Explorador da Graph API](https://developers.facebook.com/tools/explorer/), escolha o app "
            "**MMP2**, marque `pages_show_list`, `pages_read_engagement`, `business_management`, `instagram_basic`, "
            "`instagram_content_publish`, `instagram_manage_comments` e `instagram_manage_insights` e clique em "
            "**Generate Access Token** (autorize a Página e o Instagram).\n"
            "3. Leve o token ao [Depurador de token](https://developers.facebook.com/tools/debug/accesstoken/) e "
            "clique em **Estender token de acesso**.\n"
            "4. Cole aqui o token estendido (começa com `EAA`). O Estúdio guarda o token da Página, que não vence. "
            "(Apps antigos com login do Instagram: o token começa com `IGAA` e também funciona.)"
        )
        token = st.text_input("Token de acesso do Instagram", type="password")
        if token and st.button("Conectar Instagram", type="primary"):
            try:
                me = direct.instagram_connect(token)
                st.success(f"Conectado como @{me.get('username')}")
                st.rerun()
            except Exception as exc:
                st.error(str(exc))
    st.caption("As chaves ficam em storage/estudio/contas.json (fora do git, só leitura do dono).")

# --------------------------------------------------------------- Episódios
with tabs[8]:
    st.markdown(
        "Os vídeos longos usam **trechos curtos dos seus episódios** (sem o áudio original). "
        "Coloque os arquivos numa pasta por anime:"
    )
    st.code(os.path.join("storage", "episodios", "<nome do anime>", "Black Clover - 020.mkv"), language=None)
    st.caption(
        f"Pasta no PC: `{os.path.abspath(episodes.root()).replace('/MoneyPrinterTurbo', '<projeto>')}`. "
        "O número do episódio vem do nome do arquivo (\"- 020\", \"S01E20\", \"ep20\"). "
        "Para achar o momento certo cada episódio precisa de legenda: arquivo .srt/.ass com o mesmo nome, "
        "legenda embutida no .mkv ou, sem nenhuma, transcrição automática (alguns minutos por episódio, só na 1ª vez). "
        "Episódios que faltarem viram imagens da wiki."
    )
    st.warning(
        "Direitos autorais: trechos de episódio podem receber reivindicação do Content ID "
        "(a receita do vídeo vai para a distribuidora) ou, em casos graves, strike. "
        "O Estúdio usa trechos curtos, sem áudio original e com narração por cima, o que reduz o risco, mas não zera."
    )
    lib = episodes.library()
    if not lib:
        st.info("Nenhum episódio ainda. Crie a pasta do anime e coloque os arquivos lá.")
    for nome, info in lib.items():
        eps = info["episodios"]
        with st.expander(f"🎬 {nome} — {len(eps)} episódio(s)", expanded=len(lib) == 1):
            if not eps:
                st.caption("Nenhum arquivo de vídeo reconhecido nesta pasta.")
                continue
            linhas = []
            for n, path in list(eps.items())[:200]:
                try:
                    leg = episodes.subtitle_status(path)
                except Exception:
                    leg = "?"
                linhas.append({"Episódio": n, "Arquivo": os.path.basename(path),
                               "Legenda": {"pronta": "✅ pronta", "arquivo": "✅ arquivo", "embutida": "✅ embutida",
                                           "whisper": "⏳ vai transcrever"}.get(leg, leg)})
            st.dataframe(pd.DataFrame(linhas), hide_index=True, width="stretch")


with tabs[9]:
    from app.estudio import respostas

    st.caption("A Shion escreve uma resposta para cada comentário novo do público (YouTube e Instagram). "
               "Confira, ajuste se quiser e envie. O Estúdio procura comentários novos a cada 30 minutos.")
    c1, c2 = st.columns([1, 3])
    if c1.button("🔄 Procurar comentários agora"):
        with st.spinner("Lendo comentários e escrevendo respostas..."):
            n = respostas.buscar()
        st.success(f"{n} comentário(s) novo(s).")
    if respostas.automatico():
        c2.info("Modo automático ligado (estudio_respostas_auto): as respostas saem sem aprovação.")
    fila_resp = respostas.pendentes()
    if not fila_resp:
        st.info("Nenhum comentário esperando resposta. 💜")
    else:
        if st.button(f"✅ Enviar todas ({len(fila_resp)})", type="primary"):
            for chave, d in fila_resp:
                if d.get("resposta"):
                    respostas.enviar(chave)
            st.rerun()
    for chave, d in fila_resp:
        it = db.get(d["item"]) if d.get("item") else None
        icone = "▶️ YouTube" if d["plat"] == "youtube" else "📸 Instagram"
        with st.container(border=True):
            st.markdown(f"**{icone}** · {(it or {}).get('titulo') or 'vídeo do canal'}")
            if d.get("contexto"):
                st.caption(f"Em resposta a: {d['contexto'][:200]}")
            st.markdown(f"**@{d['autor'].lstrip('@')}**: {d['texto']}")
            txt = st.text_area("Resposta da Shion", d.get("resposta", ""), key=f"resp_{chave}", height=80)
            if d.get("estado") == "erro":
                st.error(f"Falhou da última vez: {d.get('erro')}")
            b1, b2, _ = st.columns([1, 1, 4])
            if b1.button("Responder", key=f"env_{chave}", type="primary"):
                r = respostas.enviar(chave, txt)
                (st.success if r["estado"] == "enviada" else st.error)(
                    "Respondido!" if r["estado"] == "enviada" else r.get("erro"))
                st.rerun()
            if b2.button("Ignorar", key=f"ign_{chave}"):
                respostas.ignorar(chave)
                st.rerun()
    enviadas = [d for d in respostas.carregar().values() if d["estado"] == "enviada"]
    if enviadas:
        with st.expander(f"Já respondidos ({len(enviadas)})"):
            for d in sorted(enviadas, key=lambda d: -d.get("enviada_em", 0))[:30]:
                st.markdown(f"**@{d['autor'].lstrip('@')}**: {d['texto']}  \n💜 **Shion**: {d['resposta']}")


with tabs[10]:
    import os as _os

    from app.estudio import tiktok

    st.caption("O TikTok só libera postagem automática depois de aprovar o app, então aqui fica tudo pronto: "
               "baixe o vídeo, copie a legenda, poste no TikTok e marque como postado. "
               "Dica: poste no mesmo horário do YouTube (12h ou 19h).")
    itens_tt = tiktok.para_postar()
    faltam = [i for i in itens_tt if not (i.get("extra") or {}).get("tiktok")]
    st.markdown(f"**{len(faltam)} vídeo(s) ainda não postados no TikTok.**")
    for it in itens_tt[:30]:
        feito = bool((it.get("extra") or {}).get("tiktok"))
        with st.expander(("✅ " if feito else "📱 ") + (it.get("titulo") or it["tema"]), expanded=False):
            if _os.path.isfile(it["video_path"]):
                with open(it["video_path"], "rb") as fh:
                    st.download_button("⬇️ Baixar vídeo", fh.read(), file_name=f"neshion-{it['id']}.mp4",
                                       mime="video/mp4", key=f"tt_dl_{it['id']}")
            else:
                st.warning("Arquivo do vídeo não existe mais.")
            st.code(tiktok.legenda(it), language=None)
            if feito:
                if st.button("Desmarcar", key=f"tt_un_{it['id']}"):
                    tiktok.marcar(it["id"], False)
                    st.rerun()
            elif st.button("Marquei como postado", key=f"tt_ok_{it['id']}", type="primary"):
                tiktok.marcar(it["id"])
                st.rerun()

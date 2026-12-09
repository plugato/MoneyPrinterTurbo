"""🎬 Estúdio: pauta → produção automática → revisão.

A produção roda no container `estudio-worker`; esta página só lê e grava no
banco do Estúdio (app/estudio/db.py).
"""

import os
import time
from datetime import datetime

import streamlit as st

from app.estudio import db
from app.services import topic_ideas

st.set_page_config(page_title="Estúdio", page_icon="🎬", layout="wide")

st.title("🎬 Estúdio")
st.caption("Escolha os temas, o resto é automático. Você só revisa antes de publicar.")


def _when(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%d/%m %H:%M")


def _worker_alive() -> bool:
    """O worker grava um batimento a cada volta do loop."""
    try:
        return time.time() - os.path.getmtime(db.db_path() + ".heartbeat") < 90
    except OSError:
        return False


counts = db.counts()
c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("💡 Ideias", counts.get(db.STATUS_IDEIA, 0))
c2.metric("⏳ Na fila", counts.get(db.STATUS_FILA, 0) + counts.get(db.STATUS_PRODUZINDO, 0))
c3.metric("👀 Para revisar", counts.get(db.STATUS_REVISAO, 0))
c4.metric("✅ Aprovados", counts.get(db.STATUS_APROVADO, 0))
c5.metric("❌ Erros", counts.get(db.STATUS_ERRO, 0))
if not _worker_alive():
    st.warning(
        "O produtor de vídeos (container `estudio-worker`) não está respondendo. "
        "A fila só anda com ele ligado."
    )

tab_pauta, tab_fila, tab_revisao, tab_aprovados = st.tabs(
    ["💡 Pauta", "⏳ Produção", "👀 Revisão", "✅ Aprovados"]
)

# --------------------------------------------------------------------- Pauta
with tab_pauta:
    with st.form("pauta_form"):
        col_a, col_b, col_c = st.columns([2, 2, 1])
        anime = col_a.text_input("Anime específico (opcional)", placeholder="Vazio = em alta agora")
        foco = col_b.text_input("Foco (opcional)", placeholder="Ex.: teorias, vilões")
        qtd = col_c.number_input("Quantas", 3, 15, 10)
        gerar = st.form_submit_button("✨ Gerar pauta", type="primary", use_container_width=True)
    if gerar:
        with st.spinner("Buscando o que está em alta e pensando nos temas (≈20 s)..."):
            try:
                ideas, _ = topic_ideas.generate_ideas(
                    count=int(qtd), language="pt-BR", focus=foco, anime=anime
                )
                db.add_ideas(ideas)
                st.success(f"{len(ideas)} ideias novas na pauta.")
            except Exception as exc:
                st.error(f"Não deu para gerar a pauta: {exc}")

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
                    f"**{item['tema']}**  \n"
                    f"🎬 *{item['anime']}* · {item['formato']} · 🪝 \"{item['gancho']}\"  \n"
                    f"<small>{item['por_que']}</small>",
                    unsafe_allow_html=True,
                )
        b1, b2 = st.columns(2)
        if b1.button(
            f"▶️ Produzir {len(escolhidos)} selecionado(s)",
            type="primary",
            disabled=not escolhidos,
            use_container_width=True,
        ):
            for vid in escolhidos:
                db.update(vid, status=db.STATUS_FILA)
            st.rerun()
        if b2.button(
            f"🗑️ Descartar {len(escolhidos)} selecionado(s)",
            disabled=not escolhidos,
            use_container_width=True,
        ):
            for vid in escolhidos:
                db.update(vid, status=db.STATUS_DESCARTADO)
            st.rerun()

# ---------------------------------------------------------------- Produção
with tab_fila:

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
                col_t.markdown(f"**{item['tema']}**  \n🎬 *{item['anime']}* · desde {_when(item['atualizado_em'])}")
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
        st.caption("Cada vídeo leva uns 5 minutos. Esta lista se atualiza sozinha.")

    _fila()

# ----------------------------------------------------------------- Revisão
with tab_revisao:
    itens = db.list_by_status(db.STATUS_REVISAO, order="atualizado_em")
    if not itens:
        st.info("Nada para revisar agora.")
    for item in itens:
        with st.container(border=True):
            col_v, col_info = st.columns([1, 2])
            if os.path.isfile(item["video_path"]):
                col_v.video(item["video_path"])
            else:
                col_v.error("Arquivo do vídeo não encontrado.")
            with col_info:
                st.markdown(f"#### {item['tema']}")
                st.caption(f"🎬 {item['anime']} · pronto em {_when(item['atualizado_em'])}")
                if (item.get("extra") or {}).get("voz_reserva"):
                    st.warning("Feito com a voz reserva (cota do Gemini acabou).")
                titulo = st.text_input("Título", item["titulo"], key=f"tit_{item['id']}", max_chars=100)
                descricao = st.text_area("Descrição", item["descricao"], key=f"desc_{item['id']}", height=90)
                tags = st.text_input(
                    "Hashtags (separadas por espaço)",
                    " ".join(item["tags"]),
                    key=f"tags_{item['id']}",
                )
                with st.expander("Roteiro narrado"):
                    st.write(item["roteiro"])
                b1, b2, b3 = st.columns(3)
                if b1.button("✅ Aprovar", key=f"ok_{item['id']}", type="primary", use_container_width=True):
                    db.update(
                        item["id"],
                        status=db.STATUS_APROVADO,
                        titulo=titulo.strip(),
                        descricao=descricao.strip(),
                        tags=[t.lstrip("#") for t in tags.split() if t.strip("#")],
                    )
                    st.rerun()
                if b2.button("🔁 Refazer", key=f"redo_{item['id']}", use_container_width=True,
                             help="Gera de novo com outro roteiro e outra ordem de imagens."):
                    db.update(item["id"], status=db.STATUS_FILA, tentativas=0)
                    st.rerun()
                if b3.button("🗑️ Descartar", key=f"del_{item['id']}", use_container_width=True):
                    db.update(item["id"], status=db.STATUS_DESCARTADO)
                    st.rerun()

# --------------------------------------------------------------- Aprovados
with tab_aprovados:
    itens = db.list_by_status(db.STATUS_APROVADO, order="atualizado_em")
    if not itens:
        st.info("Nenhum vídeo aprovado esperando agendamento.")
    else:
        st.caption("O agendamento automático (12h e 19h, YouTube + Instagram) chega na próxima fase.")
    for item in itens:
        with st.container(border=True):
            st.markdown(f"**{item['titulo']}**  \n🎬 *{item['anime']}* · {' '.join('#' + t for t in item['tags'])}")

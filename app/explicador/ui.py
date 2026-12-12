"""Aba 🧊 Explicativo 3D da página do Estúdio (Streamlit).

Você define tudo: tema (ou sugestões de qualquer assunto), notas de pesquisa,
LLM, voz, qualidade e música; gera o roteiro, edita cada fala e cada cena 3D,
e manda para a fila do Estúdio. Depois o vídeo segue o fluxo normal
(Produção → Revisão → Agenda).
"""

import glob
import os
import time

import pandas as pd
import streamlit as st

from app.config import config
from app.estudio import db
from app.explicador import estudio, roteirista

VERDE, VERMELHO = [0.15, 0.75, 0.2], [0.9, 0.06, 0.04]
OBJETOS = ["cacos", "seixos", "caixas"]
CATALOGO_IMG = os.path.join(estudio.BASE, "catalogo")
LLMS = {"Local (Ollama, grátis)": "local", "Principal do projeto (Opus)": "principal"}
QUALIDADES = {"Final (Cycles, ~40 min na GPU)": "final", "Rápida (prévia, ~8 min)": "rapida"}


def _vozes() -> list[str]:
    from app.services import voice
    out = [""]
    try:
        out += voice.get_gemini_voices()
    except Exception:
        pass
    try:
        out += voice.get_all_azure_voices(["pt-BR"])
    except Exception:
        pass
    return out


def _linhas(rot: dict) -> pd.DataFrame:
    rows = []
    for c in rot.get("cenas", []):
        tom = (c.get("tomadas") or []) + [{}, {}]
        rows.append({
            "Fala (narração)": c.get("narracao", ""),
            "Cena 1": tom[0].get("tipo", "chuva"),
            "Letreiro 1": _letreiro(tom[0]),
            "Cena 2": tom[1].get("tipo", ""),
            "Letreiro 2": _letreiro(tom[1]),
            "Objeto (chuva)": next((t.get("objeto") for t in tom[:2] if t.get("objeto")), "cacos"),
        })
    return pd.DataFrame(rows)


def _letreiro(t: dict) -> str:
    if t.get("tipo") == "rota":
        return f"{t.get('origem', '')} > {t.get('destino', '')}".strip(" >")
    return t.get("texto", "")


def _tomada(tipo: str, texto: str, objeto: str) -> dict | None:
    if not tipo:
        return None
    texto = (texto or "").strip().upper()
    t: dict = {"tipo": tipo, "texto": texto}
    if tipo == "rota":
        a, _, b = texto.partition(">")
        t.update(texto="", origem=a.strip(), destino=b.strip())
    elif tipo == "chuva":
        t["objeto"] = objeto if objeto in OBJETOS else "cacos"
    elif tipo == "carimbo":
        t["texto"] = texto or "LENDA"
        t["cor"] = VERDE if t["texto"] in ("FATO", "VERDADE", "REAL") else VERMELHO
    return t


def _roteiro_de(df: pd.DataFrame, base: dict, titulo: str, descricao: str, hashtags: str) -> dict:
    cenas = []
    antigas = base.get("cenas") or []
    for i, r in enumerate(df.fillna("").to_dict("records")):
        fala = str(r.get("Fala (narração)") or "").strip()
        if not fala:
            continue
        toms = [t for t in (_tomada(r.get("Cena 1") or "", r.get("Letreiro 1") or "", str(r.get("Objeto (chuva)") or "")),
                            _tomada(r.get("Cena 2") or "", r.get("Letreiro 2") or "", str(r.get("Objeto (chuva)") or "")))
                if t]
        cenas.append({"id": f"f{len(cenas) + 1:02d}", "narracao": fala,
                      "batida": antigas[i]["batida"] if i < len(antigas) and antigas[i].get("batida") else "",
                      "tomadas": toms or [{"tipo": "chuva", "texto": "", "objeto": "cacos"}]})
    return {**base, "titulo": titulo.strip(), "descricao": descricao.strip(),
            "hashtags": [h.lstrip("#") for h in hashtags.split() if h.strip("#")], "cenas": cenas}


def _status_render():
    vivo = estudio.renderizador_vivo()
    if vivo:
        st.success("🖥️ Renderizador 3D do PC: ligado.", icon="✅")
    else:
        st.warning("🖥️ O renderizador 3D do PC está desligado. Os vídeos ficam esperando na produção até ele "
                   "voltar. No PC: `systemctl --user start explicador-render`")


def _catalogo():
    with st.expander("🎬 Cenas 3D disponíveis (o que cada uma mostra)"):
        cols = st.columns(5)
        for k, (tipo, desc) in enumerate(roteirista.CATALOGO.items()):
            with cols[k % 5]:
                img = os.path.join(CATALOGO_IMG, tipo + ".jpg")
                if os.path.isfile(img):
                    st.image(img)
                st.markdown(f"**{tipo}**")
                st.caption(desc.split(". params")[0])
        st.caption("No letreiro da cena **rota** escreva `ORIGEM > DESTINO`. No **carimbo**, FATO/VERDADE sai "
                   "verde e o resto (LENDA, MITO, EXAGERO...) sai vermelho.")


def _abrir_existente():
    itens = [i for i in db.list_by_status(db.STATUS_IDEIA, db.STATUS_FILA, db.STATUS_ERRO, db.STATUS_REVISAO,
                                          order="atualizado_em DESC") if estudio.is_explicativo(i)]
    if not itens:
        return
    with st.expander(f"✏️ Editar um explicativo existente ({len(itens)})"):
        nomes = {f"#{i['id']} · {db.STATUS_LABELS[i['status']]} · {i['tema'][:70]}": i for i in itens}
        escolha = st.selectbox("Qual", list(nomes))
        if st.button("Abrir no editor"):
            i = nomes[escolha]
            cfg = i["extra"].get("explicativo") or {}
            st.session_state.update(exp_id=i["id"], exp_tema=i["tema"], exp_notas=cfg.get("notas", ""),
                                    exp_rot=cfg.get("roteiro") or {}, exp_cfg=cfg)
            st.session_state.pop("exp_editor", None)
            st.rerun()


def tab():
    st.markdown("#### 🧊 Explicativo 3D")
    st.caption("Curiosidades de qualquer assunto, com cenas 3D renderizadas no seu PC (Blender), narração, "
               "legenda karaokê, efeitos sonoros e música. Você define tudo abaixo e revisa o vídeo pronto na "
               "aba Revisão, como os outros.")
    _status_render()
    _abrir_existente()
    ss = st.session_state
    if ss.get("exp_id"):
        c1, c2 = st.columns([4, 1])
        c1.info(f"Editando o item #{ss['exp_id']}. Ao mandar para produção, a voz e as cenas são refeitas.")
        if c2.button("Novo explicativo"):
            for k in ("exp_id", "exp_tema", "exp_notas", "exp_rot", "exp_cfg", "exp_editor"):
                ss.pop(k, None)
            st.rerun()

    # ------------------------------------------------------------ 1. tema
    st.markdown("##### 1. Tema")
    with st.expander("💡 Sugerir temas (qualquer assunto)"):
        c1, c2, c3 = st.columns([3, 1, 2])
        nicho = c1.text_input("Assunto (opcional)", placeholder="Ex.: história do Japão, oceanos, engenharia")
        n = c2.number_input("Quantos", 3, 12, 6)
        llm_sug = c3.radio("LLM", list(LLMS), key="exp_llm_sug")
        if st.button("✨ Sugerir"):
            roteirista.PROVEDOR = LLMS[llm_sug]
            with st.spinner("Pensando em temas..."):
                try:
                    ss["exp_sugestoes"] = roteirista.sugerir_temas(nicho, int(n))
                except Exception as exc:
                    st.error(f"Não deu: {exc}")
        for k, s in enumerate(ss.get("exp_sugestoes") or []):
            a, b = st.columns([6, 1], vertical_alignment="center")
            a.markdown(f"**{s['tema']}** · *{s.get('verdade', '')}*  \n🪝 \"{s.get('gancho', '')}\"  \n"
                       f"<small>{s.get('por_que', '')}</small>", unsafe_allow_html=True)
            if b.button("Usar", key=f"exp_usar_{k}"):
                ss["exp_tema"] = s["tema"]
                st.rerun()
    st.text_input("Tema do vídeo", key="exp_tema",
                  placeholder="Ex.: O Japão comprou vidro quebrado da URSS só pelas caixas de cedro?")
    c1, c2 = st.columns([5, 1], vertical_alignment="bottom")
    c1.caption("Notas de pesquisa: a fonte da verdade do roteiro. Vazio = busca na Wikipédia sozinho.")
    if c2.button("🔎 Wikipédia", disabled=not ss.get("exp_tema")):
        from app.explicador import pesquisa
        with st.spinner("Lendo a Wikipédia..."):
            ss["exp_notas"] = pesquisa.notas(ss["exp_tema"])
        st.rerun()
    st.text_area("Notas de pesquisa", key="exp_notas", height=150, label_visibility="collapsed")

    # ------------------------------------------------------ 2. configuração
    st.markdown("##### 2. Configuração")
    cfg = ss.get("exp_cfg") or {}
    c1, c2, c3, c4 = st.columns([2, 3, 2, 1])
    llm_label = c1.radio("LLM do roteiro", list(LLMS),
                         index=list(LLMS.values()).index(cfg.get("llm", "local")))
    vozes = _vozes()
    voz_atual = cfg.get("voz", "")
    voz = c2.selectbox("Voz", vozes, index=vozes.index(voz_atual) if voz_atual in vozes else 0,
                       format_func=lambda v: v or f"Voz do canal ({config.ui.get('voice_name', '')})")
    qual_label = c3.radio("Qualidade", list(QUALIDADES),
                          index=list(QUALIDADES.values()).index(cfg.get("qualidade", "final")))
    musica = c4.checkbox("Música", value=cfg.get("musica", True))
    shion = c4.checkbox("Shion", value=cfg.get("avatar", True),
                        help="A narradora do canal no canto do vídeo, mudando de expressão e mexendo a boca com a voz")
    cfg_novo = {"llm": LLMS[llm_label], "voz": voz, "qualidade": QUALIDADES[qual_label], "musica": musica,
                "avatar": shion}
    _catalogo()

    # ---------------------------------------------------------- 3. roteiro
    st.markdown("##### 3. Roteiro e cenas")
    if st.button("✍️ Gerar roteiro com o LLM", type="secondary" if ss.get("exp_rot") else "primary",
                 disabled=not ss.get("exp_tema")):
        with st.spinner("Escrevendo o roteiro (o LLM local leva de 2 a 15 min)..."):
            try:
                rot = estudio.escrever_roteiro(ss["exp_tema"], ss.get("exp_notas", ""), cfg_novo["llm"])
                ss["exp_notas"] = rot.pop("notas", ss.get("exp_notas", ""))
                ss["exp_rot"] = rot
                ss.pop("exp_editor", None)
                st.rerun()
            except Exception as exc:
                st.error(f"O roteirista falhou: {exc}")
    rot = ss.get("exp_rot") or {}
    if not rot:
        st.caption("Gere o roteiro (ou escreva as falas direto na tabela abaixo).")
        rot = {"cenas": []}
    titulo = st.text_input("Título", rot.get("titulo", ""), max_chars=100)
    descricao = st.text_area("Descrição", rot.get("descricao", ""), height=80)
    hashtags = st.text_input("Hashtags (separadas por espaço)", " ".join(rot.get("hashtags") or []))
    opcoes = list(roteirista.CATALOGO)
    df = st.data_editor(
        _linhas(rot) if rot.get("cenas") else pd.DataFrame(
            [{"Fala (narração)": "", "Cena 1": "estilhaco", "Letreiro 1": "", "Cena 2": "", "Letreiro 2": "",
              "Objeto (chuva)": "cacos"}]),
        key="exp_editor", num_rows="dynamic", width="stretch", hide_index=False,
        column_config={
            "Fala (narração)": st.column_config.TextColumn(width="large", required=True),
            "Cena 1": st.column_config.SelectboxColumn(options=opcoes, required=True),
            "Cena 2": st.column_config.SelectboxColumn(options=[""] + opcoes),
            "Letreiro 1": st.column_config.TextColumn(help="Até 3 palavras. Na rota: ORIGEM > DESTINO"),
            "Letreiro 2": st.column_config.TextColumn(),
            "Objeto (chuva)": st.column_config.SelectboxColumn(options=OBJETOS),
        })
    palavras = sum(len(str(x).split()) for x in df["Fala (narração)"].fillna(""))
    st.caption(f"{len(df)} falas · {palavras} palavras · ≈ {palavras / 2.4:.0f} s de narração. "
               "Uma fala com duas cenas corta no meio da fala.")

    # ---------------------------------------------------------- 4. enviar
    novo_rot = _roteiro_de(df, rot, titulo, descricao, hashtags)
    pronto = bool(ss.get("exp_tema") and novo_rot["cenas"])
    b1, b2 = st.columns(2)
    produzir = b1.button("▶️ Mandar para produção", type="primary", disabled=not pronto, width="stretch")
    guardar = b2.button("💾 Guardar na pauta", disabled=not pronto, width="stretch")
    if produzir or guardar:
        extra = {"tipo": estudio.TIPO,
                 "explicativo": {**cfg_novo, "roteiro": novo_rot, "notas": ss.get("exp_notas", "")}}
        status = db.STATUS_FILA if produzir else db.STATUS_IDEIA
        vid = ss.get("exp_id")
        if not vid:
            vid = db.add_ideas([{"tema": ss["exp_tema"], "gancho": novo_rot["cenas"][0]["narracao"],
                                 "formato": "Explicativo 3D", "por_que": "", "anime": ""}])[0]
        db.update(vid, tema=ss["exp_tema"], extra=extra, status=status, tentativas=0, erro="")
        for k in ("exp_id", "exp_tema", "exp_notas", "exp_rot", "exp_cfg", "exp_editor"):
            ss.pop(k, None)
        st.toast(f"#{vid} {'na fila de produção' if produzir else 'guardado na pauta'}.")
        time.sleep(0.8)
        st.rerun()


def progresso(item: dict) -> str:
    """Linha de status para a aba Produção."""
    job = estudio.estado_render(item)
    if not job:
        return "roteiro e narração"
    st_ = job.get("status")
    if st_ == "pedido":
        return "esperando o renderizador do PC" + ("" if estudio.renderizador_vivo() else " (desligado!)")
    if st_ == "renderizando":
        return (f"render 3D {job.get('feitas', 0)}/{job.get('total', '?')} cenas · {job.get('atual', '')}"
                f" · {'GPU' if job.get('gpu') else 'CPU (GPU ocupada)'}")
    if st_ == "pronto":
        return "montando o vídeo"
    return st_ or ""


def previa(item: dict) -> str | None:
    p = os.path.join(estudio.pasta_de(item), "progresso.jpg")
    return p if os.path.isfile(p) else None


def thumbs_catalogo(origem: str) -> int:
    """Copia stills de teste para a pasta do catálogo (usado uma vez)."""
    os.makedirs(CATALOGO_IMG, exist_ok=True)
    n = 0
    for f in glob.glob(os.path.join(origem, "*", "*.jpg")):
        tipo = os.path.basename(os.path.dirname(f))
        if tipo in roteirista.CATALOGO:
            from PIL import Image
            Image.open(f).convert("RGB").resize((216, 384)).save(os.path.join(CATALOGO_IMG, tipo + ".jpg"))
            n += 1
    return n


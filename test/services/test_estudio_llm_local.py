"""Qwen4 local no Estúdio: cliente, lapidação do roteiro e laço de melhoria da auto-revisão (tudo offline)."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from app.estudio import auto_revisao, autopilot, db, llm_local, producer, relevancia, roteiro_local, worker
from app.services import quadro_escuro

ROTEIRO = " ".join(f"palavra{i}" for i in range(60))
NOVO = " ".join(f"nova{i}" for i in range(62))


def _res(nota=6.0, notas=None, defeitos=(), avaliado=True, minimo=8.0):
    notas = notas or {c: nota for c in auto_revisao.CRITERIOS}
    return {"aprovado": nota >= minimo and not defeitos, "nota": nota, "motivo": "ok", "notas": notas,
            "defeitos": list(defeitos), "problemas": [], "avaliado": avaliado, "minimo": minimo}


class ClienteTest(unittest.TestCase):
    def setUp(self):
        llm_local._modelos.clear()
        p = patch.object(llm_local.settings, "load", return_value={"llm_local_ollama": True})
        p.start()
        self.addCleanup(p.stop)

    def test_strata_ok_manda_imagem_e_desliga_pensamento(self):
        chamadas = []

        def http(url, body=None, timeout=10):
            chamadas.append((url, body))
            if url.endswith("/models"):
                return {"data": [{"id": "qwen4"}]}
            return {"choices": [{"message": {"content": "```json\n{\"a\": 1}\n```"}}]}

        with patch.object(llm_local, "_http", http):
            r = llm_local.chat("oi", [b"\xff\xd8img"], pensar=False)
        self.assertEqual(r.modelo, "strata:qwen4")
        body = chamadas[-1][1]
        self.assertEqual(body["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(body["messages"][0]["content"][1]["type"], "image_url")
        self.assertEqual(llm_local.extrair_json(r.texto), {"a": 1})

    def test_strata_fora_cai_para_ollama(self):
        def http(url, body=None, timeout=10):
            if "8082" in url:
                raise OSError("recusou")
            return {"message": {"content": "{}"}}

        with patch.object(llm_local, "_http", http), \
                patch("app.services.clipes_descritor._ollama_url", return_value="http://ollama"):
            self.assertEqual(llm_local.chat("oi").modelo, "ollama:qwen3.5:4b")

    def test_sem_nada_levanta_indisponivel(self):
        with patch.object(llm_local, "_http", side_effect=OSError("fora")), \
                patch("app.services.clipes_descritor._ollama_url", return_value="http://ollama"):
            with self.assertRaises(llm_local.Indisponivel):
                llm_local.chat("oi")

    def test_resposta_vazia_nao_conta_como_resposta(self):
        def http(url, body=None, timeout=10):
            if url.endswith("/models"):
                return {"data": [{"id": "q"}]}
            return {"choices": [{"message": {"content": ""}, "finish_reason": "length"}]}

        with patch.object(llm_local, "_http", http), patch.object(
                llm_local.settings, "load", return_value={"llm_local_ollama": False}):
            with self.assertRaises(llm_local.Indisponivel):
                llm_local.chat("oi")

    def test_extrair_json_invalido(self):
        self.assertIsNone(llm_local.extrair_json("sem json"))
        self.assertIsNone(llm_local.extrair_json("{quebrado"))


class RoteiroLocalTest(unittest.TestCase):
    def _chat(self, novo_ganha, escrita=NOVO):
        def chat(prompt, *a, **k):
            if "juiz de roteiros" in prompt:
                # o roteiro novo é o que contém "nova0"
                a_e_novo = prompt.index("nova0") < prompt.index("ROTEIRO B")
                boa, ruim = {"gancho": 9, "clareza": 9}, {"gancho": 5, "clareza": 5}
                if not novo_ganha:
                    boa, ruim = ruim, boa
                texto = {"A": boa if a_e_novo else ruim, "B": ruim if a_e_novo else boa}
                return llm_local.Resposta(__import__("json").dumps(texto), "strata:q")
            return llm_local.Resposta(__import__("json").dumps({"roteiro": escrita, "mudancas": ["x"]}), "strata:q")
        return chat

    def test_versao_nova_entra_quando_ganha_nos_dois_lados_da_ordem(self):
        for _ in range(10):  # a ordem A/B é sorteada
            with patch.object(roteiro_local.llm_local, "chat", self._chat(True)):
                final, rel = roteiro_local.melhorar(ROTEIRO, "t", "a")
            self.assertEqual(final, NOVO)
            self.assertTrue(rel["usado"])

    def test_original_fica_quando_a_nova_nao_ganha(self):
        for _ in range(10):
            with patch.object(roteiro_local.llm_local, "chat", self._chat(False)):
                final, rel = roteiro_local.melhorar(ROTEIRO, "t", "a")
            self.assertEqual(final, ROTEIRO)
            self.assertFalse(rel["usado"])

    def test_roteiro_novo_fora_do_tamanho_e_descartado(self):
        with patch.object(roteiro_local.llm_local, "chat", self._chat(True, escrita="curto demais")):
            final, rel = roteiro_local.melhorar(ROTEIRO, "t", "a")
        self.assertEqual(final, ROTEIRO)
        self.assertIn("erro", rel)

    def test_strata_fora_mantem_original(self):
        with patch.object(roteiro_local.llm_local, "chat", side_effect=llm_local.Indisponivel("fora")):
            final, rel = roteiro_local.melhorar(ROTEIRO, "t", "a")
        self.assertEqual(final, ROTEIRO)
        self.assertIn("erro", rel)

    def test_desligado_nao_chama_llm(self):
        with patch.object(roteiro_local.settings, "load", return_value={"llm_local_criacao": False}), \
                patch.object(roteiro_local.llm_local, "chat") as chat:
            final, _ = roteiro_local.melhorar(ROTEIRO, "t", "a")
        chat.assert_not_called()
        self.assertEqual(final, ROTEIRO)


class LacoDeMelhoriaTest(unittest.TestCase):
    def setUp(self):
        self.item = {"id": 7, "task_id": "estudio-7-x", "video_path": "/v/final-1.mp4", "extra": {}}
        cfg = {"auto_revisao_tentativas": 2, "auto_revisao_reescrever": True}
        for alvo, novo in [(auto_revisao.settings, patch.object(auto_revisao.settings, "load", return_value=cfg)),
                           (auto_revisao.db, patch.object(auto_revisao.db, "update"))]:
            m = novo.start()
            self.addCleanup(novo.stop)
            if alvo is auto_revisao.db:
                self.update = m

    def _notas(self, **ruins):
        return {c: ruins.get(c, 9.0) for c in auto_revisao.CRITERIOS}

    def test_nota_boa_aprova_sem_consertar(self):
        with patch.object(auto_revisao, "avaliar", return_value=_res(9)), \
                patch.object(auto_revisao, "_trocar_cenas") as trocar:
            self.assertTrue(auto_revisao.revisar(self.item))
        trocar.assert_not_called()
        self.assertEqual(self.update.call_args.kwargs["status"], db.STATUS_APROVADO)

    def test_imagem_ruim_troca_cenas_e_aprova_se_a_nota_sobe(self):
        ruim = _res(6.5, self._notas(imagem_combina_com_fala=2.0))
        desfazer = MagicMock()
        with patch.object(auto_revisao, "avaliar", side_effect=[ruim, _res(8.5)]), \
                patch.object(auto_revisao, "_trocar_cenas", return_value=(True, desfazer)):
            self.assertTrue(auto_revisao.revisar(self.item))
        desfazer.assert_not_called()
        rodada = self.update.call_args.kwargs["extra"]["auto_revisao"]["rodadas"][0]
        self.assertEqual((rodada["acao"], rodada["mantida"]), ("cenas", True))

    def test_conserto_que_piora_e_desfeito(self):
        ruim = _res(6.5, self._notas(visual=2.0))
        desfazer = MagicMock()
        with patch.object(auto_revisao, "avaliar", side_effect=[ruim, _res(5.0, self._notas(visual=1.0))]), \
                patch.object(auto_revisao, "_trocar_cenas", return_value=(True, desfazer)), \
                patch.object(auto_revisao, "_pedir_roteiro_novo") as pedir:
            pedir.side_effect = lambda *a: None
            self.assertFalse(auto_revisao.revisar(self.item))
        desfazer.assert_called_once()

    def test_gancho_fraco_volta_a_fila_com_as_criticas(self):
        ruim = _res(6.0, self._notas(gancho=2.0))
        with patch.object(auto_revisao, "avaliar", return_value=ruim), \
                patch.object(auto_revisao, "_trocar_cenas") as trocar:
            self.assertFalse(auto_revisao.revisar(self.item))
        trocar.assert_not_called()
        kw = self.update.call_args.kwargs
        self.assertEqual(kw["status"], db.STATUS_FILA)
        self.assertIn("gancho", kw["extra"]["notas_revisor"])
        self.assertEqual(kw["extra"]["reescritas"], 1)
        self.assertNotIn("auto_revisao", kw["extra"])  # senão a varredura nunca reavaliaria

    def test_so_reescreve_uma_vez(self):
        self.item["extra"] = {"reescritas": 1}
        with patch.object(auto_revisao, "avaliar", return_value=_res(6.0, self._notas(gancho=2.0))), \
                patch.object(auto_revisao, "_trocar_cenas", return_value=(False, None)):
            self.assertFalse(auto_revisao.revisar(self.item))
        self.assertNotEqual(self.update.call_args.kwargs.get("status"), db.STATUS_FILA)

    def test_conteudo_improprio_nao_tenta_consertar(self):
        with patch.object(auto_revisao, "avaliar", return_value=_res(6.0, defeitos=["conteudo_improprio"])), \
                patch.object(auto_revisao, "_trocar_cenas") as trocar:
            self.assertFalse(auto_revisao.revisar(self.item))
        trocar.assert_not_called()

    def test_llm_fora_nao_aprova_nem_conserta(self):
        with patch.object(auto_revisao, "avaliar", return_value=_res(0, avaliado=False)), \
                patch.object(auto_revisao, "_trocar_cenas") as trocar:
            self.assertFalse(auto_revisao.revisar(self.item))
        trocar.assert_not_called()
        self.assertNotIn("status", self.update.call_args.kwargs)

    def test_zero_rodadas_so_avalia(self):
        with patch.object(auto_revisao.settings, "load", return_value={"auto_revisao_tentativas": 0}), \
                patch.object(auto_revisao, "avaliar", return_value=_res(6.0, self._notas(gancho=2.0))):
            self.assertFalse(auto_revisao.revisar(self.item))
        self.assertNotEqual(self.update.call_args.kwargs.get("status"), db.STATUS_FILA)


def _plano(imagens):
    return {"cenas": [{"bloco": k, "imagem": i} for k, i in enumerate(imagens)], "catalogo": [{"nome": f"i{n}"} for n in range(9)]}


def _erradas(*cenas):
    return {"cenas_erradas": [{"cena": c} for c in cenas], "nota_visual": 6}


class CorrecaoAjudouTest(unittest.TestCase):
    """Regressão (#114): o juiz oscila entre rodadas, e isso não pode desfazer uma troca boa."""

    antes = _plano([0, 0, 0, 0])
    depois = _plano([0, 1, 2, 0])  # trocou as cenas 1 e 2

    def test_cena_trocada_que_saiu_da_lista_vale_mesmo_com_cenas_novas_apontadas(self):
        # a 2 melhorou; a 0 e a 3 (que ninguém mexeu) apareceram só por ruído
        self.assertTrue(producer._correcao_ajudou(self.antes, self.depois, _erradas(0, 1, 3)))

    def test_nada_melhorou_desfaz(self):
        self.assertFalse(producer._correcao_ajudou(self.antes, self.depois, _erradas(1, 2)))

    def test_nota_geral_baixa_nao_desfaz_sozinha(self):
        relatorio = {**_erradas(1), "nota_visual": 3}
        self.assertTrue(producer._correcao_ajudou(self.antes, self.depois, relatorio))

    def test_sem_cenas_apontadas_depois_vale(self):
        self.assertTrue(producer._correcao_ajudou(self.antes, self.depois, {"cenas_erradas": []}))


class ReviewAndFixTest(unittest.TestCase):
    def _rodar(self, depois):
        plano = _plano([0, 0, 0, 0])
        novo = _plano([0, 1, 2, 0])
        with tempfile.TemporaryDirectory() as d:
            video = os.path.join(d, "final-1.mp4")
            with open(video, "w") as fh:
                fh.write("v1")
            with patch.object(producer.scene_matcher, "load_plan", return_value=plano), \
                    patch.object(producer.scene_matcher, "save_plan"), \
                    patch.object(producer.scene_matcher, "replan", return_value=novo), \
                    patch.object(producer.reviewer, "review", side_effect=[_erradas(1, 2), depois]), \
                    patch.object(producer.reviewer, "notes_for_editor", return_value=""), \
                    patch.object(producer.relevancia, "corrigir", return_value=[]), \
                    patch.object(producer, "rerender", side_effect=lambda *a: open(video, "w").write("v2")):
                equipe = producer.review_and_fix("t", MagicMock(), video, ask=lambda *a: "")
            with open(video) as fh:
                return equipe, fh.read()

    def test_troca_boa_fica_apesar_do_ruido_do_juiz(self):
        equipe, conteudo = self._rodar(_erradas(1, 0, 3))
        self.assertEqual(conteudo, "v2")
        self.assertEqual(equipe["correcoes"], 2)
        self.assertNotIn("correcao_descartada", equipe)

    def test_troca_que_nao_consertou_nada_volta_ao_video_anterior(self):
        equipe, conteudo = self._rodar(_erradas(1, 2, 3))
        self.assertEqual(conteudo, "v1")
        self.assertTrue(equipe["correcao_descartada"])


def _clipe(caminho, *segmentos):
    """Vídeo sintético: segmentos [("white"|"black", segundos)]. Brilho 255 ou 0."""
    entradas, filtro = [], ""
    for i, (cor, seg) in enumerate(segmentos):
        entradas += ["-f", "lavfi", "-i", f"color=c={cor}:s=64x112:d={seg}:r=10"]
        filtro += f"[{i}:v]"
    filtro += f"concat=n={len(segmentos)}:v=1:a=0[v]"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *entradas, "-filter_complex", filtro, "-map", "[v]",
                    "-pix_fmt", "yuv420p", caminho], check=True)
    return caminho


@unittest.skipUnless(shutil.which("ffmpeg"), "precisa do ffmpeg")
class QuadroEscuroTest(unittest.TestCase):
    """Caso real (#114): o trecho da cena 16 escurecia no meio (brilho 123 → 12) e nada o consertava."""

    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)

    def _p(self, nome):
        return os.path.join(self.d.name, nome)

    def test_mede_escuro_e_claro(self):
        self.assertTrue(quadro_escuro.escuro(_clipe(self._p("a.mp4"), ("white", 2), ("black", 2))))
        self.assertFalse(quadro_escuro.escuro(_clipe(self._p("b.mp4"), ("white", 4))))

    def test_janela_clara_mantem_o_meio_quando_ele_ja_e_bom(self):
        clipe = _clipe(self._p("c.mp4"), ("black", 2), ("white", 6), ("black", 2))
        with patch("app.services.episodes.duration", return_value=10.0):
            self.assertEqual(quadro_escuro.janela_clara(clipe, 2.0), 4.0)

    def test_janela_clara_foge_do_escurecimento_do_meio(self):
        clipe = _clipe(self._p("d.mp4"), ("white", 3), ("black", 3), ("white", 4))
        with patch("app.services.episodes.duration", return_value=10.0):
            inicio = quadro_escuro.janela_clara(clipe, 2.0)  # o meio (4-6 s) é preto
        self.assertTrue(6.0 <= inicio <= 8.0, inicio)

    def test_clipe_todo_escuro_nao_tem_janela(self):
        clipe = _clipe(self._p("e.mp4"), ("black", 6))
        with patch("app.services.episodes.duration", return_value=6.0):
            self.assertIsNone(quadro_escuro.janela_clara(clipe, 2.0))

    def _plano(self, trecho, clipe_nome):
        cena = {"bloco": 0, "inicio": 0.0, "fim": 1.5, "imagem": 0, "trecho": trecho, "trecho_clipe": clipe_nome}
        return {"anime": "x", "cenas": [cena], "catalogo": [{"nome": "i", "caminho": "/i.jpg"}]}

    def test_corrigir_troca_por_outra_janela_do_mesmo_clipe(self):
        origem = _clipe(self._p("origem.mp4"), ("white", 3), ("black", 3), ("white", 4))
        ruim = _clipe(self._p("ruim.mp4"), ("white", 1), ("black", 1))
        plano = self._plano(ruim, "origem.mp4")
        with patch("app.services.trechos_short.clipes", return_value=[{"caminho": origem}]), \
                patch("app.services.episodes.duration", return_value=10.0), \
                patch("app.services.trechos_short.SIZE", (64, 112)):
            feitas = quadro_escuro.corrigir(plano)
        self.assertEqual(feitas, [{"cena": 0, "acao": "nova_janela"}])
        novo = plano["cenas"][0]["trecho"]
        self.assertNotEqual(novo, ruim)
        self.assertFalse(quadro_escuro.escuro(novo))

    def test_corrigir_sem_clipe_de_origem_volta_para_a_imagem(self):
        ruim = _clipe(self._p("ruim.mp4"), ("white", 1), ("black", 1))
        plano = self._plano(ruim, "sumiu.mp4")
        with patch("app.services.trechos_short.clipes", return_value=[]):
            feitas = quadro_escuro.corrigir(plano)
        self.assertEqual(feitas, [{"cena": 0, "acao": "imagem"}])
        self.assertNotIn("trecho", plano["cenas"][0])
        self.assertNotIn("trecho_clipe", plano["cenas"][0])

    def test_corrigir_deixa_trecho_claro_em_paz(self):
        bom = _clipe(self._p("bom.mp4"), ("white", 2))
        plano = self._plano(bom, "origem.mp4")
        self.assertEqual(quadro_escuro.corrigir(plano), [])
        self.assertEqual(plano["cenas"][0]["trecho"], bom)


class ReviewAndFixEscuroTest(unittest.TestCase):
    def test_trecho_escuro_e_corrigido_mesmo_sem_o_revisor_apontar(self):
        plano = _plano([0, 0])
        plano["cenas"][1]["trecho"] = "/escuro.mp4"

        def corrigir(p):
            p["cenas"][1]["trecho"] = "/claro.mp4"
            return [{"cena": 1, "acao": "nova_janela"}]

        with tempfile.TemporaryDirectory() as d:
            video = os.path.join(d, "final-1.mp4")
            with open(video, "w") as fh:
                fh.write("v1")
            with patch.object(producer.scene_matcher, "load_plan", return_value=plano), \
                    patch.object(producer.scene_matcher, "save_plan"), \
                    patch.object(producer.scene_matcher, "replan") as replan, \
                    patch.object(producer.reviewer, "review", return_value={"cenas_erradas": []}), \
                    patch.object(producer.quadro_escuro, "corrigir", side_effect=corrigir), \
                    patch.object(producer.relevancia, "corrigir", return_value=[]), \
                    patch.object(producer, "rerender", side_effect=lambda *a: open(video, "w").write("v2")) as rr:
                equipe = producer.review_and_fix("t", MagicMock(), video, ask=lambda *a: "")
            with open(video) as fh:
                conteudo = fh.read()
        replan.assert_not_called()  # o revisor não apontou nada: só o defeito medido muda
        self.assertEqual(rr.call_args.args[2]["cenas"][1]["trecho"], "/claro.mp4")
        self.assertEqual(conteudo, "v2")
        self.assertEqual(equipe["correcoes"], 1)
        self.assertEqual(equipe["quadros_escuros"], [{"cena": 1, "acao": "nova_janela"}])

    def test_falha_na_medicao_nao_derruba_a_revisao(self):
        plano = _plano([0, 0])
        with tempfile.TemporaryDirectory() as d:
            video = os.path.join(d, "final-1.mp4")
            with open(video, "w") as fh:
                fh.write("v1")
            with patch.object(producer.scene_matcher, "load_plan", return_value=plano), \
                    patch.object(producer.reviewer, "review", return_value={"cenas_erradas": []}), \
                    patch.object(producer.quadro_escuro, "corrigir", side_effect=RuntimeError("ffmpeg")), \
                    patch.object(producer.relevancia, "corrigir", return_value=[]), \
                    patch.object(producer, "rerender") as rr:
                equipe = producer.review_and_fix("t", MagicMock(), video, ask=lambda *a: "")
        rr.assert_not_called()
        self.assertNotIn("quadros_escuros", equipe)


def _plano_trechos(falas):
    cenas = [{"bloco": k, "inicio": float(k), "fim": k + 1.0, "imagem": 0, "fala": f, "trecho": f"/t{k}.mp4",
              "trecho_clipe": f"c{k}.mp4"} for k, f in enumerate(falas)]
    return {"anime": "Frieren", "cenas": cenas, "catalogo": [{"nome": "img", "caminho": "/i.jpg"}]}


class RelevanciaTest(unittest.TestCase):
    """Regressão (#67): ranking de demônios ilustrado com clipes genéricos de Frieren, sem relação com a fala."""

    falas = ["Em quarto Draht", "Se inscreve aí", "e Aura se matou", "Ne você sabia"]

    def _juiz(self, notas):
        resp = llm_local.Resposta(__import__("json").dumps({"notas": notas}), "strata:q")
        descs = {f"c{k}.mp4": f"descrição {k}" for k in range(len(self.falas))}
        return (patch.object(relevancia.llm_local, "chat", return_value=resp),
                patch.object(relevancia, "_descricoes", return_value=descs),
                patch.object(relevancia.settings, "load", return_value={}))

    def _rodar(self, notas):
        plano = _plano_trechos(self.falas)
        a, b, c = self._juiz(notas)
        with a, b, c:
            fora = relevancia.corrigir(plano, "Ranking de demônios")
        return plano, fora

    def test_fala_com_nome_e_clipe_generico_perde_o_trecho_e_a_generica_fica(self):
        plano, fora = self._rodar({
            "0": {"nota": 4, "cita_nome": True},    # "Draht" com uma elfa qualquer
            "1": {"nota": 7, "cita_nome": False},   # "se inscreve aí": qualquer cena serve
            "2": {"nota": 6, "cita_nome": True},    # cita Aura: 6 não basta
            "3": {"nota": 6, "cita_nome": False}})  # genérica: 6 basta
        self.assertEqual([f["cena"] for f in fora], [0, 2])
        self.assertNotIn("trecho", plano["cenas"][0])
        self.assertNotIn("trecho_clipe", plano["cenas"][2])
        self.assertIn("trecho", plano["cenas"][1])
        self.assertIn("trecho", plano["cenas"][3])

    def test_juiz_fora_nao_muda_o_plano(self):
        plano = _plano_trechos(self.falas)
        a, b, c = self._juiz({})
        with patch.object(relevancia.llm_local, "chat", side_effect=llm_local.Indisponivel("fora")), b, c:
            self.assertEqual(relevancia.corrigir(plano, "t"), [])
        self.assertTrue(all("trecho" in c for c in plano["cenas"]))

    def test_resposta_incompleta_do_juiz_nao_vale(self):
        plano, fora = self._rodar({"0": {"nota": 1, "cita_nome": True}})  # só 1 de 4 cenas
        self.assertEqual(fora, [])
        self.assertTrue(all("trecho" in c for c in plano["cenas"]))

    def test_cena_sem_clipe_descrito_nao_e_julgada(self):
        plano = _plano_trechos(self.falas)
        plano["cenas"][0]["trecho_clipe"] = "sem_txt.mp4"
        resp = llm_local.Resposta(__import__("json").dumps({"notas": {
            str(k): {"nota": 9, "cita_nome": False} for k in (1, 2, 3)}}), "q")
        with patch.object(relevancia.llm_local, "chat", return_value=resp) as chat, \
                patch.object(relevancia, "_descricoes", return_value={f"c{k}.mp4": "d" for k in (1, 2, 3)}), \
                patch.object(relevancia.settings, "load", return_value={}):
            self.assertEqual(relevancia.corrigir(plano, "t"), [])
        self.assertNotIn("Em quarto Draht", chat.call_args.args[0])

    def test_desligado_nao_chama_o_juiz(self):
        with patch.object(relevancia.settings, "load", return_value={"validar_relevancia": False}), \
                patch.object(relevancia.llm_local, "chat") as chat:
            self.assertEqual(relevancia.corrigir(_plano_trechos(self.falas), "t"), [])
        chat.assert_not_called()


class ReviewAndFixRelevanciaTest(unittest.TestCase):
    def test_trecho_fora_do_tema_e_removido_mesmo_sem_o_revisor_apontar(self):
        plano = _plano_trechos(["Em quarto Draht", "Se inscreve aí"])

        def corrigir(p, tema):
            del p["cenas"][0]["trecho"]
            return [{"cena": 0, "nota": 4, "cita_nome": True}]

        with tempfile.TemporaryDirectory() as d:
            video = os.path.join(d, "final-1.mp4")
            with open(video, "w") as fh:
                fh.write("v1")
            params = MagicMock(video_subject="Ranking de demônios")
            with patch.object(producer.scene_matcher, "load_plan", return_value=plano), \
                    patch.object(producer.scene_matcher, "save_plan"), \
                    patch.object(producer.scene_matcher, "replan") as replan, \
                    patch.object(producer.reviewer, "review", return_value={"cenas_erradas": []}), \
                    patch.object(producer.relevancia, "corrigir", side_effect=corrigir) as rel, \
                    patch.object(producer.quadro_escuro, "corrigir", return_value=[]), \
                    patch.object(producer, "rerender", side_effect=lambda *a: open(video, "w").write("v2")) as rr:
                equipe = producer.review_and_fix("t", params, video, ask=lambda *a: "")
            with open(video) as fh:
                conteudo = fh.read()
        self.assertEqual(rel.call_args.args[1], "Ranking de demônios")  # o tema vai para o juiz
        replan.assert_not_called()
        self.assertNotIn("trecho", rr.call_args.args[2]["cenas"][0])
        self.assertIn("trecho", rr.call_args.args[2]["cenas"][1])
        self.assertEqual(conteudo, "v2")
        self.assertEqual(equipe["trechos_fora_do_tema"][0]["cena"], 0)
        self.assertEqual(equipe["correcoes"], 1)


class CoberturaDoTemaTest(unittest.TestCase):
    def _item(self, cenas, fora):
        return {"extra": {"equipe": {"trechos_resumo": {"cenas": cenas, "fora": fora}}}}

    def test_tema_que_os_clipes_nao_ilustram_nao_e_aprovado_sozinho(self):
        # #67: 18 de 40 cenas sem relação com a fala
        self.assertIn("18 de 40", auto_revisao._cobertura_do_tema(self._item(40, 18)))

    def test_poucas_cenas_fora_passam(self):
        self.assertIsNone(auto_revisao._cobertura_do_tema(self._item(40, 10)))

    def test_video_antigo_sem_a_validacao_passa(self):
        self.assertIsNone(auto_revisao._cobertura_do_tema({"extra": {"equipe": {}}}))
        self.assertIsNone(auto_revisao._cobertura_do_tema({}))

    def test_vira_problema_objetivo_e_barra_antes_do_juiz(self):
        item = {"id": 1, "video_path": "/nao/existe.mp4", "titulo": "t", "roteiro": ROTEIRO, **self._item(40, 18)}
        with tempfile.NamedTemporaryFile(suffix=".mp4") as video:
            item["video_path"] = video.name
            with patch.object(auto_revisao, "_ffprobe", return_value={"w": 1080, "h": 1920, "dur": 40}), \
                    patch.object(auto_revisao.trava_audio, "problema", return_value=None), \
                    patch.object(auto_revisao, "_tela_preta", return_value=0.0):
                problemas = auto_revisao._checagens(item)
        self.assertEqual(len(problemas), 1)
        self.assertIn("não é ilustrado", problemas[0])


COBERTURA = {"total": 653, "episodios": "T1 ep 1 (303 clipes), T1 ep 2 (350 clipes)", "nomes": "Frieren, Fern",
             "amostra": ["(T1 ep 1) Frieren observa"]}


def _veredito_llm(exigidos):
    texto = __import__("json").dumps({"exigidos": [{"nome": n, "nos_clipes": ok} for n, ok in exigidos],
                                      "motivo": "m"})
    return llm_local.Resposta(texto, "strata:q")


class TemaIlustravelTest(unittest.TestCase):
    """Regressão (#67): ranking de Draht, Linie, Qual e Aura com clipes só dos episódios 1 e 2."""

    def _rodar(self, exigidos, cobertura=COBERTURA, config=None):
        with patch.object(relevancia.settings, "load", return_value=config or {}), \
                patch.object(relevancia, "_cobertura", return_value=cobertura), \
                patch.object(relevancia.llm_local, "chat", return_value=_veredito_llm(exigidos)) as chat:
            return relevancia.tema_ilustravel("Frieren", "Ranking: Draht, Linie, Qual e Aura", "g"), chat

    def test_tema_com_a_maioria_fora_dos_episodios_e_barrado(self):
        r, chat = self._rodar([("Draht", False), ("Linie", False), ("Qual", True), ("Aura", False)])
        self.assertFalse(r["ok"])
        self.assertTrue(r["validado"])
        self.assertEqual(r["faltando"], ["Draht", "Linie", "Aura"])
        self.assertIn("T1 ep 1", r["motivo"])  # o motivo diz o que a biblioteca cobre
        self.assertIn("Draht", chat.call_args.args[0])

    def test_um_item_faltando_de_cinco_passa(self):
        r, _ = self._rodar([("a", True), ("b", True), ("c", True), ("d", True), ("Time Z", False)])
        self.assertTrue(r["ok"])
        self.assertEqual(r["faltando"], ["Time Z"])

    def test_sem_exigencias_especificas_passa(self):
        self.assertTrue(self._rodar([])[0]["ok"])

    def test_na_duvida_nao_barra(self):
        texto = __import__("json").dumps({"exigidos": [{"nome": "x"}, {"nome": "y", "nos_clipes": None}]})
        with patch.object(relevancia.settings, "load", return_value={}), \
                patch.object(relevancia, "_cobertura", return_value=COBERTURA), \
                patch.object(relevancia.llm_local, "chat", return_value=llm_local.Resposta(texto, "q")):
            self.assertTrue(relevancia.tema_ilustravel("a", "t")["ok"])

    def test_anime_sem_clipes_nao_chama_o_juiz(self):
        r, chat = self._rodar([("x", False)], cobertura=None)
        self.assertTrue(r["ok"])
        self.assertFalse(r["validado"])
        chat.assert_not_called()

    def test_juiz_fora_nao_barra_nem_valida(self):
        with patch.object(relevancia.settings, "load", return_value={}), \
                patch.object(relevancia, "_cobertura", return_value=COBERTURA), \
                patch.object(relevancia.llm_local, "chat", side_effect=llm_local.Indisponivel("fora")):
            r = relevancia.tema_ilustravel("a", "t")
        self.assertTrue(r["ok"])
        self.assertFalse(r["validado"])

    def test_desligado_nao_valida(self):
        r, chat = self._rodar([("x", False)], config={"validar_tema": False})
        self.assertTrue(r["ok"])
        chat.assert_not_called()


class PortaoDeProducaoTest(unittest.TestCase):
    barrado = {"ok": False, "validado": True, "motivo": "os clipes não mostram: Aura", "exigidos": 3,
               "faltando": ["Aura"]}

    def test_tema_barrado_nao_gasta_roteiro_nem_narracao(self):
        item = {"id": 1, "tema": "t", "anime": "Frieren", "gancho": "", "extra": {}}
        with patch.object(producer.relevancia, "tema_ilustravel", return_value=self.barrado), \
                patch.object(producer.llm, "generate_script") as roteiro, \
                patch.object(producer.tm, "start") as narrar:
            with self.assertRaises(producer.TemaBarrado) as ctx:
                producer.produce(item)
        self.assertIn("Aura", str(ctx.exception))
        roteiro.assert_not_called()
        narrar.assert_not_called()

    def test_veredito_ja_guardado_nao_refaz_a_conta(self):
        item = {"id": 1, "tema": "t", "anime": "a", "extra": {"tema_validado": {"ok": True, "validado": True}}}
        with patch.object(producer.relevancia, "tema_ilustravel") as juiz:
            self.assertTrue(producer._validar_tema(item)["ok"])
        juiz.assert_not_called()

    def test_veredito_nao_validado_e_refeito(self):
        item = {"id": 1, "tema": "t", "anime": "a", "extra": {"tema_validado": {"ok": True, "validado": False}}}
        with patch.object(producer.relevancia, "tema_ilustravel", return_value=self.barrado) as juiz:
            with self.assertRaises(producer.TemaBarrado):
                producer._validar_tema(item)
        juiz.assert_called_once()

    def test_worker_devolve_para_ideia_com_o_motivo_sem_repetir_tentativa(self):
        item = {"id": 5, "tema": "t", "tentativas": 1, "anime": "a", "extra": {}}
        with patch.object(worker.db, "claim_next", return_value=item), \
                patch.object(worker.db, "update") as atualizar, \
                patch.object(worker.explicativo, "is_explicativo", return_value=False), \
                patch.object(worker.longform, "is_long", return_value=False), \
                patch.object(worker.producer, "produce", side_effect=producer.TemaBarrado("não mostram Aura")):
            self.assertTrue(worker.produce_next())
        kw = atualizar.call_args.kwargs
        self.assertEqual(kw["status"], db.STATUS_IDEIA)
        self.assertIn("Barrado antes de produzir", kw["erro"])
        self.assertIn("Aura", kw["erro"])


class PautaIlustravelTest(unittest.TestCase):
    ideias = [{"tema": f"t{k}", "anime": "Frieren"} for k in range(4)]

    def _veredito(self, barrados):
        def juiz(anime, tema, gancho=""):
            return {"ok": tema not in barrados, "validado": True, "motivo": "m", "faltando": [], "exigidos": 1}
        return patch.object(autopilot.relevancia, "tema_ilustravel", side_effect=juiz)

    def test_tema_barrado_cede_o_lugar_ao_seguinte_e_os_aprovados_levam_o_veredito(self):
        with self._veredito({"t0"}) as juiz:
            saida = autopilot._so_ilustraveis(list(self.ideias), queue=2)
        self.assertEqual([i["tema"] for i in saida], ["t1", "t2", "t3"])
        self.assertTrue(saida[0]["tema_validado"]["ok"])
        self.assertNotIn("tema_validado", saida[2])  # t3 só será validada na produção
        self.assertEqual(juiz.call_count, 3)  # t0, t1, t2: não gasta o juiz na que não vai para a fila

    def test_sem_fila_nao_valida_nada(self):
        with self._veredito(set()) as juiz:
            self.assertEqual(autopilot._so_ilustraveis(list(self.ideias), queue=0), self.ideias)
        juiz.assert_not_called()

    def test_tudo_barrado_nao_poe_nada_na_fila(self):
        with self._veredito({"t0", "t1", "t2", "t3"}):
            self.assertEqual(autopilot._so_ilustraveis(list(self.ideias), queue=2), [])


class JuizTest(unittest.TestCase):
    def test_avaliar_usa_o_llm_local_e_registra_o_juiz(self):
        item = {"id": 1, "video_path": "/v.mp4", "titulo": "t", "roteiro": ROTEIRO, "anime": "x"}
        resp = llm_local.Resposta(
            '```json\n{"imagem_combina_com_fala":9,"gancho":8,"visual":9,"clareza":8,"defeitos":[],"motivo":"bom"}```',
            "strata:qwen4")
        with patch.object(auto_revisao, "_checagens", return_value=[]), \
                patch.object(auto_revisao, "_quadros", return_value=[b"img"]), \
                patch.object(auto_revisao.settings, "load", return_value={}), \
                patch.object(auto_revisao.llm_local, "chat", return_value=resp):
            res = auto_revisao.avaliar(item)
        self.assertTrue(res["aprovado"])
        self.assertEqual(res["juiz"], "strata:qwen4")

    def test_sem_llm_nao_aprova(self):
        item = {"id": 1, "video_path": "/v.mp4", "titulo": "t", "roteiro": ROTEIRO}
        with patch.object(auto_revisao, "_checagens", return_value=[]), \
                patch.object(auto_revisao, "_quadros", return_value=[b"img"]), \
                patch.object(auto_revisao.settings, "load", return_value={}), \
                patch.object(auto_revisao.llm_local, "chat", side_effect=llm_local.Indisponivel("fora")):
            res = auto_revisao.avaliar(item)
        self.assertFalse(res["aprovado"])
        self.assertFalse(res["avaliado"])


if __name__ == "__main__":
    unittest.main()

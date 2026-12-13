# Ferramentas pessoais (branch `personalizado`)

Rodam **dentro do container** (`docker cp` + `docker exec moneyprinterturbo-api python ...`).

- **Imagens de anime pela WebUI**: fonte de vídeo "Arquivo local" → painel
  "🎌 Imagens de anime (AniList)". Digite o anime, clique em Baixar e depois em
  "Usar esta coleção no vídeo". As imagens ficam em
  `storage/local_videos/anime/<anime>/` (código em `app/services/anime_images.py`).
  `anime_imagens.py "Nome do anime"` faz o mesmo pela linha de comando.
- `youtube_upload.py lote.json`: publica vídeos prontos no YouTube via Upload-Post
  (perfil `default`, canal Shion Curiosidades, antigo anime_shorts). `lote.json` = lista de
  `{"id": task_id, "title", "desc", "tags"}`. Público, não infantil.

## Sincronia e cartela do gancho
- **Sincronizar imagens com a narração** (painel de anime, `anime_scene_matching`):
  o Opus lê a legenda e escolhe a imagem de cada bloco de 3 s pelo nome do
  personagem (`meta.json` da coleção). Só com 1 vídeo por vez. Código:
  `app/services/scene_matcher.py`, chamado em `task._match_anime_scenes`.
- **Cartela do gancho** (configurações de legenda, `hook_card_enabled`/`hook_text`):
  texto grande com pop no topo durante a primeira frase; vazio = o Opus resume
  a primeira frase. Código: `app/services/hook_card.py` + `video._add_hook_card`.

## Roteiro (Opus)
`llm_provider = "claude_code"` com `claude_code_model_name = "claude-opus-5-5"`
(assinatura Claude, token `CLAUDE_CODE_OAUTH_TOKEN` no `.env` e no MySecrets).
O prompt de sistema padrão da WebUI é o de `prompt_viral.md`.

## Voz
`config.toml`: `voice_name = "gemini:Leda-Youthful"`, `gemini_tts_model_name =
"gemini-3.1-flash-tts-preview"` e `gemini_tts_style_prompt` (sotaque japonês/anime).
O `voice.py` confere o início de cada narração (transcrição) e refaz se a
instrução tiver sido lida em voz alta; se a cota de um modelo acabar (10/dia),
tenta o próximo de `gemini_tts_fallback_models`.

## 🎬 Estúdio (página da WebUI)
Pipeline completo: **Pauta → Produção → Revisão → Agenda → Resultados**, com
piloto automático opcional. Código em `app/estudio/`, página em
`webui/pages/1_🎬_Estudio.py`, dados em `storage/estudio/` (SQLite +
`settings.json`).

- O container `estudio-worker` faz tudo em segundo plano: piloto automático
  (1x/dia), agenda os aprovados no próximo horário livre (12:00 e 19:00,
  YouTube + Instagram, via `scheduled_date` do Upload-Post), confere o que foi
  publicado (a cada 5 min), atualiza métricas (de hora em hora) e produz a fila.
- Nada é publicado sem passar pela aba Revisão. Vídeos do Estúdio usam
  `skip_auto_upload`, então o `upload_post_auto_upload` da tela principal não
  os afeta.
- O Upload-Post publica no horário mesmo com o PC desligado; a produção
  precisa do PC ligado.
- A pauta recebe o resumo de desempenho (`publisher.performance_summary`) e a
  lista de temas já feitos, para melhorar e não repetir.

## 🤖 Equipe de IA (cada vídeo do Estúdio)
| Papel | O que faz | Código |
|---|---|---|
| Roteirista | escreve com o prompt viral | `llm.generate_script` |
| Revisor de roteiro | corrige fatos, frases e gancho **antes** da voz | `app/services/script_editor.py` |
| Narrador | voz (Gemini, reserva Edge) | `voice.py` |
| Pesquisador | lista quem/o quê o roteiro cita e busca o que falta: personagem no AniList (vai para a coleção), coisa real na Wikipédia | `app/services/researcher.py` |
| Editor | escolhe a imagem de cada cena (cenas = frases), salva `scenes.json` | `app/services/scene_matcher.py` |
| Revisor visual | **olha** folhas de contato do vídeo (Claude com visão), aponta cenas erradas e dá notas; o editor corrige e o vídeo é remontado (sem nova voz) | `app/services/reviewer.py`, `claude_vision.py`, `estudio/producer.review_and_fix` |

O relatório aparece na aba Revisão ("🤖 Relatório da equipe de IA").

## Modelo local de reserva (Ollama)

Se o Opus falhar (limite do plano, erro do CLI), qualquer chamada de texto é
refeita no modelo local `qwen3-8b-32k` do Ollama do PC. Configuração em
`config.toml` › `[app]`: `llm_fallback_provider = "ollama"`,
`llm_fallback_model_name = "qwen3-8b-32k"` (deixe vazio para desligar).
O serviço `ollama-bridge` do compose liga os contêineres ao Ollama (que só
escuta em 127.0.0.1) sem expor a porta na rede local. O revisor visual não tem
reserva: o qwen3 não lê imagens.

## Publicação direta (sem Upload-Post)

Estúdio › aba **🔗 Contas**: escolha "Direto" e conecte as contas (o passo a
passo está na própria aba).
- **YouTube** (YouTube Data API v3): o vídeo sobe no agendamento como privado
  com `publishAt`; o YouTube publica no horário. Projetos novos do Google
  Cloud ficam com vídeos privados até a auditoria da API ser aprovada.
- **Instagram** (API do Instagram com login do Instagram): a API não agenda;
  o worker publica no horário (upload direto do arquivo). Token de 60 dias,
  renovado sozinho.
- Chaves em `storage/estudio/contas.json` (fora do git). Itens já agendados
  pelo Upload-Post continuam nele.

## Animação das cenas com IA local (ComfyUI + Wan 2.1)

O Estúdio pode transformar as imagens das cenas em clipes com movimento de verdade,
usando o ComfyUI do host (`~/AI/ComfyUI`, porta 8188, ponte `comfyui-bridge`).
É imagem→vídeo: a imagem escolhida pelo editor é o primeiro quadro, então o
personagem continua o mesmo (o texto→vídeo inventaria a cena).

- Modelos (em `~/AI/ComfyUI/models`): `diffusion_models/wan2.1_fun_inp_1.3B_bf16.safetensors`,
  `clip_vision/clip_vision_h.safetensors`, mais o `umt5_xxl_fp8` e o `wan_2.1_vae` que já existiam.
- Ligar/desligar: Estúdio › 🤖 Piloto automático › "Cenas animadas por vídeo"
  (`comfyui_animate_scenes` no config: 0 desliga, N cenas, -1 todas).
- Anima o gancho e as cenas mais longas; as outras ficam com o movimento de câmera.
  ~3 min por cena numa RTX 3070 (6 cenas ≈ 18 min a mais por vídeo).
- Os clipes ficam em `storage/tasks/<tarefa>/anim/` e são reaproveitados no re-render.
- Se o ComfyUI estiver fora do ar ou uma cena falhar, ela sai como imagem parada.
- Código: `app/services/scene_animator.py` (fluxo do ComfyUI) e `app/services/slideshow.py`.

## Imagens da wiki do anime (Fandom)

O pesquisador agora usa a wiki Fandom de cada anime (`<nome>.fandom.com`, sem chave)
para buscar imagens ligadas ao tema do roteiro:

- **Coisas do universo do anime** (lugar, arco, batalha, navio, objeto, poder, episódio):
  imagem oficial da página + um quadro de episódio ou capa de capítulo em que aparece.
  Entram na coleção como tipo `cena` (arquivos `c_*.jpg`).
- **Personagem já existente** citado no roteiro: ganha uma 2ª imagem `"<Nome> (anime)"`
  (o retrato do AniList continua).
- **Personagem novo**: imagem da wiki; se não houver, AniList.
- **Coisa real que também existe no anime** (ex.: Klabautermann): imagem da Wikipédia +
  `"<Nome> (anime)"`.

São imagens paradas (o Content ID do YouTube compara vídeo e áudio, não imagens).
A wiki de cada anime é descoberta sozinha e fica em cache em
`storage/local_videos/anime/wikis.json` (edite lá se ele achar a errada).
Código: `app/services/fandom.py` e `app/services/researcher.py`.

## Vídeo longo (horizontal, ~10 min)

Formato ensaio em lista: gancho → 10 a 13 pontos numerados (cada um vira capítulo do
YouTube) → conclusão. Código: `app/estudio/longform.py`.

- **Pauta**: escolha "Vídeo longo" na aba Pauta, ou deixe o piloto automático gerar
  1 por semana (aba 🤖 Piloto automático › Vídeo longo semanal: dia de produzir, dia/hora de publicar).
- **Pesquisa**: lê até 7 páginas da wiki do anime antes de escrever (fatos e episódios certos).
- **Narração**: em partes de ~2,5 min (menos pedidos ao Gemini); parte recusada é refeita
  seção por seção; se ainda falhar, o vídeo inteiro usa a voz reserva.
- **Cenas**: trechos dos episódios em `storage/episodios/<anime>/` (aba 📼 Episódios),
  localizados pela legenda (arquivo ao lado, embutida no mkv ou transcrição Whisper) e
  cortados sem áudio; o resto vira imagem (quadro do episódio na wiki, coleção, pesquisa).
- **Saída**: 1920x1080, música de fundo baixa, descrição com capítulos/fontes/créditos e
  miniatura (`miniatura.jpg`, enviada ao YouTube se o canal for verificado por telefone).
- **Publicação**: só YouTube, no horário semanal configurado, pela publicação direta.

## Explicativo 3D (aba 🧊 do Estúdio)

Curiosidades de qualquer assunto (não só anime) com cenas 3D feitas no Blender do PC.

- **Na aba 🧊 Explicativo 3D** você define tudo: tema (ou "Sugerir temas" de qualquer assunto),
  notas de pesquisa (vazio = Wikipédia), LLM do roteiro (local/Ollama ou o principal), voz
  (vazio = a voz do canal), qualidade (final ou rápida) e música. O LLM escreve o roteiro e você
  edita cada fala, as cenas 3D e os letreiros numa tabela antes de mandar para a produção.
- **Produção:** o worker do Estúdio (Docker) narra, planeja e pede o render ao PC; o serviço
  `explicador-render` (systemd do usuário, `~/.config/systemd/user/explicador-render.service`)
  roda o Blender (flatpak) na GPU, ou na CPU se ela estiver ocupada, e o worker monta o vídeo.
  A aba Produção mostra o andamento e as miniaturas das cenas prontas.
- Depois segue o fluxo normal: Revisão → Agenda → publicação.
- Cenas disponíveis: `app/explicador/blender/tomadas.py` (estilhaço, chuva, rota, caixa_cai,
  macro_madeira, movel, despejo, carimbo, praia, pergunta). Assets CC0 em
  `storage/explicador/assets` (Poly Haven + graneleiro da Innerscene).
- Comandos: `systemctl --user status explicador-render`; log em `storage/explicador/renderizador.log`.

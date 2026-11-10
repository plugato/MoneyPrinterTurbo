# Ferramentas pessoais (branch `personalizado`)

Rodam **dentro do container** (`docker cp` + `docker exec moneyprinterturbo-api python ...`).

- `anime_imagens.py`: baixa capas e personagens do AniList para cada tema e monta
  quadros verticais 1080x1920 com fundo desfocado em `storage/local_videos/anime/<tema>/`.
  Edite o dicionário `TEMAS` para novos animes. Gera `index.json` com a lista de imagens.
- `youtube_upload.py lote.json`: publica vídeos prontos no YouTube via Upload-Post
  (perfil `default`, canal anime_shorts). `lote.json` = lista de
  `{"id": task_id, "title", "desc", "tags"}`. Público, não infantil.

Para usar as imagens num vídeo: `video_source = "local"` e `video_materials` com
`{"provider": "local", "url": "<caminho da imagem>"}` para cada imagem.

## Voz
`config.toml`: `voice_name = "gemini:Leda-Youthful"`, `gemini_tts_model_name =
"gemini-3.1-flash-tts-preview"` e `gemini_tts_style_prompt` (sotaque japonês/anime).
O `voice.py` confere o início de cada narração (transcrição) e refaz se a
instrução tiver sido lida em voz alta; se a cota de um modelo acabar (10/dia),
tenta o próximo de `gemini_tts_fallback_models`.

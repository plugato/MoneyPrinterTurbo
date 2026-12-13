# Shion (紫苑) · narradora do canal **Ne, Shion!**

**Nome:** Shion, que em japonês é o nome do áster roxo (紫苑), a flor que ela usa no cabelo.
O nome, a flor e a paleta vêm da mesma ideia: tudo nela é roxo.

## Quem é
- Japonesa que mora no interior do Paraná, terra de muita colônia japonesa. Aprendeu português vendo
  anime legendado com os amigos brasileiros. Por isso fala com **sotaque japonês leve**,
  que é a voz do canal (Gemini `Leda-Youthful`, estilo do `config.toml`).
- Fã curiosa, que conta para você o que descobriu, como uma amiga, nunca como professora.
- Bordão: *"Ne, você sabia?"* (*ne* é o "ei / né?" japonês). Entra sozinho no começo de toda narração (shorts, longos e explicativos; `app/estudio/bordao.py`, desliga com `estudio_bordao = false`).

## Personalidade
- **Animada e confiante:** fala do assunto como quem achou uma fofoca boa e mal pode esperar para contar.
- **Sapeca:** dá piscadinhas, faz cara de "eu sei de uma coisa", e termina deixando mistério no ar.
- **Curiosa:** inclina a cabeça quando aparece uma pergunta ou um detalhe estranho.
- **Nunca assustada nem chorosa:** até quando fala com a boca aberta, ela sorri.

| Momento do vídeo | Expressão | Jeito |
|---|---|---|
| Gancho / frase com "!" | animada (olhos brilhando) | balança mais, pulo grande |
| Contexto / consequência | explicando (sorriso confiante, dedo levantado) | leve aceno |
| Detalhe / frase com "?" | curiosa | cabeça inclinada 6° |
| Virada | sapeca (piscadinha, língua) | inclina para o outro lado |
| Checagem | pensando (mão no queixo) | — |
| O que é real | feliz | — |
| Pergunta final | mistério (dedo no rosto, sorriso de canto) | — |

## Traços visuais (não mudar)
| Traço | Detalhe |
|---|---|
| Cabelo | **chanel ondulado** na altura do queixo, **lavanda pastel** que vira **violeta vivo** nas pontas, franja de lado e **uma antena longa (ahoge)** |
| Presilhas | **duas estrelas douradas de 4 pontas** do lado direito dela (à esquerda de quem olha) |
| Flor | **raminho de lavanda/áster** do outro lado |
| Marca | **brilho roxo de 4 pontas** na bochecha, sob o olho |
| Olhos | violeta, cílios longos |
| Roupa | **moletom índigo-escuro largo** com cordões brancos |
| Acessórios | **fone roxo e branco** no pescoço, gargantilha preta com **pingente de estrela dourada** |

## Paleta
| Cor | Hex | Uso |
|---|---|---|
| Noite | `#0b0a28` | fundos escuros |
| Índigo | `#3d2c70` | moletom, sombras |
| Violeta | `#51407f` | cor principal da marca |
| Lavanda | `#9c78bc` | destaques, pontas do cabelo |
| Lilás | `#c8acd6` | cabelo, textos claros |
| Névoa | `#e7dff6` | fundo claro |
| Dourado | `#d4a640` | acento (estrelas): só em detalhes |

## Arquivos
- `oficial.png`: design de referência (seed 901205279, variação v05, ver `oficial.json`).
- `perfil.png` / `perfil_redondo.png`: foto do canal (YouTube e Instagram).
- `folha/`: expressões e poses (animada, explicando, curiosa, sapeca, neutra, pensando, feliz, mistério; falando e surpresa ficam fora do uso automático; corpo inteiro, estúdio).
- `sprites/`: recortes para o vídeo (`ferramentas/avatar_sprites.py`).
- `paleta.png`: faixa de cores.
- `antigo-v03/`: o primeiro design (cabelo longo), guardado só como histórico.

## Gerar mais
Precisa do ComfyUI ligado (`systemctl --user start comfyui`):

    python3 ferramentas/avatar.py livre "sitting on a bench, cherry blossoms, spring, upper body" 4
    python3 ferramentas/avatar.py folha resource/avatar/oficial.png

As tags fixas que definem a personagem estão em `PERSONAGEM`, dentro de `ferramentas/avatar.py`.
O modelo é o Animagine XL 4.0 (licença OpenRAIL++, que permite uso comercial), salvo em
`/media/ancalagon/DEV/AI-models/checkpoints` com um link para o ComfyUI.

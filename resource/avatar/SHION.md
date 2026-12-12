# Shion (紫苑) · narradora do canal

**Nome:** Shion, que em japonês é o nome do áster roxo (紫苑), a flor que ela usa no cabelo.
O nome, a flor e a paleta vêm da mesma ideia: tudo nela é roxo.

## Quem é
- Japonesa que mora em São Paulo, no bairro da Liberdade. Aprendeu português vendo
  anime legendado com os amigos brasileiros. Por isso fala com **sotaque japonês leve**,
  que é a voz do canal (Gemini `Leda-Youthful`, estilo do `config.toml`).
- Fã curiosa, que conta para você o que descobriu, como uma amiga, nunca como professora.
- Bordão sugerido para os ganchos: *"Ne, você sabia...?"* (*ne* é o "né?" japonês). Usar só de vez em quando.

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
- `folha/`: expressões e poses (neutra, falando, surpresa, pensando, feliz, mistério, corpo inteiro, estúdio).
- `paleta.png`: faixa de cores.
- `antigo-v03/`: o primeiro design (cabelo longo), guardado só como histórico.

## Gerar mais
Precisa do ComfyUI ligado (`systemctl --user start comfyui`):

    python3 ferramentas/avatar.py livre "sitting on a bench, cherry blossoms, spring, upper body" 4
    python3 ferramentas/avatar.py folha resource/avatar/oficial.png

As tags fixas que definem a personagem estão em `PERSONAGEM`, dentro de `ferramentas/avatar.py`.
O modelo é o Animagine XL 4.0 (licença OpenRAIL++, que permite uso comercial), salvo em
`/media/ancalagon/DEV/AI-models/checkpoints` com um link para o ComfyUI.

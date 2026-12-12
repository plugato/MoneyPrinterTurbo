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
| Cabelo | longo e cacheado, **lavanda pastel** que escurece para violeta e azulado nas pontas, franja de lado e **uma antena (ahoge)** |
| Flor | cacho de **áster roxo** preso do lado esquerdo da cabeça |
| Marca | **estrela roxa** na bochecha, sob o olho direito |
| Olhos | violeta, cílios longos |
| Roupa | **moletom roxo-escuro largo** com cordões lilás |
| Acessórios | **fone branco** no pescoço, gargantilha preta, **pingente de estrela dourada** |

## Paleta
| Cor | Hex | Uso |
|---|---|---|
| Índigo noite | `#271f3f` | fundos, moletom |
| Violeta | `#67528b` | cor principal da marca |
| Lavanda | `#9a8ac7` | destaques e bordas |
| Lilás claro | `#d9c7ef` | cabelo, textos claros |
| Névoa | `#f3eff7` | fundo claro |
| Dourado | `#f5c542` | acento (estrela): só em detalhes |

## Arquivos
- `oficial.png`: design de referência (seed 1020325757, ver `oficial.json`).
- `perfil.png` / `perfil_redondo.png`: foto do canal (YouTube e Instagram).
- `folha/`: expressões e poses (neutra, falando, surpresa, pensando, feliz, mistério, corpo inteiro, estúdio).
- `paleta.png`: faixa de cores.

## Gerar mais
Precisa do ComfyUI ligado (`systemctl --user start comfyui`):

    python3 ferramentas/avatar.py livre "sitting on a bench, cherry blossoms, spring, upper body" 4
    python3 ferramentas/avatar.py folha resource/avatar/oficial.png

As tags fixas que definem a personagem estão em `PERSONAGEM`, dentro de `ferramentas/avatar.py`.
O modelo é o Animagine XL 4.0 (licença OpenRAIL++, que permite uso comercial), salvo em
`/media/ancalagon/DEV/AI-models/checkpoints` com um link para o ComfyUI.

# Game Hub — biblioteca, filtros e Modo jogo por jogo

O Game Hub (`device/nx591j/v9/src/nura_gamehub.py`) é um catálogo
honesto do que está instalado no aparelho. Nada é instalado,
baixado ou criado pelo hub.

## Filtros da biblioteca

- **Todos** — tudo que foi detectado.
- **Nativos** — jogos Linux instalados (`.desktop` com
  `Categories=Game`), incluindo engine aberta compilada para
  ARM64.
- **Ports de PC** — só aparece o que está instalado de verdade
  como port: `.desktop` declarando `X-NurArm-Source=port`
  (convenção de empacotamento de port com engine aberta) ou
  `Exec` passando por camada de tradução conhecida
  (wine/box64/box86/proton/lutris) ou alvo `.exe`/`.bat`.
- **Emuladores** — ROMs encontradas com emulador instalado.

Jogo de PC fechado (Windows x86, ex.: NFSU2) **não vira nativo**
por botão nem por categoria: sem engine aberta/reimplementação
ou camada de tradução instalada e validada no aparelho, ele
simplesmente não aparece no hub. Viabilidade é título a título,
sem promessa — tradução x86→ARM num Snapdragon 653 tende a ser
pesada para corrida 3D, e isso só o teste físico prova.

## Botão "Modo jogo" por jogo

Cada card tem um toggle **Modo jogo: ligado/desligado**, nascendo
desligado. Ao jogar com ele ligado:

1. O hub pede `start` ao serviço `nura-game-mode` (o mesmo do
   cartão no Control Center, PR #43): governor `performance`
   nas CPUs, com restauração exata dos governors anteriores.
2. O processo do jogo sobe com prioridade (wrapper
   nice/ionice do shell). Sem privilégio, o nice negativo é
   recusado pelo kernel e o jogo abre mesmo assim — degrada,
   nunca pede sudo, nunca falha por prioridade.
3. Ao sair do jogo (callback `on_exit` do shell), o hub pede
   `stop` e o serviço restaura os governors. Falha de
   lançamento restaura na hora. Se o modo já estava ligado pelo
   Control Center, o hub não desliga na saída.

### Travas que continuam valendo (sem exceção)

| Trava | Efeito |
|---|---|
| Temperatura ≥ 55 °C para ligar | serviço recusa; hub mostra o motivo e pergunta se quer jogar **sem** modo jogo |
| Temperatura ≥ 60 °C ligado | serviço desliga e restaura sozinho; nunca religa sozinho |
| Bateria < 30% sem carregador | serviço recusa; mesmo fluxo de escolha |
| Serviço fora do ar | hub avisa indisponível; mesmo fluxo de escolha |

Nunca é forçado: recusou, o dono decide jogar sem ou cancelar.

## O que "dedicar RAM/CPU/GPU" significa de verdade

- **CPU**: governor `performance` enquanto o jogo roda +
  prioridade de processo (nice/ionice). É o que o hardware
  permite dedicar sem privilégio geral.
- **RAM**: não existe reserva física exclusiva de RAM para um
  processo no Linux sem tirar do resto do sistema. O que o hub
  faz é mostrar a **RAM livre real** (MemAvailable) na faixa de
  estado e dar prioridade ao jogo; ele não fecha aplicativos do
  dono por conta própria.
- **GPU/aceleração**: o botão não liga a GPU — isso é device
  tree/imagem de boot, candidata própria com bateria cheia,
  rollback e OK separado. A faixa de estado mostra GPU
  presente/ausente e aceleração real (`graphics_status`); sem
  GPU na build, o modo jogo é CPU + prioridade, e a tela diz
  isso sem fingir.

## Faixa de estado

Na biblioteca, sempre visível: estado do modo jogo, governor
atual, temperatura, RAM livre, GPU presente/ausente e
aceleração. Campo sem leitura mostra "sem leitura", nunca um
número inventado. Atualiza a cada ~2 s na aba Biblioteca.

## O que só o aparelho valida

Governor/temperatura sob jogo real, ganho de fps, prioridade
aplicada no NX591J, comportamento com a GPU ligada numa
candidata futura e qualquer port específico rodando. Teste
simulado prova o fluxo (ligar/recusar/restaurar), não o
desempenho físico.

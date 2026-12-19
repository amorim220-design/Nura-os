# Modo jogo — alto desempenho com trava térmica

Cartão **Modo jogo** no Control Center, para jogos nativos Linux.

## O que faz

- Liga o governor `performance` nas CPUs online e restaura
  exatamente os governors anteriores ao desligar.
- Mostra o estado real da GPU: `gpu=on` só com o nó da Adreno
  habilitado no device tree **e** o render node DRM presente
  (`nura_gpu`). Render node sozinho não conta: o display msm
  registra um mesmo com a GPU `disabled` no DT, e era isso que
  fazia o `gpu=on` mentir. Este serviço **não liga a GPU** — isso é device
  tree/imagem de boot, com validação física própria (bateria
  cheia, rollback à mão, OK separado). Sem GPU, o modo jogo é
  CPU e o cartão diz isso, sem fingir.
- Nasce desligado a cada boot. Habilitar a unidade não muda
  governor nenhum; quem liga é o toque do dono.

## Travas de segurança (sem exceção)

| Trava | Limite | Efeito |
|---|---|---|
| Temperatura para ligar | ≥ 55 °C | recusa (`blocked superaquecido`) |
| Temperatura ligado | ≥ 60 °C | desliga e restaura sozinho; nunca religa sozinho |
| Bateria | < 30% sem carregador | recusa (`blocked bateria-baixa`) |
| Governor | sem `performance` disponível | recusa (`blocked sem-governor-performance`) |
| Escrita parcial | qualquer CPU recusar | desfaz tudo, estado `error`, nunca `live` parcial |
| SIGTERM | parada do serviço | restaura os governors anteriores |

Os limites seguem os cortes térmicos já usados no LD36
(55/60/65 °C) e a lição do bootloop de 17/12/2026 com GPU e
bateria baixa: desempenho nunca vale um aparelho que não volta.

## Fronteira de privilégio

O serviço roda como root só porque `scaling_governor` exige. O
desktop continua `dev`, sem sudo geral: fala três comandos fixos
(`status`/`start`/`stop`) num socket Unix `0660` com peercred
(root, o próprio serviço e o uid do desktop).

## O que só o aparelho valida

Governor real nas CPUs do NX591J, temperatura sob jogo, ganho de
fps, comportamento com a GPU ligada numa candidata futura e o
cartão na tela. Nada disso é provado por teste simulado.

## No Game Hub

O mesmo serviço é acionado pelo toggle **Modo jogo** de cada
jogo no Game Hub (liga ao jogar, restaura ao sair, recusa com
motivo e escolha de jogar sem). Detalhes, filtros
Nativos/Ports de PC/Emuladores e limites honestos de
RAM/GPU/ports em `docs/GAME-HUB.md`.

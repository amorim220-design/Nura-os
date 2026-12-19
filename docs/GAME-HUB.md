# Game Hub — biblioteca, filtros e Modo jogo por jogo

O Game Hub (`device/nx591j/v9/src/nura_gamehub.py`) é um catálogo
honesto do que está instalado no aparelho. Nada é instalado nem
baixado pelo hub; a única escrita é o log próprio
`/run/nura/gamehub.log` (tmpfs, teto de 256 KiB, legível pelo
`dev`, padrão do LD36) com o resumo de cada varredura e o motivo
de cada erro — sem journal no boot, o erro não se perde. Erro
também fica visível no rodapé do hub, com o motivo (ex.: serviço
de modo jogo fora, cpufreq ausente, shell recusou o comando).

Biblioteca sem jogo instalado diz o motivo na tela: nenhum
`.desktop` com `Categories=Game` foi encontrado (apps de sistema
não são jogos), como um jogo passa a aparecer (pacote do sistema
com `.desktop` em `/usr/share/applications` ou
`~/.local/share/applications`, `Exec` existente) e que o filtro
Ports web é catálogo, não instalação.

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
- **Ports web** — catálogo de ports pesados de navegador
  (WebAssembly), com selo de tecnologia por jogo (ver abaixo).
- **Emuladores** — ROMs encontradas com emulador instalado.

Jogo de PC fechado (Windows x86, ex.: NFSU2) **não vira nativo**
por botão nem por categoria: sem engine aberta/reimplementação
ou camada de tradução instalada e validada no aparelho, ele
simplesmente não aparece no hub. Viabilidade é título a título,
sem promessa — tradução x86→ARM num Snapdragon 653 tende a ser
pesada para corrida 3D, e isso só o teste físico prova.

## Ports pesados de navegador (filtro "Ports web")

Catálogo verificado na web em 18/12/2026. Selos por card:
tecnologia (**WebGL 2** ou **WebGPU**), arquivos da própria
cópia quando exigidos, toque/controle quando há. Nenhum jogo
comercial é embutido ou baixado pelo hub, e nenhum fps é
prometido.

| Jogo | Selo | No Nubia |
|---|---|---|
| GTA Vice City (reVC web) | WebGL 2, arquivos da sua cópia, controle | caminho com GPU ligada; página pede a pasta do seu GTA de PC |
| Super Mario 64 (web) | WebGL 2, toque, controle | caminho com GPU ligada; assets regenerados, sem ROM |
| Zelda: Ocarina of Time (web) | WebGL 2, toque, controle | caminho com GPU ligada; assets regenerados, sem ROM |
| Half-Life / CS 1.6 (webXash) | WebGL 2, arquivos da sua cópia, teclado e mouse | caminho com GPU ligada; pede pasta `valve`/`cstrike` da sua cópia |
| GTA San Andreas (WebAndreas) | WebGL 2, arquivos da sua cópia, sem URL | port existe, mas o hospedado serve os dados do jogo: sem link, só build próprio com a sua cópia |
| NFS Underground (2003) | WebGPU c/ fallback WebGL 2, toque, controle, sem URL | fallback WebGL 2 teria caminho, mas o site serve os dados do jogo: sem link |
| NFS Underground 2 (Revived) | WebGPU, fora no Nubia, futuro | só WebGPU; Adreno 510 sem Vulkan aberto (Turnip é Adreno 6xx+) |
| NFS Most Wanted (web) | WebGPU, fora no Nubia, futuro | idem |
| Crash Bandicoot (original) | sem port de navegador | não existe port real; sites que mostram são emulador de PS1 |

Regra de URL: só entra link de página pública do port que pede
os arquivos da cópia do dono ou usa assets regenerados
(clean-room). Página que serve os dados do jogo comercial não
vira link — a entrada fica no catálogo sem URL, com o motivo no
card. Os ports são projetos de fãs, sem afiliação com as
detentoras; o reVC já sofreu DMCA da Take-Two (2021), então
página pode sair do ar sem aviso.

Estado real: na build atual, com a GPU desligada, abrir um port
WebGL 2 cai para renderização por software na CPU e trava — o
card e a confirmação avisam isso antes de abrir. Com a GPU
ligada (candidata própria, bateria cheia e OK separado), WebGL 2
tem caminho via Freedreno/GLES. WebGPU continua fora neste
aparelho; é item para aparelho futuro com Vulkan aberto. O
toggle Modo jogo vale igual para port web (CPU + prioridade,
travas térmicas/bateria do serviço; fechar a janela restaura).

### Janela de jogo (como o port abre)

Port web não tem `launch_cmd` e não abre como comando solto no
perfil padrão. O hub pede `shell.open_web_game(url, title)` ao
desktop, que reaproveita a janela Chromium embutida
(`ChromiumEmbedApp` parametrizada com `url`/`app`/`maximized`):

- **Janela NurArm maximizada**, com `--app=<url>` (sem abas nem
  barra de endereço) e os controles do shell (fechar, minimizar,
  restaurar). Não é `--start-fullscreen` do Chromium, que
  brigaria com a adoção/posicionamento X11 do desktop.
- **Sem dedup**: cada port abre janela, processo e perfil
  próprios e coexiste com o navegador comum e com outro jogo. A
  adoção da janela X é pelo `_NET_WM_PID` do processo lançado
  (`Clients.find`), não só pela classe — é o PID que separa as
  janelas Chromium simultâneas.
- **Perfil descartável** por janela (tmpfs, apagado ao fechar,
  cache de disco/mídia com teto de 32/16 MiB): sem processo
  singleton reutilizando flags velhas e sem estado de GPU
  gravado de sessão anterior. Em troca, **saves, login e
  permissão da pasta do jogo não persistem** ao fechar — a
  confirmação de abertura avisa isso antes. Como o `HOME` é o
  próprio perfil, o cache de shaders da Mesa também nasce/morre
  com ele (recompila ao reabrir); a poda de cache do overlay
  (`nura-cache-limpeza`, teto de 64 MiB) segue valendo para o
  perfil padrão legado e para o cache Mesa do `HOME` do dev.
- **Mesmas flags do navegador embutido**: escala, ambiente
  mínimo, sandbox quando há evidência (helper/userns; senão
  `--no-sandbox` avisado no log) e, atrás da chave
  `NURA_CHROMIUM_GPU=on` (desligada por padrão), o backend
  ANGLE/GLES `--use-gl=angle --use-angle=gles-egl` +
  `--enable-gpu-rasterization --ignore-gpu-blocklist`, sem
  Vulkan/SwiftShader (Adreno 510 sem Vulkan aberto). Sem a
  chave, `--disable-gpu` como no navegador. A chave não liga a
  GPU — só prepara o caminho para a sessão de validação com a
  GPU ligada no DT.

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
3. Ao sair do jogo (callback `on_exit` do shell; no port web,
   fechar a janela de jogo), o hub pede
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
  presente/ausente e aceleração real (`graphics_status`, leitura
  DT + render node do `nura_gpu` — card/conector do display não
  prova GPU); sem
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

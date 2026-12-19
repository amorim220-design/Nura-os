# LD36 · adaptador de espelhamento

Implementação experimental em Python da sessão Mirror v2 para Linux. O [diagnóstico Android](https://github.com/amorim220-design/NURA-LD36-Diagnostic) continua em projeto separado. A proposta para Linux usa o adaptador como host e o celular como periférico. O teste no NX591J confirmou os pedidos AOA do adaptador.

| Módulo | Responsabilidade | Ensaios registrados |
|---|---|---|
| [aoa.py](aoa.py) | Sequência Android Open Accessory e confirmação explícita de reenumeração simulada | 6 |
| [mirror.py](mirror.py) | Negociação SYNC e STAR, heartbeat, controle de tempo e pacotes H.264 Annex-B | 6 |
| [stream.py](stream.py) | Entradas fragmentadas, escritas parciais, limite da fila e desconexão | 5 |
| [stream_ep0.py](stream_ep0.py) | Modelo binário FunctionFS e passagem do controle para o fluxo de dados | 4 |

Os 21 testes em memória exercitam mensagens sintéticas, incluindo fragmentação em todas as posições da negociação. O simulador não abre portas, não captura a tela nem configura o controlador USB. Os vetores H.264 testam o enquadramento, sem comprovar decodificação.

A [especificação AOA](https://source.android.com/docs/core/interaction/accessories/aoa) indica pedidos 51, 52 e 53 em decimal. Em hexadecimal são 0x33, 0x34 e 0x35. Os modelos de identificação usados no teste vêm da investigação do aplicativo e podem divergir do dongle real.

O build V9 contém usb_f_fs como módulo. Ele não foi encontrado no ramdisk da v5. As fontes locais de FunctionFS sugerem a possibilidade de receber pedidos de dispositivo antes de SET_CONFIGURATION usando ALL_CTRL_RECIP e CONFIG0_SETUP. A leitura do endpoint de controle deve começar antes de ENABLE. O modelo exige concluir o status de START antes da reenumeração.

## Ensaio físico de 15/12/2026 no NX591J

O perfil USB de manutenção recusou GET_PROTOCOL. Com FunctionFS temporário, o adaptador enviou seis campos sem NUL final. O ensaio normalizou o terminador, validou a identidade esperada e recebeu START. Após a reenumeração, o LD36 enviou SYNC versão 3 e STAR antes da confirmação. A resposta ao SYNC recíproco permitiu receber o ACK.

O teste com barras completou 30 quadros após habilitar a leitura simultânea do canal de retorno. A primeira transmissão X11 acompanhou o movimento, com a barra de tarefas à direita. O ângulo VDAT de 90° corrigiu a orientação. Com MIT-SHM, libyuv e OpenH264, o Nubia enviou 180 quadros em 30,3 segundos a 1280 × 720. O usuário confirmou melhora visual. A taxa de exibição na TV não foi medida.

### Limites da prévia

- **trial_ep0.py** troca temporariamente o perfil USB e pode cortar o acesso de manutenção. O teste usou acesso independente e temporizador externo de restauração. Ambos são necessários. O perfil ACM/NCM voltou ao final.
- **bars_trial.py** depende de uma amostra sintética local não distribuída.
- **screen_source.py** captura a tela inteira. **screen_link.py** transmite o conteúdo visível. Use apenas com consentimento e em uma TV de confiança. A cópia pública exige LD36_DESKTOP_UID fornecido pelo administrador em lugar da conta local do ensaio. Essa adaptação não foi testada no aparelho.
- O material documenta um protótipo em RAM. O lançador e o temporizador não estão incluídos. Os ensaios seguintes usaram um controlador temporário.

## Prévia física no NX591J em 15/12/2026

Em RAM, um perfil USB temporário com FunctionFS completou a negociação. A TV mostrou barras de teste e depois o Desktop em movimento. A rotação de 90° colocou a barra de tarefas embaixo. O usuário conseguiu iniciar e parar pelo botão flutuante e percebeu letras mais nítidas com redução bilinear para 720p. O emissor enviou 663 quadros em 113,78 s (5,83 fps). A taxa mede o envio, sem medir a latência na TV. A comparação com 1080p ocorreu apenas no codificador local.

O botão [tv_control.py](tv_control.py) compartilha a tela inteira quando ligado ao serviço experimental. Feche conteúdo privado antes de transmitir. Esta seleção pública inclui o cliente X11 e dois testes com serviço simulado, ambos aprovados. O lançador da sessão, a configuração privada e o serviço de controle USB permanecem no laboratório. O cliente isolado indica indisponibilidade. O cartão do Control Center ainda precisa de validação física.

## Áudio e Bluetooth

O ensaio [audio_pcm.py](audio_pcm.py) em processo separado no Nubia verificou 1.920 bytes sintéticos em um pipe ALSA privado (480 quadros estéreo S16_LE a 48 kHz). Não houve captura de aplicativos ou reprodução na TV. O ALSA não enumerou placa física nessa sessão.

Com módulos V9 e BlueZ temporários, o controlador pediu o endereço público de fábrica. Após conferir e aplicar o registro do próprio aparelho, o rádio ligou em BR/EDR. O Wi-Fi permaneceu ativo. A primeira busca em espera terminou sem detectar o receptor de áudio. A persistência da configuração é desconhecida. Não reutilize dados de outro aparelho.

## Verificações locais

Em Linux com Python 3.10 ou superior, execute cada comando em processo separado a partir da raiz do repositório. O segundo requer libasound e configura o ALSA apenas dentro do processo.

```sh
python3 -B components/ld36/tv_control_test.py
python3 -B components/ld36/audio_pcm.py
```

## Vídeo e áudio do navegador no aparelho

Duas interrupções coincidiram com erro de alinhamento no controlador USB. No kernel V9, o FunctionFS usa buffers dispersos acima de uma página. Limitar as escritas a 4096 bytes preservou a resolução de 720p. A sessão seguinte ultrapassou 16 minutos e terminou pelo botão. A taxa de envio ficou próxima de 6 fps. O teste não mede os quadros exibidos pela TV.

Com o vídeo ativo, o Nubia encontrou o receptor. O usuário ouviu primeiro um tom e depois o som do Chromium na TV. A [prévia de áudio](chromium_audio.md) usa PulseAudio isolado e BlueALSA com A2DP SBC. A saída de vídeo e o áudio foram ativados separadamente neste ensaio.

## Controle combinado em avaliação

O botão inferior **TV + som** solicita espelhamento e áudio de todas as abas. O botão superior continua disponível para compartilhar apenas a tela. Feche conteúdo privado e use uma TV de confiança. A nova variante inclui [controle](tv_combined.py), [reconexão ao receptor selecionado](audio_reconnect.py) e [captura adaptativa](screen_adaptive.py). A captura desce em degraus 6→4→2 fps sob CPU ocupada em pelo menos 90% e volta um degrau após três amostras de até 78%; a temperatura limita continuamente (≥55 °C: 4 fps, ≥60 °C: 2 fps, ≥65 °C: 1 fps, com histerese de 3 °C). No modo contínuo, quadro estático por hash amostrado pula escala/conversão/encode, com quadro de atualização a cada 2 s. O perfil STAR limita fps/bitrate quando o chamador informa `LD36_STAR_FPS`/`LD36_STAR_BITRATE`, sem elevar os tetos locais. A resolução continua em 720p. Ganho real de CPU/temperatura só o aparelho valida. As escritas USB passam por um escritor central ([usb_write.py](usb_write.py)): chunks de até 4096 bytes, fd não bloqueante, deadline por quadro e dreno do heartbeat entre chunks. A reconexão Bluetooth resolve os arquivos da sessão por caminho absoluto (`LD36_SESSION_DIR` ou o cwd de lançamento), tem deadline global e só faz o primeiro pareamento com confirmação explícita `LD36_ALLOW_FIRST_PAIR=1` no ambiente do servidor de áudio; receptor já pareado reconecta sem isso.

Em Linux, os três testes do áudio e os sete testes adicionais do controle, seleção de receptor e cadência passaram em simulação. Eles não exigem um aparelho.

```sh
python3 -B components/ld36/chromium_audio_test.py
python3 -B components/ld36/combined_test.py
```

## Resultado do botão combinado em 15/12/2026

Partindo da transmissão parada, o usuário tocou apenas em **TV + som** e confirmou a imagem e o áudio do Chromium na TV. A saída do navegador estava ativa em estéreo a 44,1 kHz. O transporte Bluetooth voltou a funcionar em SBC a 48 kHz. O ensaio ocorreu na mesma sessão do sistema, sem retirada do cabo ou reinicialização.

Em duas janelas consecutivas de seis segundos, a CPU ocupada ficou em 98,9% e 99,5%. O emissor registrou aproximadamente 4,08 e 3,91 fps a partir das marcas de progresso. As leituras térmicas foram 54 e 55 °C. A redução de cadência ocorreu, mas a CPU continuou saturada. O conteúdo não foi controlado para comparação. Em uma amostra separada havia quatro CPUs lógicas online. Investigar primeiro a carga do Chromium e do Xorg.

Os fontes documentam o experimento. O pacote público não inclui a identidade do receptor, o perfil do navegador, os lançadores privados ou a configuração de boot. Faltam medir sincronismo, comparar CPU com o mesmo vídeo, verificar a recuperação após retirada do cabo e validar persistência.

## Autenticação do receptor (A7)

A identidade AOA é constante e pública: qualquer host que replique AOA/Mirror receberia tela e áudio. O módulo `auth.py` adiciona pareamento e desafio-resposta no lado NurArm, sem mudar os pacotes de vídeo/áudio:

- **Pareamento:** `python3 auth.py pair <receiver-id>` gera um segredo de 32 bytes guardado em arquivo `0600` (`/var/lib/nura/ld36-pairing.json`, ou `LD36_PAIRING_FILE`). `rotate` troca o segredo, `revoke` apaga o pareamento, `status` mostra a fingerprint.
- **Desafio-resposta:** após o ACK do SYNC e antes do STAR, o NurArm envia um pacote `AUTH` com nonce fresco de 16 bytes; o receptor responde `HMAC-SHA256(segredo, "NURA-LD36-AUTH1" || receiver-id || nonce || magic da sessão)`. Verificação em tempo constante, nonce de uso único e uma só tentativa por sessão: resposta capturada não serve para replay, e STAR antes do AUTH é recusado.
- **Política `LD36_AUTH`:** `required` exige receptor pareado; `compat` mantém o fluxo legado **com aviso explícito** de receptor não autenticado; `off` desliga para laboratório. O padrão atual é `compat`.

- **Lado receptor (referência):** `receiver_auth.py` é a implementação de referência do receptor — parser estrito do desafio, resposta HMAC e provisionamento por bundle. Fluxo: `python3 auth.py pair <receiver-id>` no NurArm, `python3 receiver_auth.py export > bundle.json` (contém o segredo: transferir fora de banda e apagar depois), `python3 receiver_auth.py import bundle.json` no receptor (valida checksum/fingerprint, guarda `0600`). `receiver_auth.py answer <challenge-hex>` serve para bring-up do firmware. Rotacionar no NurArm invalida bundles antigos.
- **Serviço:** as unidades `nura-ld36` fixam `LD36_AUTH=compat` + `LD36_PAIRING_FILE=/var/lib/nura/ld36-pairing.json` explicitamente; virar `required` é drop-in do dono após parear um receptor com suporte a AUTH — o padrão não muda sozinho porque quebraria o adaptador atual.

**Limite honesto:** o adaptador LD36 atual **não implementa** o pacote AUTH — falta suporte no firmware/app do receptor para guardar o segredo provisionado e responder ao desafio. Os dois lados estão prontos e testados em loopback sem receptor físico (`AuthE2ETest`: bundle → receptor de referência → handshake Mirror até streaming; bundle adulterado, receptor errado, replay e rotação recusados); a autenticação de ponta a ponta **no hardware** só existe quando o receptor suportar AUTH, e aí o padrão deve virar `required`. Até lá, trate a TV como não autenticada: feche conteúdo privado antes de transmitir.

## Achados baixos B6–B9 (auditoria de 16/12/2026)

- **B6 (privilégio do sink):** o sink ALSA (`play`) e o filho de reconexão não herdam mais o ambiente do serviço: só `HOME`, `PATH` fixo, `LANG` e a allowlist que o BlueALSA/ALSA lê (`ALSA_CONFIG_PATH`, `ALSA_CONFIG_DIR`, `DBUS_SYSTEM_BUS_ADDRESS`, `LD36_SESSION_DIR`, `LD36_ALLOW_FIRST_PAIR`). Usuário dedicado é opt-in via `LD36_SINK_UID`/`LD36_SINK_GID` (ambos, não-root, alcançáveis do euid atual; configuração inválida falha o relé em vez de rodar privilegiado em silêncio). Só ligue depois de confirmar no aparelho que o usuário dedicado acessa o PCM `mira`/BlueALSA e escreve `audio-live`; sem isso, o padrão continua o usuário do serviço, agora com ambiente mínimo. `stop()` é tolerante por processo: um filho quebrado não impede parar os demais.
- **B7 (bordas dos parsers):** qualquer `ProtocolError` fecha a sessão `Mirror` (antes ela continuava utilizável após erro); tipos são validados na borda (`magic`, `clock`, autenticador, pacotes/quadros bytes-like, `timestamp_ms`/`angle` ints). **Mensagens pós-STAR:** em `streaming` a única mensagem do receptor definida no fio é o PING de 4 bytes zero; não há renegociação — qualquer outro pacote é erro de protocolo e encerra a sessão. O formato de fio não mudou.
- **B8 (duplicação/caminhos fixos):** os três botões X11 (`tv_control`, `chromium_audio_button`, `tv_combined`) compartilham [x11_button.py](x11_button.py) com parâmetros explícitos (rótulos, geometria, subtítulo, fonte de estado/ação, display); socket e display são parâmetros com os padrões atuais (`/run/nura/ld36-live.sock`, `:0`), e a captura aceita `LD36_DISPLAY` somente local (`:N`). A duplicação `screen_source`×`screen_adaptive` e `chromium_audio`×`audio_reconnect` **não** foi extraída: a captura roda via stdin com `-IB` (sem diretório de módulos) e os relés de áudio são lançados como arquivo único com `-IB`, então um módulo compartilhado quebraria o lançamento atual sem mudar os lançadores de laboratório — resíduo consciente, não esquecimento.
- **B9 (rajadas):** Expose em rajada é coalescido (dreno limitado por iteração, no máximo um repaint); respostas a PING têm token bucket (rajada de 8, recarga de 4/s) — PING excedente conta como liveness mas não gera eco, sem matar a sessão; `Stream.feed` drena no máximo 512 pacotes por chamada e o buffer de entrada é limitado.

## Botão persistente "Espelhar na TV" (16/12/2026)

Antes, o espelhamento só existia em RAM: o controlador que escutava em
`/run/nura/ld36-live.sock` era temporário de laboratório e o botão sumia
ao reiniciar. Agora o caminho é persistente e instalado:

- **Serviço** `ld36_service.py`, instalado em `/usr/share/nura/ld36` e
  habilitado no boot (`nura-ld36.service`/OpenRC) pelo instalador
  oficial, com backup e dry-run. Roda como root só porque configfs do
  gadget USB exige; o desktop continua `dev`, sem sudo.
- **Botão** no Control Center ("Espelhar na TV", nas árvores `src/` e
  `v9/src/`): mostra desligado/conectando/TV ativa/erro e manda apenas
  `status`/`start`/`stop` ao socket (peercred: `dev` ou root, socket
  `0660`). Nenhum shell, nenhum argumento livre.
- **Sessão** reaproveita `trial_ep0.py` em modo contínuo
  (`LD36_CONTINUOUS=1`: captura adaptativa sem teto de quadros,
  `LD36_NO_TIMER=1`: o serviço/systemd é o supervisor; parar é SIGTERM
  e o filho restaura o gadget base no `finally`). Habilitar o serviço
  não inicia transmissão: espelhar exige o toque no botão.
- Sem serviço respondendo, o cartão aparece indisponível com o motivo;
  filho que morre sozinho vira estado `error`, nunca "live" falso.

Validação pendente no aparelho/TV: instalar a `dev` atualizada,
reiniciar, confirmar o cartão presente, iniciar/parar pelo botão,
imagem/áudio na TV, restauração do perfil USB ao parar e temperatura
em sessão longa. Testes em simulação: `test_ld36_service.py` e
`device/nx591j/tests/test_ld36_button.py`.


<!-- CI reexecucao: validacao do runner Alpine ARM64. -->

## TV + som persistente (17/12/2026)

O áudio Bluetooth deixou de ser só ensaio em RAM: `tv_audio_service.py`
é o serviço `nura-tv-audio` (systemd/OpenRC, habilitado pelo
instalador), que prepara o runtime em `/run/nura/tv-audio`, sobe o
PulseAudio isolado como `dev` (null-sink `tv`, socket privado que o
Chromium usa via `PULSE_SERVER`) e reaproveita `audio_reconnect.py`
como relé (parec `tv.monitor` → PCM `mira` → BlueALSA A2DP). O cartão
**TV + som** no Control Center orquestra vídeo+áudio e só mostra
ativo com os dois serviços live; sem receptor em
`/etc/nura/tv-audio.conf` (exemplo em `packaging/tv-audio.conf.exemplo`)
ou sem os pacotes (`pulseaudio pulseaudio-utils bluez bluez-alsa alsa-utils` — no
Alpine o pacote é `bluez-alsa`, não `bluealsa`, e o `parec` vive
em `pulseaudio-utils`), o som fica
indisponível com motivo e o vídeo segue normal. Primeiro pareamento
só com `allow_first_pair=1`. Sincronismo, reconexão e CPU sob
vídeo+áudio só o aparelho valida.

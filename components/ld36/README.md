# LD36 · adaptador de espelhamento

Implementação experimental em Python da sessão Mirror v2 para Linux. O [diagnóstico Android](https://github.com/amorim220-design/NURA-LD36-Diagnostic) continua em projeto separado. A proposta para Linux usa o adaptador como host e o celular como periférico. Essa hipótese ainda precisa de captura física.

| Módulo | Responsabilidade | Ensaios registrados |
|---|---|---|
| [aoa.py](aoa.py) | Sequência Android Open Accessory e confirmação explícita de reenumeração simulada | 6 |
| [mirror.py](mirror.py) | Negociação SYNC e STAR, heartbeat, controle de tempo e pacotes H.264 Annex-B | 6 |
| [stream.py](stream.py) | Entradas fragmentadas, escritas parciais, limite da fila e desconexão | 5 |
| [stream_ep0.py](stream_ep0.py) | Modelo binário FunctionFS e passagem do controle para o fluxo de dados | 4 |

Os 21 testes em memória exercitam mensagens sintéticas, incluindo fragmentação em todas as posições da negociação. O componente não abre portas, não captura a tela nem configura o controlador USB. Os vetores H.264 testam o enquadramento, sem comprovar decodificação.

A [especificação AOA](https://source.android.com/docs/core/interaction/accessories/aoa) indica pedidos 51, 52 e 53 em decimal. Em hexadecimal são 0x33, 0x34 e 0x35. Os modelos de identificação usados no teste vêm da investigação do aplicativo e podem divergir do dongle real.

O build V9 contém usb_f_fs como módulo. Ele não foi encontrado no ramdisk da v5. As fontes locais de FunctionFS sugerem a possibilidade de receber pedidos de dispositivo antes de SET_CONFIGURATION usando ALL_CTRL_RECIP e CONFIG0_SETUP. A leitura do endpoint de controle deve começar antes de ENABLE. O modelo exige concluir o status de START antes da reenumeração.

## O que ainda falta

Validar o módulo e a negociação com um perfil de laboratório separado. O caminho de manutenção NCM usa a mesma porta. Antes de conectar o adaptador, prever acesso independente e retorno automático ao perfil anterior. Começar com vídeo sintético decodificável. Só testar captura da área de trabalho com consentimento. Espelhamento real e áudio permanecem pendentes.

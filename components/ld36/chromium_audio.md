# Som do Chromium na TV

Prévia temporária de 15/12/2026 no NX591J. Inicie o espelhamento com o LD36 alimentado e confirme que o receptor de áudio está conectado. O botão **Som do Chromium** começa desligado. Ao ativá-lo, todas as abas que usam a saída temporária podem tocar na TV. Comece com o volume da TV baixo. **Parar · Som ativo** interrompe o som sem encerrar o vídeo.

## Caminho do áudio

O perfil temporário do navegador usa um client.conf próprio com autospawn desativado e socket Unix privado. PulseAudio 17 roda como usuário do Desktop, sem descoberta de hardware, com module-native-protocol-unix e module-null-sink. O destino tv recebe estéreo S16_LE a 48 kHz com volume inicial de 30%. O navegador entregou áudio a 44,1 kHz. A conversão ocorre no servidor.

O arquivo chromium_audio_button.py é um controle X11 separado. O serviço chromium_audio.py verifica a identidade do usuário pelo socket, a presença do gadget experimental e o progresso do vídeo. O leitor parec executa sem privilégios e usa exclusivamente tv.monitor. A saída passa por um PCM ALSA privado chamado mira, associado ao receptor selecionado em BlueALSA, com perfil A2DP e SBC. Nenhum microfone ou arquivo de áudio é necessário. Outros programas que apontarem deliberadamente para o mesmo servidor também podem tocar nessa saída.

Quando o usuário desliga o som, o serviço encerra os dois processos de transporte. Ele também interrompe o envio se perder o controle por mais de três segundos, se o vídeo parar ou se a marca de progresso envelhecer nove segundos. Os serviços têm limites de duração e o lançador da interface retira somente o link de configuração que criou ao sair. A aba já aberta pode exigir reinício do navegador após o fim do ensaio.

## Verificação e limites

Rode `python3 -B chromium_audio_test.py` nessa pasta para testar as condições de parada, a validade do progresso e o despacho do botão sem aparelho. A prévia depende dos serviços de laboratório e do arquivo de configuração específico do receptor, que não acompanha os fontes. Não configure o dispositivo de áudio padrão do sistema a partir deste ensaio.

Durante o teste, o navegador abriu uma saída estéreo ativa sem mute e o transporte Bluetooth estava em execução. Essas indicações não medem sincronismo labial nem confirmam sozinhas a audição na TV. A carga de CPU exige acompanhamento. O controle não implementa novo pareamento após perda do receptor. Não há instalação no boot.


## Confirmação física em 15/12/2026

O usuário confirmou que ouviu o áudio do Chromium na TV durante o espelhamento pelo LD36. A saída estéreo e o transporte Bluetooth continuavam ativos na amostra de 3.926 quadros em 668,90 s, com leitura de 55 °C. A duração se refere ao vídeo. Sincronismo entre imagem e som, reconexão automática e persistência seguem sem validação.

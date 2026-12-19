# Autenticação do Xorg (A4)

Último alto da auditoria estática de 16/12/2026: sem evidência de
MIT-MAGIC-COOKIE/xauth, qualquer processo local podia falar com o
display `:0` — capturar a tela, ler entrada e injetar eventos. O
`-nolisten tcp` já fechava a rede; faltava fechar o acesso local.

## Desenho

- **Cookie por sessão do X**: `packaging/nura-xauth.py` gera 16 bytes
  de entropia (`secrets`) e escreve o arquivo xauth em
  `/run/nura/xauthority`, modo `0600`, dono `dev`, escrita atômica
  e destino symlink recusado. Quem rotaciona é quem sobe um X novo
  (o wrapper). Restart só do shell/desktop com o X vivo **não**
  rotaciona: o `ExecStartPre` do shell usa `--keep-if-alive`
  (lock `/tmp/.X0-lock` + pid Xorg em `/proc` + cookie válido no
  arquivo), porque o servidor continua esperando o cookie antigo
  e trocar o arquivo deixava wake/captura/clientes recusados
  (CANDW). Sem X vivo, ou sem cookie válido, gera um novo.
- **Servidor**: o wrapper `packaging/nura-xorg` gera o cookie e
  executa o Xorg com `-auth /run/nura/xauthority -nolisten tcp`,
  sem `-ac`. O lançador físico do aparelho (fora deste repo, o
  `/run/nura/launcher.py` da imagem, que na CANDU ainda subia o
  Xorg como root com `-ac`) deve chamar `/usr/bin/nura-xorg` no
  lugar do Xorg direto; a VM já perdeu o `-ac` e usa `-auth`.
  Como defesa, o wrapper descarta `-ac` e `-auth <arquivo>` vindos
  do chamador (com aviso no log): quem decide a autenticação é o
  wrapper, nunca um `-ac` esquecido no lançador.
- **Clientes legítimos**: desktop e wake recebem
  `DISPLAY=:0` + `XAUTHORITY=/run/nura/xauthority` nas unidades;
  o ambiente mínimo do Chromium/Matchbox já preservava
  `XAUTHORITY` (allowlist do A1/M1). LD36/Jarvis lançados a partir
  da sessão herdam a variável; lançados por serviço, precisam dela
  no ambiente da unidade.
- **Fallback sem quebrar o boot**: se a geração do cookie falhar,
  o wrapper registra aviso em stderr e sobe o Xorg sem `-auth`.
  Autenticação degradada e visível no log é melhor que aparelho
  sem tela; o aviso é o sinal para corrigir, nunca silêncio.
- **Instalador**: instala helper e wrapper com dry-run, backup do
  wrapper anterior e verificação final, como os demais itens.

## Toque no boot (corrida Xorg × event3)

Na CANDU (17/12/2026) o desktop subiu sem toque no primeiro boot
e o toque voltou ao reiniciar só a sessão, com
`/dev/input/event*` já `root:input 0660` e o Touch0 evdev correto
na config. Hipótese principal (não provada; a evidência em `/run`
se perdeu no reboot seguinte): o Xorg subiu antes de o
`/dev/input/event3` estar pronto e, com `AutoAddDevices false`
(sem hotplug/udev nesta build), o evdev que falha na abertura
nunca é tentado de novo.

O wrapper espera o dispositivo de toque existir como nó de
caractere e abrir para leitura antes do `exec` do Xorg
(`NURA_TOUCH_DEVICE`, padrão `/dev/input/event3`;
`NURA_TOUCH_WAIT_SECS`, padrão 10 s, teto de 30 s, `0` ou
dispositivo vazio desliga a espera). Se o toque não ficar pronto
no timeout, o wrapper registra o aviso e sobe o Xorg mesmo
assim: sessão degradada e visível no log é melhor que boot
travado esperando um dispositivo que talvez nunca venha.

## Limites honestos

Cookie X11 é fronteira contra outros usuários/processos locais sem
leitura do arquivo; não protege contra root nem contra quem já lê
`/run/nura/xauthority`. O desktop continua `dev` sem sudo geral.

## Validação pendente no aparelho

Instalar a `dev` atualizada, apontar o lançador do boot para o
`nura-xorg` (sem `-ac`), confirmar desktop/Chromium/Matchbox/wake
abrindo, processo sem `XAUTHORITY` recusado ao abrir `:0`,
espelhamento LD36 capturando, cookie estável ao reiniciar só
o shell com o X vivo (e novo ao reiniciar o X) e toque presente já no primeiro boot após desligar/religar
(repetir algumas vezes, porque a falha era intermitente). Nada
disso foi gravado nem validado no aparelho nesta frente.

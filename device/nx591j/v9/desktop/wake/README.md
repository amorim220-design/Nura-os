# Repouso do NurArm Desktop no NX591J

Um aperto curto no botão de energia alterna entre repouso e uso. Em repouso, toque na tela ou pressione um botão de volume para voltar. O primeiro toque serve para acordar. Espere a tela voltar antes de selecionar um aplicativo.

## Comportamento

Após dez minutos sem atividade detectada no toque ou nos botões físicos, o programa cobre o Desktop com uma janela preta e reduz o brilho ao mínimo. Ao voltar, restaura o brilho anterior. O painel e o sensor continuam ligados. Isso pode consumir mais bateria que o desligamento completo do painel. O recurso não bloqueia a sessão e não exige senha.

Em repouso, a capa preta fica fora do gerenciador de janelas (`override_redirect`), recebe o foco e captura ponteiro e teclado (`XGrabPointer`/`XGrabKeyboard`, M19): um teclado externo não digita no aplicativo focado com a tela escura. Qualquer evento de entrada — toque, botões, mouse ou teclado externo, lidos via `/dev/input` — acorda e reinicia a contagem; o primeiro evento só acorda. Ao acordar, o foco anterior é restaurado. Se a captura de teclado/ponteiro for recusada, a tela não escurece e há nova tentativa em 30 s (M20), em vez de esperar outro ciclo inteiro de inatividade.

Log próprio em `/run/nura/wake.log` (padrão `nura_log`: 0640 grupo `dev`, teto de tamanho, carimbo monotônico de boot), porque o journal do aparelho não sobe. É lá que ficam os eventos `blank`, `wake`, o reataque do toque via `xinput` após acordar — e a ausência do binário `xinput`, se ele faltar. O log vive em `/run` e some no reboot: coletar antes de reiniciar.

Permissões pressupostas: leitura de `/dev/input/event*` (grupo `input`, mantido após a queda de privilégios) e escrita do brilho — direta no sysfs do backlight (grupo `video`/regra udev) ou, sem ela, pelo helper `/usr/bin/nura-brightness` autorizado no sudoers para o usuário `dev`. Sem nenhum dos dois, o brilho não muda, a capa é removida e a restauração é retentada com backoff, com registro em log.

## Verificação no Nubia

1. Verificar se a área de trabalho iniciou e anotar o brilho.
2. Pressionar e soltar o botão de energia em menos de um segundo. Verificar a tela escura.
3. Tocar uma vez sobre um ícone. Verificar se o brilho volta sem abrir o aplicativo.
4. Repetir usando o botão de energia e depois o volume para acordar.
5. Conferir o repouso por inatividade durante dez minutos e repetir a verificação após reiniciar.

A prévia em RAM registrou redução do brilho de 2048 para 1 e restauração para 2048, com o painel ativo. O usuário confirmou o despertar na prévia. O teste por comando não distingue qual botão ou gesto foi usado no teste manual.

## Correcao 16/12/2026 (tela nao acordava)

Causas encontradas no codigo: nada lancava o `wake.py` (sem servico nem
hook no desktop, entao o blank vinha do DPMS padrao); o drop de
privilegios removia os grupos `input`/`video`; qualquer excecao
(permissao de brilho, input desconectado, leitura parcial) matava o
processo com a tela escura, sem supervisor para reiniciar.

Agora o desktop lanca e supervisiona o processo (`NURA_WAKE=off`
desliga), existe `nura-wake.service` com `Restart=always` como
alternativa, o brilho cai para o helper `nura-brightness` sem
permissao direta, qualquer evento de entrada acorda, e erros sao
logados e retentados em vez de derrubar o processo. Validacao no
aparelho continua necessaria: toque/volume/power apos o blank de
10 minutos e brilho restaurado.

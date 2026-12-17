# Autenticação do Xorg (A4)

Último alto da auditoria estática de 16/12/2026: sem evidência de
MIT-MAGIC-COOKIE/xauth, qualquer processo local podia falar com o
display `:0` — capturar a tela, ler entrada e injetar eventos. O
`-nolisten tcp` já fechava a rede; faltava fechar o acesso local.

## Desenho

- **Cookie por sessão**: `packaging/nura-xauth.py` gera 16 bytes de
  entropia (`secrets`) e escreve o arquivo xauth em
  `/run/nura/xauthority`, modo `0600`, dono `dev`, escrita atômica
  e destino symlink recusado. Cada geração rotaciona o cookie.
- **Servidor**: o wrapper `packaging/nura-xorg` gera o cookie e
  executa o Xorg com `-auth /run/nura/xauthority -nolisten tcp`,
  sem `-ac`. O lançador físico do aparelho (fora deste repo) deve
  passar a chamar `nura-xorg` no lugar do Xorg direto; a VM já
  perdeu o `-ac` e usa `-auth`.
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

## Limites honestos

Cookie X11 é fronteira contra outros usuários/processos locais sem
leitura do arquivo; não protege contra root nem contra quem já lê
`/run/nura/xauthority`. O desktop continua `dev` sem sudo geral.

## Validação pendente no aparelho

Instalar a `dev` atualizada, subir pelo `nura-xorg`, confirmar
desktop/Chromium/Matchbox/wake abrindo, processo sem `XAUTHORITY`
recusado ao abrir `:0`, espelhamento LD36 capturando e rotação do
cookie ao reiniciar a sessão.

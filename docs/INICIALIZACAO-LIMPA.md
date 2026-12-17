# Inicialização limpa do NurArm OS

Pedido do Johnny (17/12/2026): ligar o aparelho e já entrar no
NurArm OS, sem as letrinhas do kernel na tela.

## O que dá e o que não dá

- **Logo da Nubia: fica.** Ela vem do bootloader, antes do kernel.
  Tirar exigiria mexer no bootloader — risco alto de bricar o
  aparelho, fora de escopo. A sequência fica: logo da Nubia →
  intro NurArm → área de trabalho.
- **Letrinhas do kernel e do systemd: saem** com os parâmetros de
  cmdline abaixo, na próxima imagem de boot.
- **Splash cedo:** a unidade `nura-boot-splash.service` pinta o
  primeiro quadro da intro NurArm direto no framebuffer antes do
  shell subir; o shell continua a animação com a barra presa às
  etapas reais (`--boot-progress`). Sem barra inventada.

## Parâmetros para a próxima imagem de boot

Acrescentar à cmdline atual (mantendo `console=tty0`, `maxcpus=4`
e os UUIDs):

```
quiet loglevel=3 systemd.show_status=false rd.systemd.show_status=false vt.global_cursor_default=0 logo.nologo
```

- `quiet` + `loglevel=3`: kernel só mostra erro grave na tela;
  o log completo continua no `dmesg`/journal para diagnóstico.
- `systemd.show_status=false` (+ `rd.` no ramdisk): sem as linhas
  `[ OK ] Started ...` do systemd.
- `vt.global_cursor_default=0`: sem cursor piscando no console.
- `logo.nologo`: sem logo do Tux do kernel.

## Recuperação (as letrinhas voltam quando precisa)

- Boot de diagnóstico: remover `quiet` e trocar `loglevel=3` por
  `loglevel=7` na cmdline da imagem de teste — volta tudo.
- Se o shell falhar repetidamente, o modo recuperação existente
  assume o console (a unidade do splash é fail-safe: qualquer
  erro sai com 0 e nunca segura o boot).
- Erro grave do kernel continua aparecendo mesmo com `quiet`
  (loglevel 3 = KERN_ERR para cima), de propósito: falha real
  não pode ficar escondida atrás do splash.

## Na candidata

A próxima build deve: (1) gerar o boot com os parâmetros acima,
(2) incluir `nura-boot-splash.service` habilitada (wants em
sysinit) junto das demais unidades, e (3) validar no aparelho:
logo da Nubia → intro NurArm sem letrinhas → desktop com toque.
Rollback é o par anterior, como sempre; gravar só com OK separado.

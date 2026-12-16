# Broker de energia/carga (A2)

O broker privilegiado que rodava fora do repositório
(`power_broker.py` como root + helpers `nura-power`,
`nura-charge-control`, `nura-brightness`) agora tem implementação
auditável no repo: `device/nx591j/packaging/power_broker.py`,
helpers `nura-power`/`nura-charge-control`, sudoers
`nura-power-sudoers`, unidades `nura-power-broker.service` (systemd)
e `nura-power-broker.initd` (OpenRC), instalados pelo instalador
oficial com dry-run, backup e idempotência. O helper de brilho já
estava no repo.

## Contrato (inferido do que o repo já usava)

- Desktop chama `sudo -n /usr/bin/nura-power reboot|poweroff`
  (`v9/src/nura_start.py`) e
  `sudo -n /usr/bin/nura-charge-control tomada|desligar`
  (`v9/src/nura_charge.py`); sudoers do aparelho liberava exatamente
  esses argumentos para `dev` (coleta de 2026-12-16).
- Estado de carga publicado em `/run/nura-wall/state` como
  `state=<estado>` + `updated=<CLOCK_BOOTTIME>`, estados conhecidos:
  `ativo`, `iniciando`, `interrompido`, `restauracao_pendente`,
  `tempo_encerrado`, `desligado`. Frescor de 15 s no cliente.
- Sessão de tomada de até 2 h a 700 mA, interrupção por
  cabo/temperatura (rótulos do cliente).

## Desenho

- Broker root só porque sysfs de carga e reboot exigem; fronteira é
  socket Unix `/run/nura/power.sock` 0660 com peercred (só
  `dev`/root), comandos fixos de uma linha, sem shell em nenhum
  caminho, reboot/poweroff por argv absoluto.
- `dev` direto só lê `status`; `charge`/`power` só de uid 0 — na
  prática, dos helpers via sudoers estreito. Confirmação de
  reboot/poweroff continua no cliente (desktop).
- Estado desconhecido nunca liga carga (A12). Sem nó sysfs de carga
  conhecido e gravável, `tomada` é recusado (falha fechada);
  `desligar` é sempre seguro. Temperatura ≥ 55 °C interrompe;
  prazo de 2 h encerra. Log limitado com rotação simples.

## O que só o aparelho confirma

- Quais nós sysfs comandam a carga no NX591J: na coleta de
  2026-12-16 não havia bateria em `/sys/class/power_supply`. A lista
  de nós conhecidos do broker é conservadora e pode não casar com o
  aparelho — nesse caso `tomada` recusa em vez de inventar, e a
  coleta no Nubia (árvore de `power_supply`, reguladores de carga)
  fecha a lista.
- Comportamento real de reboot/poweroff pela unidade, peercred com
  o `dev` uid 10000, e a sessão de carga de ponta a ponta com cabo.
- Se o broker antigo do aparelho tinha comportamentos além do
  contrato acima, eles não foram presumidos.

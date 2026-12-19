# SSH rede local (toggle do Control Center)

O sshd de fábrica do NurArm escuta só em `127.0.0.1` e no endereço
USB NCM (`172.16.42.1`). Com o Nubia ligado na TV pelo LD36, a única
porta USB está ocupada e o diagnóstico pela rede Wi-Fi dependia de
script manual em RAM (IP fixo no script, `sudo`, some no reboot).

Esta frente torna isso um recurso persistente e desligado por padrão:
o cartão **"SSH rede local"** do Control Center.

## Desenho

- Serviço `nura-ssh-rede` (`device/nx591j/packaging/ssh_rede_service.py`,
  instalado em `/usr/share/nura/ssh_rede_service.py`), unidades systemd
  e OpenRC instaladas e habilitadas pelo `install-nura.sh` (inclusive
  no UnitPath customizado do aparelho).
- **Sem root**: serviço e sshd filho rodam como `dev`; o código recusa
  subir como root. Habilitar a unidade **não abre porta** — o sshd só
  sobe com o toggle ligado e para ao desligar. A cada boot nasce
  desligado.
- O desktop (dev, sem sudo) só fala com o socket Unix
  `/run/nura/ssh-rede/toggle` (0660 + peercred: uid do serviço, uid da
  sessão desktop `10000` e root), três comandos fixos:
  `status`/`start`/`stop`. A resposta é o estado real:
  `idle`, `live <ip>:2222`, `blocked <motivo>` ou `error`.
- Ao ligar, o serviço descobre o IPv4 atual da `wlan0` (ioctl
  `SIOCGIFADDR`, sem depender de `ip`) e o sshd escuta **somente**
  nesse endereço, porta `2222` — nunca `0.0.0.0`. Endereço que não
  seja RFC1918 (público, loopback, link-local) é recusado
  (`blocked ip-nao-local`). Se o IP mudar ou sumir com o sshd no ar,
  o filho é reancorado no endereço novo ou parado (`blocked`), nunca
  fica escutando num endereço velho.
- Autenticação só por chave pública de `~dev/.ssh/authorized_keys`:
  `PasswordAuthentication no`, `UsePAM no`, `PermitRootLogin no`,
  `AllowUsers dev`, sem forwarding. Sem chave autorizada válida
  (existe, não vazia, não gravável por grupo/outros, dono dev/root/uid
  da sessão) o estado é `blocked sem-chave-autorizada` — o instalador
  nunca cria nem sobrescreve `authorized_keys`. Vale desde o
  nascimento do serviço e no `status`/`stop`, não só no `start`:
  um estado único (na CANDW a coleta dizia `idle` e o cartão
  `blocked` para a mesma realidade). Quando a chave aparece, o
  `status` volta a `idle` sozinho. Log próprio em
  `/run/nura/ssh-rede.log` (o journal do aparelho não sobe).
- Chave de host ed25519 própria e persistente em
  `/var/lib/nura/ssh-rede/` (0700 dev, gerada como dev na primeira
  ligacao), então o fingerprint não muda a cada boot. É uma chave
  diferente da do sshd USB: o cliente vai pedir para confirmar na
  primeira conexão pela rede.
- `StrictModes no` de propósito: no Nubia o home é do uid da sessão
  (10000) e `/etc/passwd` diz `dev`=1000; quem confere dono/permissão
  do `authorized_keys` é o serviço, antes de subir o filho.

Conectar (com o toggle ligado, o cartão mostra o endereço):

```sh
ssh -p 2222 dev@<IP-da-wlan0>
```

## Estados no cartão

| Estado | Cartão mostra |
| --- | --- |
| `idle` | desligado (toggle desligado) |
| `live ip:2222` | ligado — `dev@ip:2222` (toggle ligado) |
| `blocked sem-ip-wlan0` | bloqueado — sem IP na wlan0 |
| `blocked ip-nao-local` | bloqueado — IP não é de rede local |
| `blocked sem-sshd` | bloqueado — sshd não instalado |
| `blocked sem-chave-autorizada` | bloqueado — sem chave autorizada |
| `error` | erro no sshd (config recusada ou filho morreu) |
| sem serviço | indisponível, com o motivo |

## Limites honestos

- Isto **não** resolve a recusa histórica de chave do sshd USB/PAM
  (`docs/ADMIN-LOCAL.md`): é um sshd separado, sem PAM, com config
  própria. Se a chave em `authorized_keys` for a mesma, ela deve
  funcionar aqui mesmo recusada lá — mas isso só o aparelho prova.
- Validação física pendente: sshd de verdade como dev na wlan0 do
  Nubia (inclusive diretório de privilege separation da build,
  coberto em `/run/sshd` e `/var/empty`), login por chave a partir de
  outro aparelho na mesma rede, troca de IP com o toggle ligado e
  persistência do cartão após reboot.
- Segurança: ligar o toggle expõe um sshd só-chave na rede local.
  Ligue só na sua rede e desligue depois; o padrão desligado a cada
  boot é a proteção principal.

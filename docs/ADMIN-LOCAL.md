# Administração local do NurArm OS — desenho

Estado: desenho + etapas 1 e 2 implementadas (2026-12-17). Sem merge
automático de nada: cada etapa depende de validação no aparelho.

## 1. Diagnóstico (evidência, 2026-12-16, Nubia NX591J)

Fatos verificados por foto do terminal, build anterior às correções:

- Sessão do desktop roda como `dev` (uid 10000, grupos `input`/`video`),
  Xorg como root, desktop a partir de `/run/nura/x11_desktop.py`.
- `sudo -l` do `dev`: só `NOPASSWD` para `/usr/bin/nura-brightness`,
  `nura-power reboot|poweroff` e `nura-charge-control tomada|desligar`.
  Sudo geral é recusado ("I'm sorry dev...").
- `su` falha com `authentication service cannot retrieve authentication
  info` — erro de PAM, não de senha digitada.
- `/usr/share/nura` e `/run/nura` não são graváveis pelo `dev`.
- Overlay com upper em `/run` (tmpfs): a camada gravável é RAM;
  reiniciar restaura a build original.
- O instalador oficial (`device/nx591j/packaging/install-nura.sh`)
  exige root. Resultado prático: **o dono do aparelho não tem caminho
  de administração local** — não consegue instalar a própria atualização.

### Achado de auditoria: su/PAM — causa confirmada (2026-12-16)

Coleta somente leitura no Nubia (fotos do terminal) fechou a causa:

- `/etc/pam.d/su` **inexistente**; `pam.d/sshd` existe e inclui
  `base-auth/account/password/session` + `pam_systemd`.
- `/bin/su` e `/usr/bin/su` **sem bit setuid** (`-rwxr-xr-x`); o
  `sudo` é setuid (`-rwsr-xr-x`), por isso os helpers funcionam.
- `/etc/shadow` é `root:shadow 0640`: sem setuid, o `su` roda como
  `dev`, não lê o shadow e devolve exatamente
  `authentication service cannot retrieve authentication info`.
  Não é senha errada nem conta ausente (`root` e `dev` resolvem).
- Correção no repo: o instalador chama
  `device/nx591j/packaging/nura-fix-su.sh`, que instala
  `packaging/nura-su.pam` em `/etc/pam.d/su` (mesma base `base-*`
  do sshd, sem `pam_permit`/`nullok` — senha do root continua
  exigida) e garante o setuid dos binários `su`, com backup do
  arquivo/modos anteriores, log e idempotência. Não toca senhas
  nem `/etc/shadow`, não dá sudo geral. O dry-run anuncia o passo.
- Validação pendente no aparelho: instalar (via `nura-update`, que
  já roda como root) e confirmar `ls -l /bin/su /etc/pam.d/su` e
  `su` pedindo a senha do root e abrindo shell — com o dono
  presente, senha digitada só no aparelho.
- SSH recusando a chave: hipótese separada, não explicada por este
  achado (o `pam.d/sshd` está íntegro); a configuração gerada do
  sshd (`/run/nura/ssh/sshd_config`) continua a principal suspeita.

## 2. Princípios

1. O dono administra o próprio aparelho sem PC e sem digitar comando
   longo: baixar, conferir, aplicar, com retorno visual.
2. Mínimo privilégio: o desktop continua `dev`, sem root geral e sem
   sudo geral. Cada capacidade privilegiada é um comando fixo, sem
   argumentos livres, auditável.
3. Honestidade de fronteira: quem fornece o código que será instalado
   como root tem, na prática, poder de root sobre o userspace. O
   desenho não finge o contrário; ele controla *qual* código entra
   (origem fixa + integridade + confirmação), não cria uma fronteira
   imaginária entre `dev` e o código que ele mesmo instala.
4. Reversível: backup antes, log, e rollback por reboot enquanto o
   overlay for RAM.
5. Uma variável por vez: atualizar userspace não toca kernel,
   partições, bootloader nem habilita boot.

## 3. Opções comparadas

| Opção | Prós | Contras | Veredito |
|---|---|---|---|
| Sudo geral para `dev` | simples | desktop comprometido = root; desfaz C1 | recusada |
| Grupo `admin`/`wheel` com senha | padrão Linux | depende de PAM/senha funcionando (hoje quebrado); senha no tecladinho | depois, se PAM for corrigido |
| polkit | granular, diálogo gráfico | exige daemon+agente no desktop; superfície nova | futuro, para ações de UI |
| Sudoers estreito para wrapper de atualização sem argumentos | reusa o padrão já provado dos helpers; auditável; funciona sem PAM de senha | código instalado continua sendo poder de root (ver princípio 3) | **etapa 1 (implementada)** |
| Serviço de atualização dedicado que baixa de origem fixa e verifica assinatura | dono não fornece código arbitrário; chave pública pinada | exige chave de assinatura, infra de release, rede | **etapa 2 (recomendada)** |
| Console root só local (tty) | recuperação total | hoje sem teclado físico validado; PAM quebrado | recuperação, não rotina |

## 4. Recomendação e plano em etapas

**Etapa 1 — wrapper `nura-update` (este PR).**
`/usr/bin/nura-update`, dono root, sem argumentos (recusa qualquer um),
liberado ao `dev` por sudoers estreito
(`dev ALL=(root) NOPASSWD: /usr/bin/nura-update ""`). Ele só instala a
partir do staging fixo `/var/lib/nura/update/incoming/device/nx591j`,
confere `docs/SHA256SUMS` da árvore baixada antes de instalar
(integridade contra download corrompido/adulterado em trânsito),
exige o instalador oficial dentro do staging e o executa; o
instalador já faz backup, log e verificação como `dev`. Não reinicia
sessão nem aparelho, não habilita boot.
Limite honesto: SHA256SUMS dentro do próprio pacote prova
consistência, não autenticidade — quem monta o staging monta os
hashes. Por isso a etapa 2.

**Etapa 2 — assinatura (implementada).** Manifesto
`docs/UPDATE-MANIFEST` assinado com Ed25519 (RFC 8032), amarrando
versão inteira monotônica + SHA-256 do `docs/SHA256SUMS`; assinatura
em `docs/UPDATE-MANIFEST.sig` (base64). O dono gera o par fora do
repositório e do aparelho com `device/nx591j/tools/sign_update.py
--genkey` (privada 0600, recusada dentro do repo; nunca versionada)
e assina cada release com `--key ... --version N <raiz>` depois de
regenerar o SHA256SUMS. A chave pública é pinada em
`/etc/nura/update-signing.pub`: o instalador a instala de
`packaging/update-signing.pub` somente se ainda não houver uma e
nunca sobrescreve a já pinada (divergência vira aviso). Com chave
pinada, o `nura-update` exige assinatura válida via
`/usr/bin/nura-verify-update` (Python puro, só biblioteca padrão)
antes do SHA, recusa versão menor que a última instalada
(anti-rollback, registro em `/var/lib/nura/update/last-version`,
gravado só após instalar) e o staging pode vir de qualquer
transporte (link curto, USB, rede local) sem virar vetor. Sem chave
pinada o wrapper recusa (fail closed), salvo o arquivo de transição
`/etc/nura/allow-unsigned-update` criado pelo dono como root — com
aviso alto a cada uso, para apagar assim que a chave for
provisionada. Falta do dono: gerar o par, versionar só a pública em
`packaging/update-signing.pub` (ou provisionar direto no aparelho)
e validar no Nubia com staging assinado e adulterado.

**Etapa 3 — corrigir PAM e dar senha ao dono.** Causa do `su`
confirmada e correção no instalador (seção 1); falta validar no
aparelho e, se fizer sentido, grupo admin
com senha para manutenção manual. SSH continua só chave, e a causa da
recusa da chave deve ser documentada no repo.

**Etapa 4 — polkit na UI** para ações pontuais do desktop
(atualizar, reiniciar serviço), se a UX pedir.

## 5. Riscos e rollback

- Staging adulterado na etapa 1: mitigado por SHA + origem combinada
  com o dono; risco residual assumido e documentado até a assinatura.
- Instalação parcial: instalador tem trap, log `0600` e backup em
  `/var/lib/nura/backup/pre-install-<data>`.
- Desktop novo não sobe: restaurar backup ou, enquanto o overlay for
  RAM, reiniciar o aparelho volta à build original intacta. Quando a
  persistência sair da RAM, rollback passa a exigir slot/backup
  testado antes de habilitar boot — não pular essa ordem.
- Wrapper virar atalho de root: sem argumentos, caminho fixo, ambiente
  limpo (`env -i` com PATH fixo), staging recusado se for symlink.

## 6. O que depende do aparelho

Validar o `su` reparado no aparelho (seção 1); validar que o sudoers novo é aceito pelo
`visudo` da build; rodar `sudo nura-update` com staging real e
confirmar backup/log; só depois reiniciar a sessão do desktop, com o
dono presente e foto de retorno.

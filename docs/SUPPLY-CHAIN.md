# Supply chain — estado e resíduos (B10/B12, auditoria de 16/12/2026)

A integração do Muse com o GitHub não tem permissão para alterar
`.github/workflows/*` (403). Tudo abaixo que toca workflow é para o
Johnny aplicar; o restante já foi feito no código.

## Feito fora dos workflows

- `device/nx591j/vm/build-qemu.sh`: download da imagem Ubuntu com
  `curl --proto '=https' --tlsv1.2` (sem downgrade em redirect) e
  conferência SHA-256 como antes.
- `docs/SHA256SUMS` estendido a `device/nx591j/packaging/*` e
  `device/nx591j/vm/*` (antes só `v9/` e `components/ld36/`).
  Confira com `sha256sum -c docs/SHA256SUMS` na raiz do repo.
- `/dev/kvm` sem `chmod a+rw` (B11): acesso pelo grupo `kvm` ou ACL
  `setfacl` só para o usuário, revertida no trap de saída.
- Mock/previews (B12): o PNG primário do `--mock` fica em diretório
  privado `0700` (`tempfile.mkdtemp`), arquivo `0600`, e o caminho
  real é impresso; previews usam `mkstemp` `0600`. Como os workflows
  atuais copiam `/tmp/nura-shell.png` nos dois jobs, o `--mock`
  também grava essa cópia legada de compatibilidade — somente
  criando do zero com `O_CREAT|O_EXCL|O_NOFOLLOW`, nascendo `0600`:
  se já existir arquivo ou symlink pré-plantado nesse caminho, nada
  é seguido nem sobrescrito, só sai um aviso e vale o caminho
  primário. Ao final a cópia abre para `0644` (prévia sintética do
  desktop, sem segredo): o job Alpine copia como root para um
  diretório que o `upload-artifact` lê como outro usuário, e com
  `0600` o zip do artefato falhava no CI. Assim o CI continua
  funcionando sem alterar workflow.
  Quando o Johnny editar os workflows (resíduo 1), pode trocar a
  cópia pelo caminho primário impresso/glob do diretório privado e
  remover a cópia legada.

## Resíduo 1 — pinagem nos workflows (Johnny aplica)

Hoje: `actions/checkout@v4`, `actions/upload-artifact@v4` (tags
móveis) e `alpine:edge` (alvo móvel, sem digest) em
`.github/workflows/nura-linux.yml` e `nura-vm.yml`.

Pinagem recomendada:

1. Actions por SHA completo do commit, com a tag em comentário:
   `uses: actions/checkout@<sha-de-40-hex> # v4.x.y`. Resolva o SHA
   na hora de aplicar (não copie de memória), por exemplo:
   `gh api repos/actions/checkout/git/ref/tags/v4 --jq .object.sha`
   (se o objeto for uma tag anotada, dereferencie com
   `gh api repos/actions/checkout/git/tags/<sha> --jq .object.sha`).
   Idem para `actions/upload-artifact`. Ative o Dependabot para
   `github-actions` para receber PRs de atualização do pin.
2. Imagem Alpine por versão estável + digest:
   `alpine:<versao-estavel>@sha256:<digest>`. Obtenha o digest com
   `docker buildx imagetools inspect alpine:<versao-estavel>` e
   confira que o manifesto inclui `linux/arm64` (job
   `install-arm64`). `edge` deve sair: além de móvel, muda o
   conjunto de pacotes sem aviso.
3. Runners `ubuntu-24.04`/`ubuntu-24.04-arm` já são versionados;
   manter assim (não usar `ubuntu-latest`).

## Resíduo 2 — lockfile npm

Sem `package-lock.json`: `npm install --package-lock-only` falha
hoje com conflito de peer dependencies pré-existente
(`vite@^8.3.0` do projeto contra a faixa aceita por
`@tailwindcss/vite`/`@vitejs/plugin-react` resolvidos). Gerar o
lock com `--legacy-peer-deps` gravaria uma resolução sabidamente
inconsistente, então não foi feito. Passo: alinhar as versões de
`vite`/`@vitejs/plugin-react`/`@tailwindcss/vite` no `package.json`,
rodar `npm install --package-lock-only --ignore-scripts`, commitar
o lock e passar a usar `npm ci` onde houver build web.

## Resíduo 3 — assinatura GPG da imagem da VM

O SHA-256 da imagem Ubuntu vem da mesma origem do download
(`cloud-images.ubuntu.com`), sem verificação de assinatura. A
origem publica `SHA256SUMS.gpg` ao lado; o passo completo é baixar
também a assinatura e verificar com a chave pública da Canonical
importada de fonte independente, conferindo a impressão digital
fora de banda antes de confiar nela. Não foi embutido no
`build-qemu.sh` para não importar chave sem essa conferência
manual prévia.

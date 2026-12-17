# Nome do projeto: NurArm OS

Decisão de Johnny em 17/12/2026: o projeto passa a se chamar **NurArm OS**
(Nura + ARM, a arquitetura dos celulares reaproveitados como desktop Linux).
Motivo: colisão direta de "NURA OS" com o postmarketOS, renomeado para
**Nura** em 27/09/2026 com pedido de marca. Checagem inicial em 17/12/2026
não encontrou "NurArm" em software; busca web não prova ausência de registro
no INPI, e "Arm" é marca da Arm Holdings — uso descritivo de arquitetura é
comum, registro de marca pode ter oposição.

## O que muda

Nome visível do produto: README, documentação, títulos, desktop/UI,
apresentação do Jarvis, splash e papel de parede.

## O que NÃO muda (identificadores legados)

Renomear identificador interno sem migração quebra o aparelho e o
instalador. Permanecem, como nomes internos legados:

- serviços e unidades `nura-*` (`nura-shell`, `nura-ld36`, `nura-wake`…)
- caminhos `/usr/share/nura`, `/run/nura`, `/var/lib/nura`, `~/.config/nura`
- sockets `/run/nura/ld36-live.sock`, `/run/nura/power.sock`
- variáveis de ambiente `NURA_*`
- módulos e scripts `nura_*.py`, `install-nura.sh`, helpers `nura-*`
- domínio de autenticação LD36 `NURA-LD36-AUTH1` (formato de fio)
- branches históricas e o nome do repositório até Johnny renomeá-lo nas
  configurações do GitHub (Settings → General → Repository name);
  o GitHub redireciona o endereço antigo após a troca.

Migração de identificadores, se um dia desejada, é frente própria com
alias, instalador e validação no aparelho — não uma troca de texto.

## Resíduos conhecidos

- O wordmark vetorial antigo (letras N-U-R-A desenhadas em
  `nura_ui.draw_nura_wordmark` e `src/components/NuraLogo.tsx`) ainda
  desenha "NURA"; a identidade nova entra pelo splash/papel de parede
  NurArm e o redesenho vetorial é frente visual separada.
- Arquivos de splash/wallpaper da frente de inicialização podem trazer
  textos próprios; ao mergear as duas frentes, conferir conflitos em
  `docs/SHA256SUMS` e nos arquivos de shell/splash.

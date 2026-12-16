# Arquivo histórico — árvore legada `src/` (M24)

Em 16/12/2026, por decisão do Johnny, a árvore legada
`device/nx591j/src/` (protótipo/VM) foi arquivada em
`archive/src-legado/`. A fonte viva e única do desktop é
`device/nx591j/v9/src/` — é ela que roda no NX591J, que o
instalador copia para `/usr/share/nura/src` no aparelho e que os
testes exercitam.

Por que saiu: manter duas árvores quase iguais obrigava espelhar
correções e já gerou divergência silenciosa (auditoria estática de
16/12/2026, achado M24). Nenhum arquivo era exclusivo da árvore
legada: os 18 módulos existem em `v9/src/` (8 eram byte a byte
idênticos; 10 já haviam divergido a favor da v9, que é a referência).

Regras do arquivo:

- **Não edite nem importe daqui.** Código novo vai em `v9/src/`.
- O instalador, os testes e as ferramentas não dependem desta pasta;
  o teste `tests/test_paridade_src_v9.py` trava isso.
- Para recuperar o estado exato anterior ao arquivamento:
  `git log --follow -- device/nx591j/archive/src-legado/` ou
  `git show <commit-anterior>:device/nx591j/src/nura_shell.py`.
- Apagar esta pasta de vez é decisão futura do Johnny; o histórico
  git preserva tudo de qualquer forma.

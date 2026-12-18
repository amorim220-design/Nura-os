# Alterações da revisão

- Imagens (wallpaper e capas) agora via `import`: funcionam no `vite build`.
- Minimizar esconde a janela sem desmontar o app (Terminal e Explorer mantêm o estado).
- Teclado virtual: sinal por janela (sem repetição de tecla), suporte a textarea, ç/acentos e símbolos extras.
- Clique direito dentro de janelas e campos mantém o menu nativo; Esc fecha menus.
- Toasts somem sozinhos; saída do Terminal e prévia do Explorer são selecionáveis.
- VFS: pastas somente leitura bloqueiam mkdir/nova pasta/colar; nomes duplicados e com "/" são recusados; ids únicos; validação do localStorage.
- Terminal: `ls -la`, `mkdir` com espaços, limite de 500 linhas, volta para `~` se a pasta for apagada.
- Performance: sem efeito colateral dentro do updater de estado.
- Boot só uma vez por sessão; zoom liberado no viewport.
- package.json limpo (removidas dependências não usadas), `dev` em localhost (`dev:lan` para rede), CI da demo web, `public/assets/aistudio` (7,7 MB sem uso) e `.env.example` removidos.

Pendente: gerar e versionar `package-lock.json` (trocar `npm install` por `npm ci` no CI), hospedar as fontes localmente, ligar `orientationPreference`/`touchDragEnhanced`, compartilhar a telemetria entre widget e app, ativar `strict` no tsconfig.

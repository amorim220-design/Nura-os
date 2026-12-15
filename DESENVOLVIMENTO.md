# Desenvolvimento e oportunidades do NURA OS

[Visão geral](README.md) · [Código Linux de referência](https://github.com/amorim220-design/Nura-os/tree/4ee81155e11de57ba069344c6f9fa26489ecb489) · [Como preservar o projeto](https://github.com/amorim220-design/Nura-os/blob/4ee81155e11de57ba069344c6f9fa26489ecb489/docs/PRESERVACAO.md)

## Diário de desenvolvimento
### 15/12/2026 — Botão combinado e limites de desempenho

O usuário confirmou imagem e áudio do Chromium na TV ao tocar uma vez em **TV + som**. A sessão foi iniciada novamente e o áudio A2DP voltou a 48 kHz. Sob reprodução de vídeo no navegador, a CPU ficou entre 98,9% e 99,5% em duas medições, mesmo com a taxa de envio adaptativo reduzida para cerca de 4 quadros por segundo. A temperatura observada foi 54–55 °C. A cadência adaptativa funcionou, mas não resolveu a saturação. Fica como prioridade investigar aceleração gráfica, composição X11 e decodificação do vídeo. O sincronismo e a recuperação após retirar o cabo seguem sem validação.

### 15/12/2026 — TV com imagem e som em um toque

O usuário confirmou que o botão **TV + som** iniciou o espelhamento e o áudio do Chromium juntos na prévia em RAM. Na [medição no Nubia](https://github.com/amorim220-design/Nura-os/commit/1d5a2330272d9382fae3cabb83935827d0d9d076), a transmissão reduziu o envio para cerca de 4 fps sob carga, mas a CPU ainda atingiu 99,5%. A prioridade é reduzir a carga do navegador e medir o sincronismo. A recuperação após retirar o cabo e a instalação permanente seguem pendentes.

### 15/12/2026 — Imagem e som do Chromium na TV

**Confirmado no Nubia.** O LD36 exibiu o Desktop em 720p. Durante o espelhamento, o Nubia encontrou o receptor Bluetooth e o usuário ouviu o áudio do Chromium na TV. A saída A2DP usou SBC estéreo a 48 kHz. O áudio de inicialização e os alto-falantes internos continuam pendentes.

**Estabilidade e desempenho.** Duas falhas de alinhamento na USB motivaram limitar as escritas a 4096 bytes. A sessão seguinte passou de 16 minutos e terminou pelo botão. Com o Chromium aberto, uma amostra de seis segundos chegou a 96,8% de CPU ocupada. Esse valor descreve o sistema inteiro.

**[Prévia em RAM e testes](https://github.com/amorim220-design/Nura-os/commit/78e8c36693f4d383b87227b7a0a7252b3ed6d097).** O botão TV + som e o ajuste automático entre 4 e 6 fps estão em teste no Nubia. O vídeo iniciou e o transporte A2DP voltou a ficar ativo. A economia de CPU ainda precisa de medição comparável. Sete testes locais verificaram controle, cancelamento, seleção de receptor e cadência.

**Próximas verificações.** Medir sincronismo e fluidez, comparar a CPU com o mesmo vídeo, retirar e reconectar o cabo em ensaio controlado e validar a inicialização persistente com recuperação disponível.

### 15/12/2026 — Controle da TV e primeira ativação do Bluetooth

Na [prévia do LD36](https://github.com/amorim220-design/Nura-os/commit/415761799516b966970d06e740d9fb24a251846c), o usuário iniciou e parou a transmissão pelo botão flutuante e confirmou letras mais nítidas em 720p. O emissor enviou 663 quadros em 113,78 segundos (5,83 fps). Dois testes simulados verificaram o controle. A recuperação após retirar o cabo e o uso prolongado continuam pendentes.

No NX591J, o controlador Bluetooth ligou em BR/EDR com o Wi-Fi ativo. A busca ainda não encontrou o receptor. O teste ALSA verificou 1.920 bytes de áudio sintético em memória. Faltam pareamento, som na TV e confirmação de persistência.

### 15/12/2026 — Desktop ao vivo na TV pelo LD36

A [prévia Linux](https://github.com/amorim220-design/Nura-os/commit/a5d5a5cfddf62b8e11ae8915d463446fa27227fe) passou da simulação para o teste físico no NX591J. O perfil de manutenção recusava o pedido inicial do LD36. Um perfil temporário com FunctionFS completou a negociação AOA e Mirror. A leitura simultânea do canal de retorno permitiu enviar 30 quadros de barras coloridas, confirmadas na TV.

O usuário viu as janelas se moverem e confirmou a barra de tarefas embaixo após ajustar a saída para 90°. A captura por memória compartilhada e a conversão com libyuv elevaram o envio de cerca de 3 para **5,94 fps em 720p**. Foram 180 quadros em 30,3 segundos. A maior temperatura amostrada foi 47 °C. A USB retornou ao perfil de manutenção.

A sessão terminou e a prévia ficou em RAM. Faltam controle de início e parada, uso prolongado, áudio e instalação permanente. O [relatório técnico](https://github.com/amorim220-design/Nura-os/blob/a5d5a5cfddf62b8e11ae8915d463446fa27227fe/components/ld36/README.md) explica os limites do teste e a adaptação da cópia pública.

### 15/12/2026 — SSH pelo hotspot sem USB

No Nubia, após a troca de Wi-Fi para um hotspot, uma nova sessão SSH pelo Remote.It confirmou a identidade do aparelho e autenticou por chave. O Desktop protegido continuou ativo no mesmo boot. A rota padrão usava Wi-Fi, o USB estava sem conexão de dados e os dois agentes registravam zero reinícios.

O teste confirmou o acesso após a troca de rede. Ainda falta verificar se o aparelho volta ao hotspot e aceita uma nova sessão após reiniciar.

### 15/12/2026 — Prévia de repouso e despertar no Nubia

O desligamento do painel pelo X11 impedia o retorno por toque no teste anterior. A [prévia para o NX591J](https://github.com/amorim220-design/Nura-os/commit/c052f7e8303dd9fc2b0f1061812c5674febaa6c4) mantém o sensor e o painel ativos, cobre a área de trabalho e reduz o brilho. Esse modo pode consumir mais energia e não bloqueia a sessão.

- **No aparelho, em RAM** — O teste por comando reduziu o brilho de 2048 para 1 e restaurou 2048. O usuário confirmou que conseguiu acordar o Desktop. Os registros não distinguem qual gesto foi usado.
- **Pendente** — A instalação permanente do despertar ainda depende do Recovery. O [roteiro de verificação](https://github.com/amorim220-design/Nura-os/blob/c052f7e8303dd9fc2b0f1061812c5674febaa6c4/device/nx591j/v9/desktop/wake/README.md) cobre toque, energia, volume, inatividade e reinício.

### 15/12/2026 — Inicialização automática do Remote.It validada no NX591J

- **Antes da atualização** — O SSH externo funcionou sem conexão USB de dados na sessão preparada manualmente.
- **Instalação** — A primeira tentativa parou antes da escrita porque uma verificação ainda esperava a versão anterior à L6.2. Após corrigir a comparação, o procedimento confirmou a versão instalada e a recuperação. A leitura integral da partição de boot conferiu com a nova imagem.
- **Após reiniciar** — O Desktop iniciou com a base somente leitura. Os agentes aguardaram a rede e iniciaram sem intervenção manual. Uma sessão SSH por chave pelo proxy externo confirmou o mesmo boot observado por USB, com ambos os agentes ativos e sem reinícios. O túnel de teste foi encerrado.
- **Pendente** — Validar a reconexão após trocar de Wi-Fi sem USB. A inicialização depende dos arquivos privados mantidos no cache do aparelho.

### 15/12/2026 — Acesso remoto após reiniciar o Nubia

- **No aparelho** — O SSH por chave via Remote.It funcionou em duas inicializações da L6.2. O cabo USB permaneceu conectado para diagnóstico. Após reiniciar, foi preciso recuperar o cadastro salvo pelo canal USB e reiniciar os agentes com o Wi-Fi disponível. Os dois túneis de teste foram encerrados.
- **Preparação local** — A imagem com inicialização automática passou pela comparação dos arquivos. O Nubia voltou ao Desktop em vez de entrar no Recovery e a bateria indicou 53%, abaixo dos 60% exigidos pelo procedimento. O boot original foi preservado.
- **Próximos testes** — Verificar se os agentes aguardam a rede, confirmar o Recovery com carga suficiente e validar separadamente a inicialização automática e a troca de Wi-Fi sem cabo.

### 14/12/2026 — Contribuições e licenciamento

Publicamos a [licença MIT para o material próprio](LICENCIAMENTO.md) na demonstração e na [linha de desenvolvimento Linux](https://github.com/amorim220-design/Nura-os/tree/f6efd2bd0f9d371b36750d42190b0d4958a8e436). O [guia de contribuição](CONTRIBUTING.md) indica os resultados esperados para foco de janelas e 21 casos simulados do LD36. A revisão conferiu o código dos testes sem repetir os ensaios. A próxima evidência procurada é a reprodução independente em outro computador.

### 14/12/2026 — Desktop L6.2 no Nubia Z17 Lite

- **No aparelho** — A área de trabalho iniciou com a base protegida contra escrita. Em duas pesquisas no Chromium com teclado virtual, o monitor coletou 1.117 amostras em cerca de 75 segundos com a janela em tamanho normal. Nenhuma indicou perda dos quatro controles monitorados. Ainda falta medir o consumo de CPU durante reprodução de vídeo.
- **Energia** — Na tomada, a carga indicada passou de 75% para 77% com a sessão manual desligada. Uma prévia temporária do painel separou a corrente da bateria do estado do botão. Falta integrar a mudança. O toque não despertou a tela após o apagamento automático.
- **Conectividade** — O acesso remoto temporário funcionou na rede inicial. Após a troca de rede, a conexão falhou antes da negociação SSH. Falta verificar a reconexão sem cabo. Pareamento Bluetooth e áudio de inicialização aguardam teste físico.
- **Em laboratório** — Os testes do [LD36](https://github.com/amorim220-design/Nura-os/tree/4ee81155e11de57ba069344c6f9fa26489ecb489/components/ld36) cobrem protocolo e transporte simulado. A imagem na TV ainda precisa de validação com o adaptador.
- **Próximo passo** — Registrar um procedimento reproduzível para investigar o despertar por toque, com duração da inatividade, estado da tela e resultado de cada forma de despertar.

## Oportunidades de apoio

Critérios consultados em 14/12/2026. Verificar os termos novamente antes de cada inscrição. A OpenAI confirmou o recebimento da candidatura do NURA ao Codex for Open Source em 14/12/2026. A seleção está pendente.

| Programa | O que oferece | Próxima ação |
|---|---|---|
| [GitHub Sponsors](https://docs.github.com/en/sponsors/getting-started-with-github-sponsors/about-github-sponsors) | O Brasil está entre as regiões atendidas. A comunidade pode apoiar mantenedores diretamente. | Preparar uma descrição pública das entregas que o apoio financiaria, como testes de vídeo em hardware real. O cadastro financeiro é privado e depende do titular. |
| [Codex for Open Source](https://developers.openai.com/community/codex-for-oss) | Seis meses de ChatGPT Pro com Codex para selecionados. O programa também avalia projetos que expliquem sua importância para o ecossistema. | Mostrar exemplos verificáveis de reutilização do código, revisões e testes. O alcance externo do NURA ainda precisa ser demonstrado. [Formulário oficial](https://openai.com/form/codex-for-oss/). |
| [Claude para código aberto](https://claude.com/contact-sales/claude-for-oss) | Seis meses de assinatura para selecionados. Os [termos](https://www.anthropic.com/claude-for-oss-terms) exigem conta GitHub com pelo menos dois anos, atividade pública nos 90 dias anteriores e contribuição em projeto com licença aprovada pela OSI, entre outros critérios. | Rever em 15/01/2028, quando a conta atual completa dois anos. A data por si só não garante aprovação. |

## Preparação para futuras candidaturas

- [ ] Inventariar autoria, licenças e permissões dos componentes. A MIT cobre o material próprio. A auditoria de componentes externos continua aberta.
- [x] Documentar os testes locais do Desktop L6.2 e do LD36 com versão e resultado esperado.
- [ ] Registrar contribuições externas aceitas, projetos que reutilizam componentes e relatos de uso em outros aparelhos. Vincular as evidências públicas e indicar o período medido.
- [ ] Em cada entrega, registrar data, mudança, resultado, limitação, próxima ação e link para o código quando disponível. Manter registros brutos e identificadores privados fora do repositório.

### Resumo do projeto para candidaturas

O NURA OS investiga como reaproveitar celulares como computadores Linux. O primeiro alvo é o Nubia Z17 Lite. O projeto documenta a inicialização protegida, a interação por toque em janelas X11 e os testes de um adaptador de vídeo. O apoio ajudaria a revisar mudanças, tornar os testes reproduzíveis e separar as partes reutilizáveis das adaptações específicas do aparelho.

# NurArm OS

O NurArm transforma um celular em uma área de trabalho Linux com janelas, navegador e teclado na tela. O primeiro aparelho de referência é o **Nubia Z17 Lite (NX591J)**, com postmarketOS e kernel Linux V9.

**Última verificação em 13 de dezembro de 2026.** A v5 iniciou no aparelho com a partição de dados protegida. A versão L6.2 rodou em sessões temporárias e fez duas pesquisas reais no Chromium. O boot da L6.2 ainda não foi confirmado.

| Quero… | Onde começar |
|---|---|
| Entender o que funciona, os limites e as próximas tarefas | [Estado do NX591J e histórico](device/nx591j/v9/README.md) |
| Estudar janelas, foco e teclado | [Desktop X11 L6.2](device/nx591j/v9/desktop/desktop.py) e [módulos Python](device/nx591j/v9/src) |
| Reutilizar o protocolo do adaptador de TV | [LD36 para Linux](components/ld36/README.md) |
| Começar em outro modelo de celular | [Guia de portabilidade](docs/ports/README.md) |
| Preservar o projeto sem vazar dados | [Política de publicação e recuperação](docs/PRESERVACAO.md) |

## Testar sem conectar o celular

Com Python 3.10 ou mais recente, na raiz desta branch, execute os comandos abaixo. O primeiro simula a interface. Os quatro seguintes exercitam o protocolo em memória. Nenhum deles precisa de acesso ao USB ou à internet.

```sh
python3 -B device/nx591j/v9/desktop/test_l62.py
python3 -B components/ld36/test_mirror.py
python3 -B components/ld36/aoa_test.py
python3 -B components/ld36/stream_test.py
python3 -B components/ld36/stream_ep0_test.py
```

O [teste de campo de texto](device/nx591j/v9/desktop/check.html) pode ser aberto diretamente no navegador. O teste automatizado da página usa Node.js com `node device/nx591j/v9/desktop/check_test.cjs`. Para conferir o inventário de fontes em Linux, execute `sha256sum -c docs/SHA256SUMS`.

## Histórico preservado

A raiz contém a demonstração web em React com telemetria simulada. Os diretórios [src de novembro](device/nx591j/src), [testes antigos](device/nx591j/tests) e [VM QEMU](device/nx591j/vm) preservam a geração anterior. O código de dezembro está isolado em [v9](device/nx591j/v9). A VM não representa o hardware real do Nubia.

Esta branch reúne fontes selecionadas e resultados técnicos. As imagens de disco, o sistema instalado, as credenciais, os componentes proprietários e o ambiente completo de compilação ficam fora da publicação. Não há instalador universal. O navegador experimental roda com isolamento reduzido. Evite usar contas, senhas e dados sensíveis.

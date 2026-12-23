# NURA OS

## English — Project overview

NURA OS is an open-source experiment in extending the useful life of older smartphones by turning them into Linux desktop computers. Its first hardware target is the Nubia Z17 Lite (NX591J), using a postmarketOS-based Linux environment.

**Documented hardware results:** landscape X11 desktop with touch input, virtual keyboard, Chromium, Wi-Fi, USB SSH, Bluetooth audio and experimental 720p TV output through the LD36 adapter. These are development observations, not a production-ready release or a guarantee of compatibility with other phones.

**Development priorities:**
- Improve desktop stability, touch gestures and suspend/resume reliability.
- Reduce Chromium and display-streaming CPU load.
- Validate charging, battery life and Bluetooth reconnection.
- Improve reproducible tests and document the process of porting to additional devices.

**Contribute:** start with [CONTRIBUTING.md](CONTRIBUTING.md) and the [development journal](DESENVOLVIMENTO.md). Reports, reproducibility checks, documentation translations and device-porting research are welcome. Clearly distinguish simulated tests from physical hardware results.

The web demo on the main branch simulates hardware indicators; the Linux implementation is available in the linked snapshot branch below. See the [license and scope](LICENCIAMENTO.md) for distribution details.


O NURA OS explora como usar um celular como computador de mesa. No **Nubia Z17 Lite (NX591J)**, o projeto já inicia uma área de trabalho Linux em paisagem, com janelas, teclado virtual e Chromium. Na prévia em RAM, o LD36 exibiu o Desktop na TV em 720p e o som do Chromium chegou à TV por Bluetooth.

**[Explorar o código Linux](https://github.com/amorim220-design/Nura-os/tree/snapshot/nura-linux-20261213)** · [Histórico do Nubia](https://github.com/amorim220-design/Nura-os/blob/4ee81155e11de57ba069344c6f9fa26489ecb489/device/nx591j/v9/README.md) · [Guia para outros celulares](https://github.com/amorim220-design/Nura-os/blob/4ee81155e11de57ba069344c6f9fa26489ecb489/docs/ports/README.md)

[Diário de desenvolvimento, pendências e oportunidades de apoio](DESENVOLVIMENTO.md)

[Como contribuir e reproduzir os testes](CONTRIBUTING.md) · [Desenvolvimento Linux](https://github.com/amorim220-design/Nura-os/tree/dev/nura-linux) · [Licença MIT e escopo](LICENCIAMENTO.md)

**English** · NURA OS explores extending the useful life of older phones by turning them into Linux desktops. The first target is the Nubia Z17 Lite. The project documents protected boot, touchscreen window management and experimental video transport. [Run the desktop focus checks and 21 simulated LD36 tests without a phone](CONTRIBUTING.md).

## Por onde começar

| Objetivo | Onde encontrar |
|---|---|
| Experimentar a interface no navegador | A branch `main` contém a demonstração em React, TypeScript e Vite. Os indicadores de hardware são simulados. |
| Estudar o sistema que roda no celular | A branch `snapshot/nura-linux-20261213` reúne fontes selecionadas da versão Linux V9, baseada em postmarketOS. |
| Investigar o foco das janelas e o teclado | [Desktop X11 L6.2 em Python](https://github.com/amorim220-design/Nura-os/blob/4ee81155e11de57ba069344c6f9fa26489ecb489/device/nx591j/v9/desktop/desktop.py) |
| Entender a comunicação com o adaptador de TV | [LD36, testes e prévia física](https://github.com/amorim220-design/Nura-os/blob/1d5a2330272d9382fae3cabb83935827d0d9d076/components/ld36/README.md) |

## O que funciona no Nubia

Atualização de **15 de dezembro de 2026**. O [registro de código de 13 de dezembro](https://github.com/amorim220-design/Nura-os/commit/4ee81155e11de57ba069344c6f9fa26489ecb489) foi publicado antes da confirmação do boot da L6.2. A tabela inclui observações posteriores no aparelho. Algumas melhorias ainda existem apenas em cópias de laboratório.

| Área | Resultado observado | Próxima verificação |
|---|---|---|
| Inicialização | A L6.2 iniciou no Nubia com a base do sistema protegida contra escrita. | Acompanhar a estabilidade em uso prolongado. |
| Tela e toque | Desktop X11 em 1920 × 1080 com toque. O despertar funcionou na [prévia em RAM](https://github.com/amorim220-design/Nura-os/tree/c052f7e8303dd9fc2b0f1061812c5674febaa6c4/device/nx591j/v9/desktop/wake). | Verificar cada gesto, o repouso após dez minutos e a persistência após reiniciar. |
| Chromium | A pesquisa com teclado virtual funcionou com os controles da janela visíveis. | Reduzir a carga do navegador. A CPU total chegou a 99,5% mesmo com o envio limitado a 4 fps. |
| Rede e USB | Wi-Fi, navegação e SSH por USB funcionaram. O Remote.It iniciou automaticamente e o SSH por chave funcionou após o reinício e, em outro teste, após a troca para um hotspot sem USB. | Verificar a reconexão ao hotspot após reiniciar. |
| Bateria | Na tomada, a estimativa subiu de 75% para 77% com a sessão manual desligada. Uma prévia do painel mostrou a corrente real no PC. | Integrar a indicação de carga separada do botão manual e medir a autonomia. |
| Bluetooth e áudio | Pareamento e áudio do Chromium confirmados na TV via A2DP. | Verificar sincronismo, reconexão, alto-falantes internos e som de inicialização. |
| TV via LD36 | Vídeo 720p por mais de 16 minutos. Em novo teste, imagem e áudio começaram com um toque. | Comparar carga da CPU e fluidez, testar retirada do cabo e preparar integração permanente. |

**Uma descoberta importante sobre a bateria.** O aviso de sessão manual interrompida pode aparecer mesmo quando a bateria recebe energia. Para diagnosticar a carga, compare a corrente líquida da bateria com a evolução do percentual. O limite configurado na entrada USB, sozinho, não informa quanto está entrando na bateria.

## Executar a demonstração web

Com Git, Node.js e npm instalados, execute na pasta em que deseja guardar o projeto.

```sh
git clone https://github.com/amorim220-design/Nura-os.git
cd Nura-os
npm install
npm run dev -- --host 127.0.0.1
```

Abra o endereço local mostrado pelo Vite. Explore o [gerenciador de janelas](src/window-manager), os [aplicativos](src/apps) e os [temas](src/themes). Para verificar os tipos do código, execute `npm run lint`.

## Testar componentes Linux sem o celular

Use uma pasta separada da demonstração web. Os testes abaixo usam Python 3.10 ou superior e simulam a interface e o protocolo do LD36.

```sh
git clone --single-branch --branch snapshot/nura-linux-20261213 https://github.com/amorim220-design/Nura-os.git Nura-linux
cd Nura-linux
python3 -B device/nx591j/v9/desktop/test_l62.py
python3 -B components/ld36/test_mirror.py
python3 -B components/ld36/aoa_test.py
python3 -B components/ld36/stream_test.py
python3 -B components/ld36/stream_ep0_test.py
```

Esses testes não validam o boot de outro aparelho nem a transmissão física para uma TV.

## Contribuir e preservar o projeto

Ao relatar uma falha, inclua o modelo do aparelho, a versão, os passos para reproduzir o problema e o resultado observado. Indique se o teste ocorreu no aparelho, em uma máquina virtual ou em uma simulação.

A publicação contém uma seleção de fontes e documentação. Não inclui imagens de partições, credenciais, firmware proprietário ou um instalador universal. O Chromium experimental tem isolamento reduzido. Evite usá-lo com contas e dados sensíveis.

Antes de publicar arquivos, consulte o [guia de preservação](https://github.com/amorim220-design/Nura-os/blob/4ee81155e11de57ba069344c6f9fa26489ecb489/docs/PRESERVACAO.md). Para adaptar o NURA a outro modelo, comece pelo [guia de portabilidade](https://github.com/amorim220-design/Nura-os/blob/4ee81155e11de57ba069344c6f9fa26489ecb489/docs/ports/README.md).

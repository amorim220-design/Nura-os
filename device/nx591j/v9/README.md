# Nubia Z17 Lite · NX591J

## Estado em 13/12/2026

| Área | Evidência | Pendente |
|---|---|---|
| Inicialização | Candidato L v5 confirmado no aparelho, kernel 7.2.3-msm8956-nura-v9. Base ext4 somente leitura com norecovery e camada temporária em RAM | Confirmar L6.2 desde uma partida completa |
| Desktop | Xorg em paisagem 1920 × 1080, framebuffer, toque evdev e shell Python/Cairo | Validar toque com o dedo na L6.2, rotação e uso prolongado |
| Chromium 159 | Pesquisas reais na barra e no campo do Google com Matchbox | Rever isolamento antes de uso com dados sensíveis |
| Rede | Wi-Fi com reconexão, DNS, relógio e SSH sobre USB NCM em V9 | Testar retomada após suspensão |
| Energia | Leitura de bateria PMI8950, brilho e controle manual de carga de tomada na v5 | Autonomia e estabilidade térmica |
| Bluetooth e áudio | Frentes abertas | Testar Bluetooth WCNSS e áudio TAS2555/ADSP separadamente |
| TV | [Sessão LD36 em memória](../../../components/ld36/README.md) | Ensaio USB físico, codificação e imagem na TV |

## Como chegamos aqui

1. **Novembro.** O desktop inicial desenhava diretamente no framebuffer. O protótipo e a VM foram preservados na árvore anterior.
2. **Dezembro, V9.** USB NCM e SSH permitiram observar o sistema em execução. A proteção do armazenamento foi mantida. A disponibilidade de Wi-Fi foi comprovada por conexão e navegação.
3. **L v5.** O Chromium passou a coexistir com janelas do NurArm sobre X11. A otimização de pintura podia deixar a moldura sem atualização após maximizar. O teclado era recriado a cada abertura.
4. **L6 e L6.1.** O shell passou a tratar Expose, reutilizar o teclado e separar o foco do shell do foco do X11. No aparelho, restaurar a janela deixava o foco na raiz do servidor. A correção recupera esse caso e preserva janelas de diálogo.
5. **L6.2.** O Matchbox inicia oculto com a opção `-xid` em paralelo com o Chromium. Se o identificador não estiver disponível, há retorno ao modo convencional. Um pedido imediato ainda pode esperar pelo fim do carregamento.

## Como interpretar os resultados

O código em [desktop](desktop) foi usado em sessão temporária, com um perfil descartável. Os arquivos de [src](src) vieram de uma cópia local do sistema de arquivos. Os hashes de nura_shell.py e nura_window.py foram confrontados com o aparelho. O ambiente completo requer serviços do NurArm em /run/nura, Xorg, libX11, Python, pycairo, Matchbox e Chromium. Os testes simulados não medem a latência do aparelho.

- Na L6.1, a primeira abertura demorou 2.573 ms. Na L6.2 o preparo levou 2.523 e 2.605 ms em segundo plano. Com o teclado já preparado, o primeiro pedido levou 198 e 237 ms até a confirmação de geometria pelo X11. São duas sessões, sem garantia de desempenho geral.
- Cliques X11 sobre as teclas virtuais produziram quatro letras e zero eventos de perda de foco no campo de diagnóstico. Após minimizar e restaurar, a barra de endereço aceitou a letra seguinte.
- Duas buscas reais, retorno e rolagem produziram 1.117 amostras em 75,01 s. As quatro regiões internas dos controles permaneceram iguais à referência. O intervalo entre amostras limita a detecção de oscilações. Maximizar, restaurar, minimizar e fechar foram observados separadamente.
- A imagem candidata foi validada offline com QEMU e 36 módulos. Das 438 entradas do ramdisk, só o Desktop mudou. O kernel e o DTB foram mantidos. A validação não comprova inicialização física da imagem.

## Decisões específicas deste aparelho

Manter o limite de quatro núcleos até validar a alimentação do cluster maior. Ativar a Adreno 510 sem a alimentação adequada já travou o sistema ao carregar o driver de vídeo. A configuração de toque, o eixo invertido, a rotação e os caminhos do hardware são específicos da placa. O boot protegido verifica o armazenamento antes de montar a camada inferior.

## Próximas verificações

1. Confirmar boot, bateria, armazenamento protegido, Wi-Fi e canal independente de manutenção depois de instalar a candidata em aparelho de teste autorizado.
2. Verificar perda de foco com dedo, acentos, alternância entre aplicativos e falhas de inicialização do teclado. Tratar encerramento prematuro do pipe do Matchbox.
3. Rever `--no-sandbox` e o acesso local ao Xorg. O protótipo não é adequado para dados privados.
4. Investigar Bluetooth, áudio e vídeo externo separadamente. Manter registro de cada alteração, teste e retorno.

## Fonte única e árvore legada (M24)

`v9/src/` é a árvore que roda no NX591J e a referência para correções do aparelho. `../src/` é a árvore legada do protótipo/VM, ainda usada pelo instalador genérico e pela prévia do CI; ela não foi apagada nem arquivada — essa decisão é do Johnny. Enquanto as duas coexistirem, vale o teste `../tests/test_paridade_src_v9.py`: os 8 arquivos byte a byte idênticos têm que continuar idênticos (correção em um exige a mesma correção no outro), os 10 divergidos estão declarados, os 3 exclusivos da v9 (boot e carga) idem, e arquivo novo em qualquer árvore precisa ser classificado no teste.

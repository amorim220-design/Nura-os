# Como trazer o NurArm para outro aparelho

Abra uma pasta device/<fabricante-modelo> para cada placa. Registre as evidências no formulário abaixo. Um telefone com SoC parecido pode ter tela, painel de toque, PMIC, reguladores, firmware e particionamento diferentes.

| Etapa | Evidência de conclusão |
|---|---|
| Identificar a placa | Modelo, variante, arquitetura, origem e revisão das fontes do kernel |
| Preparar recuperação | Cópias privadas verificadas, canal de resgate independente e retorno documentado |
| Inicializar sem alterar dados | Log minimizado, montagem inferior protegida e camada temporária comprovadas |
| Exibir o desktop | Resolução, orientação, profundidade de cor, toque nos quatro cantos e teclado |
| Habilitar rede | Testar DNS e navegação. Separar presença do driver, criação da interface e conexão |
| Validar energia | Bateria, fonte de energia, limites e reação térmica confirmados para esta placa |
| Integrar periféricos | Registrar áudio, Bluetooth, USB e vídeo externo como resultados independentes |

## O que reaproveitar

Comece pelo protocolo em memória e pelos testes de interface. No Desktop, isole dimensões, escala, orientação, fonte de entrada, caminhos e serviços. Substitua a integração com energia e rede pelos serviços da nova plataforma antes de habilitar ações físicas.

Não reutilize imagens de boot, números de partição, DTBs, calibração, endereços de memória, políticas de carga ou módulos binários do NX591J em outro modelo. Confirme a licença de cada fonte, driver e firmware antes de redistribuir.

## Registro mínimo por tentativa

- Modelo e revisão da placa
- Data e versão do código
- Uma hipótese e a alteração testada
- Ambiente usado, incluindo se foi simulação ou aparelho
- Evidência observada e critérios que falharam
- Procedimento de retorno e resultado
- Próxima pergunta a testar

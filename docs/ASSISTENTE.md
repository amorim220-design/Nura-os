# Assistente pessoal do NurArm OS (Jarvis)

Pedido do Johnny (16/12/2026): "Quero que a IA funcione como o
Jarvis do Homem de Ferro!" — assistente pessoal do desktop, conversa
por texto e voz, responde falando e em painel visual, executa ações
do sistema e confirma antes do que é destrutivo. Nome configurável
(padrão "Jarvis", uso pessoal); personalidade própria em pt-BR, sem
copiar personagem de ninguém.

## O que já funciona

- **Painel no desktop**: app "Jarvis" no catálogo (src/ e v9/src/,
  paridade byte a byte), janela com conversa, campo de texto e botão
  "Segurar e falar" (push-to-talk). Estado real no topo: online ou
  modo local.
- **CLI**: `nura-assistant [--status|--voz|--falar] [pergunta...]`,
  instalada pelo instalador oficial junto com exemplo de config em
  `/etc/nura/assistant.json.exemplo`.
- **Conversa online com o Muse**: provedor padrão é a API do
  Muse (Anthropic, `/v1/messages`), chave no aparelho em arquivo
  0600. **A conexão é do NurArm para a API, iniciada pelo aparelho** —
  não é acesso remoto de ninguém ao NurArm, nem SSH. Provedor
  compatível com OpenAI continua trocável por config. O modelo
  apenas propõe ações em JSON; quem valida e executa é
  `nura_assistant.Actions`, contra registro fechado.
- **Administrador do sistema**: monitor contínuo de desempenho
  (carga, temperatura, memória, serviços `nura-*`) com alertas no
  painel e registro em `~/.local/state/nura/assistant-admin.log`;
  autocorreção somente de lista permitida e reversível (reiniciar
  serviço `nura-*` caído — só diz "reiniciado" com
  `is-active=active` provado depois; unidade fora do systemd,
  ex. `nura-protected`, responde que não reiniciou, com o motivo —,
  limpar cache do NurArm, reaplicar brilho), tudo logado; ideias de melhoria como **propostas** para o Johnny
  aprovar, nunca aplicadas sozinhas.
- **Ações pelas fronteiras existentes** (nunca shell livre, nunca
  sudo geral):
  - `status_sistema` — CPU/temperatura/RAM/bateria, somente leitura;
  - `abrir_app` — catálogo interno/.desktop via `shell.launch`;
  - `brilho` — helper sudo estreito `nura-brightness <device>
    <valor cru 1..max>` (percentual convertido pelo
    `max_brightness` do backlight real; sem backlight exposto,
    responde indisponível);
  - `espelhar_tv` — serviço LD36 em `/run/nura/ld36-live.sock`
    (status/start/stop); sem serviço, responde indisponível real;
  - `listar_arquivos` — confinado à pasta do usuário;
  - `carga` e `energia` — destrutivas, exigem confirmação ("sim").
- **Voz**: push-to-talk grava com `arecord` (argv fixo, arquivo
  temporário 0600); STT/TTS pela API do provedor ou ferramentas
  locais quando presentes (whisper.cpp, piper, espeak-ng). Sem
  ferramenta, erro honesto — nada é fingido.
- **Diagnóstico de voz**: `nura-assistant --voz-diagnostico` (somente
  leitura) separa o que falta: PCM de captura/reprodução em
  `/dev/snd` (kernel/ADSP/codec — pacote não cria), `alsa-utils`,
  `whisper-cli` + modelo em `~/.local/share/nura/whisper.bin`,
  `espeak-ng` ou `piper` + modelo pt-BR em
  `~/.local/share/nura/piper.onnx`. O instalador instala
  `alsa-utils` + `espeak-ng` (falha = aviso); whisper/piper e os
  modelos são opcionais do dono. Sem PCM físico, microfone e fala
  seguem indisponíveis mesmo com os pacotes.
- **Modo local (sem chave/rede)**: status, hora, brilho, espelhar na
  TV, abrir aplicativo e ajuda, por comandos em pt-BR. O assistente
  diz que está em modo local, e a bolinha do desktop mostra
  "Modo local - sem chave" com anel/ponto apagados — avatar sem
  chave não finge conexão com o Muse.

## Configuração e chave

A chave fica **no aparelho**, fora do repositório, em
`~/.config/nura/assistant.json` com permissão **0600** (arquivo com
chave e permissão aberta é recusado) ou na variável
`NURA_ASSISTANT_API_KEY`:

```json
{"name": "Jarvis", "provider": "anthropic",
 "base_url": "https://api.anthropic.com/v1",
 "model": "claude-sonnet-4-5", "api_key": "SUA-CHAVE",
 "speak": true}
```

Muse não oferece STT/TTS: voz usa whisper.cpp/espeak-ng/piper
locais ou um provedor de voz separado configurado.

`base_url`/`model` trocáveis: qualquer provedor compatível com
OpenAI serve, inclusive um servidor local na rede de casa.

## Privacidade e custos

- Sem chave configurada, **nada sai do aparelho**: modo local puro.
- Com chave, texto da conversa (e áudio do push-to-talk, se usar
  STT/TTS por API) vai para o provedor escolhido — custo por uso
  dele; modelos pequenos custam centavos por conversa. Nenhuma API
  paga é padrão: o padrão sem chave é offline.
- Histórico só em memória (últimas rodadas), não gravado em disco.
- Ações destrutivas sempre pedem confirmação; o modelo não tem
  shell, não tem sudo geral e não inventa estado do sistema.

## Limites honestos do administrador

- **Automático**: monitorar e alertar; autocorreção da lista
  permitida acima, sempre logada.
- **Pede aprovação**: carga, reiniciar/desligar, e qualquer ideia de
  melhoria (proposta nunca vira mudança sozinha).
- **Nunca faz**: shell livre, sudo geral, apagar arquivos do
  usuário, gravar partições, instalar código sem o caminho
  `nura-update`, ou abrir acesso remoto ao aparelho.

## Wake word ("Jarvis") — etapa documentada

Escuta contínua **não** está implementada, de propósito: sem modelo
de wake word validado no NX591J, seria promessa falsa e dreno de
bateria/CPU (só 4 núcleos online hoje). Caminho quando validar no
aparelho: modelo pequeno local (ex.: openWakeWord) rodando como
`dev`, push-to-talk continua como fallback, e o microfone só abre
após a palavra — com indicador visual no painel.

## Validar no aparelho

1. Instalar a dev atualizada e abrir o app Jarvis no desktop.
2. Sem chave: pedir "status", "brilho 40", "ajuda" (modo local).
3. Com chave 0600: conversa livre, "abrir terminal", ação destrutiva
   pedindo confirmação.
4. Push-to-talk: microfone real (`arecord -l`), STT/TTS por API ou
   espeak-ng local, latência e qualidade da voz.
5. Espelhar na TV pelo assistente após o serviço LD36 (PR #15).

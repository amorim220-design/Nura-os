# Contribuir com o NURA OS

**English** · NURA OS explores using an older Android phone as a Linux desktop. The Nubia Z17 Lite is the first target. You can reproduce window focus checks and exercise the LD36 video protocol with synthetic data on a computer. Follow the commands below and report the commit, Python version, expected result and actual result. Hardware video output remains unverified. Contributions in English or Portuguese are welcome.

## Primeira contribuição sem celular

Use Git e Python 3.10 ou superior. O exemplo usa um terminal Linux. No Windows com o Python Launcher, substitua `python3` por `py -3`. Use uma pasta nova. Execute sem otimizações do Python para manter as verificações com `assert`.

```sh
git clone --single-branch --branch dev/nura-linux https://github.com/amorim220-design/Nura-os.git Nura-lab
cd Nura-lab
git rev-parse HEAD
python3 --version
python3 -B device/nx591j/v9/desktop/test_l62.py
python3 -B components/ld36/aoa_test.py
python3 -B components/ld36/test_mirror.py
python3 -B components/ld36/stream_test.py
python3 -B components/ld36/stream_ep0_test.py
```

Para reproduzir a revisão documentada, use `git switch --detach f6efd2bd0f9d371b36750d42190b0d4958a8e436` dentro da cópia nova antes dos testes. Para propor mudanças, trabalhe a partir da ponta de `dev/nura-linux`.

| Script | Resultado esperado na revisão documentada | O que se verifica |
|---|---|---|
| `test_l62.py` | Mensagens com `PASS` e hash SHA-256 do Desktop | Recuperação de foco, preservação do foco de outro aplicativo e fechamento das janelas corretas |
| `aoa_test.py` | 6 testes, `OK` | Negociação e recusa de reenumeração simulada |
| `test_mirror.py` | 6 testes, `OK` | Mensagens de controle e pacotes de vídeo |
| `stream_test.py` | 5 testes, `OK` | Fragmentação, tempo limite e desconexão |
| `stream_ep0_test.py` | 4 testes, `OK` | Transição do controle para o fluxo de dados |

Os 21 casos do LD36 usam dados sintéticos. Uma execução bem-sucedida não confirma imagem na TV. O teste do Desktop usa objetos simulados e não mede a latência do teclado no aparelho.

## Onde ajudar

1. **Foco de janelas** — Consulte [test_l62.py](https://github.com/amorim220-design/Nura-os/blob/dev/nura-linux/device/nx591j/v9/desktop/test_l62.py). Proponha um caso em que o teclado é aberto e o usuário troca de aplicativo antes da primeira tecla. Verifique se o navegador respeita a troca.
2. **Vídeo** — Consulte [stream_test.py](https://github.com/amorim220-design/Nura-os/blob/dev/nura-linux/components/ld36/stream_test.py). Proponha um teste de reconexão que detecte se dados incompletos da sessão anterior chegam à nova sessão.
3. **Outro modelo de celular** — Compare as diferenças de hardware com o [guia de portabilidade](https://github.com/amorim220-design/Nura-os/blob/dev/nura-linux/docs/ports/README.md). Comece por uma tabela de compatibilidade. Não grave imagens do NX591J em outro modelo.

## Como relatar e enviar

Abra uma [issue](https://github.com/amorim220-design/Nura-os/issues/new) com o modelo ou sistema do computador, commit, versão do Python, comando, resultado esperado e observado. Indique se foi simulação ou teste físico. Remova dados pessoais, endereços, identificadores e credenciais.

Direcione mudanças de Linux para `dev/nura-linux` e mudanças da demonstração web para `main`. Em cada proposta, explique o problema e inclua o resultado dos testes afetados. Envie somente material que você tem direito de compartilhar. Consulte o [escopo da licença MIT](LICENCIAMENTO.md).

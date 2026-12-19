#!/usr/bin/env python3
"""Leitura honesta da GPU (Etapa A da frente GPU estavel).

Por que render node sozinho nao basta neste aparelho: o driver de
display (msm/dpu) registra card e render node DRM mesmo com a
Adreno desligada no device tree (status="disabled" no boot atual).
Foi assim que o Modo jogo reportava gpu=on com a GPU desligada --
enganoso. GPU de verdade aqui exige as duas evidencias:

  1. no do device tree da GPU (compatible com "adreno" ou no
     "gpu@...") habilitado (status ausente, "ok" ou "okay");
  2. render node DRM presente (/dev/dri/renderD* ou
     /sys/class/drm/renderD*).

Sem device tree legivel (ex.: maquina de desenvolvimento x86) o
render node volta a ser a unica evidencia e decide sozinho. Com
device tree legivel mas sem no de GPU, ou com o no disabled, a
resposta e False mesmo havendo render node do display.

Tambem mora aqui a chave das flags de GPU do Chromium:
NURA_CHROMIUM_GPU=on liga (explicito); qualquer outro valor --
inclusive ausente -- mantem o comportamento atual (software,
--disable-gpu no desktop). Ligar a chave nao liga a GPU: ela so
prepara o caminho para a sessao de validacao (Etapa B), com a
GPU ligada no DT por candidata propria e OK separado.
"""
import os

__all__ = ["dt_gpu_enabled", "render_node_present", "gpu_present",
           "chromium_gpu_enabled", "CHROMIUM_GPU_FLAGS",
           "CHROMIUM_GPU_ENV"]

CHROMIUM_GPU_ENV = "NURA_CHROMIUM_GPU"

# Flags da sessao com GPU (Etapa B): sem --disable-gpu, ANGLE sobre
# GLES via EGL (caminho natural do Freedreno/Adreno 510, que entrega
# GLES 3.1; sem isto o Chromium tenta GL desktop/Vulkan e pode cair
# para SwiftShader ou desligar o WebGL -- canvas preto com DOM vivo,
# investigacao de 19/12/2026), rasterizacao na GPU e sem a blocklist
# barrar o Freedreno antes da prova. Nada de Vulkan aqui: a Adreno
# 510 nao tem Vulkan aberto e ANGLE-Vulkan cairia em CPU. O desktop
# (v9/desktop/desktop.py) repete esta tupla literalmente porque os
# testes dele extraem as funcoes por AST; test_low_desktop trava a
# paridade entre as duas copias. Port web abre na janela de jogo
# desse mesmo desktop (open_web_game/ChromiumEmbedApp), entao
# navegador e jogo usam o mesmo backend; o Game Hub nao monta
# comando nem flags (entrada web sem launch_cmd).
CHROMIUM_GPU_FLAGS = ("--use-gl=angle",
                      "--use-angle=gles-egl",
                      "--enable-gpu-rasterization",
                      "--ignore-gpu-blocklist")


def chromium_gpu_enabled(environ):
    """True so com NURA_CHROMIUM_GPU=on (desligado por padrao)."""
    valor = (environ.get(CHROMIUM_GPU_ENV) or "").strip().lower()
    return valor in ("on", "1", "true", "yes")


def _read_bytes(path):
    try:
        with open(path, "rb") as f:
            return f.read(4096)
    except OSError:
        return None


def _dt_roots(proc_root, sys_root):
    return (os.path.join(proc_root, "device-tree"),
            os.path.join(sys_root, "firmware", "devicetree", "base"))


def _is_gpu_node(name, compatible):
    if b"adreno" in compatible:
        return True
    # "gpu@1c00000"; gpucc@ (clock controller) nao e a GPU.
    return name == "gpu" or name.startswith("gpu@")


def dt_gpu_enabled(proc_root="/proc", sys_root="/sys"):
    """True/False pelo DT; None sem DT legivel ou sem no de GPU.

    None tambem quando o DT existe mas nao descreve GPU nenhuma:
    quem chama decide (gpu_present trata DT legivel sem no como
    ausencia -- ver _dt_legivel)."""
    for root in _dt_roots(proc_root, sys_root):
        if not os.path.isdir(root):
            continue
        achou = False
        for base, dirs, _files in os.walk(root):
            # DT do aparelho e raso; teto evita varredura infinita
            # em arvore falsa/adulterada.
            if base[len(root):].count(os.sep) > 4:
                dirs[:] = []
                continue
            for name in list(dirs):
                node = os.path.join(base, name)
                compatible = _read_bytes(
                    os.path.join(node, "compatible")) or b""
                if not _is_gpu_node(name, compatible.lower()):
                    continue
                achou = True
                status = _read_bytes(os.path.join(node, "status"))
                if status is None:
                    return True     # sem status = habilitado no DT
                valor = status.split(b"\x00")[0].strip().lower()
                if valor in (b"", b"ok", b"okay"):
                    return True
        if achou:
            return False            # no existe, mas disabled
        return None
    return None


def _dt_legivel(proc_root, sys_root):
    return any(os.path.isdir(r) for r in _dt_roots(proc_root, sys_root))


def render_node_present(sys_root="/sys", dev_root="/dev"):
    """Render node DRM existe? (sozinho, nao prova GPU no NX591J)."""
    try:
        if any(n.startswith("renderD")
               for n in os.listdir(os.path.join(dev_root, "dri"))):
            return True
    except OSError:
        pass
    try:
        return any(n.startswith("renderD")
                   for n in os.listdir(
                       os.path.join(sys_root, "class", "drm")))
    except OSError:
        return False


def gpu_present(sys_root="/sys", dev_root="/dev", proc_root="/proc"):
    """GPU real utilizavel: DT habilitado E render node.

    DT com GPU disabled (boot atual) -> False, mesmo com o render
    node do display msm presente. DT legivel sem no de GPU ->
    False. Sem DT legivel -> render node decide."""
    dt = dt_gpu_enabled(proc_root, sys_root)
    if dt is False:
        return False
    if dt is None and _dt_legivel(proc_root, sys_root):
        return False
    return render_node_present(sys_root, dev_root)

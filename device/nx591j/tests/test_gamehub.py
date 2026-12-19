#!/usr/bin/env python3
"""NurArm OS — testes do NURA Game Hub.

Roda SEM o aparelho e SEM pytest:

    python3 test_gamehub.py

Saida: "TODOS OS TESTES PASSARAM" (exit 0) ou a lista de falhas (exit 1).

Todos os testes usam arvores de arquivos falsas em diretorios
temporarios: nenhum arquivo do sistema e tocado e nada e criado no
disco (a propria verificacao disso faz parte dos testes).
"""

import os
import random
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "v9", "src"))

import cairo  # noqa: E402

from nura_theme import Theme  # noqa: E402
from nura_ui import Painter  # noqa: E402
from nura_window import Window  # noqa: E402
from nura_input import TouchEvent  # noqa: E402

import nura_gamehub as GH  # noqa: E402
from nura_gamehub import GameEntry, GameHub  # noqa: E402

falhas = []

#: PATH "limpo" usado nos testes (o do host pode estar no Windows via /mnt,
#: o que deixa a busca de binarios lentissima)
LINUX_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


def check(nome, cond, detalhe=""):
    if cond:
        print("  [ OK ] %s" % nome)
    else:
        print("  [FALHA] %s %s" % (nome, detalhe))
        falhas.append(nome)
    return bool(cond)


def snapshot(base):
    """Lista de caminhos (relativos) de uma arvore — para comparar."""
    out = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames.sort()
        for n in sorted(filenames):
            p = os.path.join(dirpath, n)
            try:
                st = os.stat(p)
                out.append((os.path.relpath(p, base), st.st_size))
            except OSError:
                out.append((os.path.relpath(p, base), -1))
        for n in sorted(dirnames):
            out.append((os.path.relpath(os.path.join(dirpath, n), base) + "/",
                        -2))
    return sorted(out)


def write(path, content):
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with open(path, "w") as f:
        f.write(content)


def make_exec(path):
    with open(path, "w") as f:
        f.write("#!/bin/sh\nexit 0\n")
    os.chmod(path, 0o755)
    return path


class FakeShell(object):
    """Shell falso: registra o que o app pede, nao executa nada."""

    def __init__(self):
        self.theme = Theme("neon")
        self.launched = []
        self.confirmed = []
        self.notifications = []
        self.fullscreen = None
        self.launch_kwargs = []
        self.launch_ok = True
        self.web_opened = []
        self.web_ok = True

    def notify(self, msg, kind="info"):
        self.notifications.append((msg, kind))

    def confirm(self, title, message, on_ok=None):
        self.confirmed.append((title, message))
        if on_ok is not None:
            on_ok()

    def launch(self, cmd, priority=False, on_exit=None):
        self.launched.append(cmd)
        self.launch_kwargs.append({"priority": priority,
                                   "on_exit": on_exit})
        return getattr(self, "launch_ok", True)

    def open_web_game(self, url, title=None, priority=False,
                      on_exit=None):
        self.web_opened.append({"url": url, "title": title,
                                "priority": priority,
                                "on_exit": on_exit})
        return object() if getattr(self, "web_ok", True) else None

    def set_fullscreen(self, flag):
        self.fullscreen = bool(flag)


class ShellSemFullscreen(object):
    """Shell SEM set_fullscreen — o app nao pode quebrar com ele."""

    def __init__(self):
        self.theme = Theme("neon")
        self.launched = []
        self.confirmed = []
        self.notifications = []

    def notify(self, msg, kind="info"):
        self.notifications.append((msg, kind))

    def confirm(self, title, message, on_ok=None):
        self.confirmed.append((title, message))
        if on_ok is not None:
            on_ok()

    def launch(self, cmd):
        self.launched.append(cmd)


# ----------------------------------------------------------------------
# 1) scan_games
# ----------------------------------------------------------------------

def test_scan_games(tmp):
    print("\n=== scan_games (arquivos .desktop falsos) ===")
    apps = os.path.join(tmp, "applications")
    os.makedirs(apps)
    write(os.path.join(apps, "fakegame.desktop"),
          "[Desktop Entry]\nType=Application\nName=Fake Game\n"
          "Exec=/bin/true\nIcon=gamepad\nCategories=Game;ArcadeGame;\n")
    write(os.path.join(apps, "missinggame.desktop"),
          "[Desktop Entry]\nType=Application\nName=Missing Game\n"
          "Exec=nao-existe-xyz-123\nCategories=Game;\n")
    write(os.path.join(apps, "util.desktop"),
          "[Desktop Entry]\nType=Application\nName=Bloco de Notas\n"
          "Exec=notepad\nCategories=Utility;TextEditor;\n")

    before = snapshot(tmp)
    games = GH.scan_games(dirs=[apps])
    after = snapshot(tmp)

    names = [g.name for g in games]
    check("achou os 2 jogos declarados como Game",
          len(games) == 2, "achou %r" % (names,))
    check("'Fake Game' esta na lista", "Fake Game" in names, "%r" % names)
    check("categoria Utility nao entra na biblioteca",
          "Bloco de Notas" not in names, "%r" % names)

    fg = [g for g in games if g.name == "Fake Game"]
    check("Exec existente => jogavel", fg and fg[0].playable)
    check("Exec existente => launch_cmd preenchido",
          fg and fg[0].launch_cmd and "true" in fg[0].launch_cmd)
    check("kind == 'jogo'", fg and fg[0].kind == "jogo")
    check("plataforma derivada das categorias",
          fg and fg[0].platform == "Arcade", fg[0].platform)

    mg = [g for g in games if g.name == "Missing Game"]
    check("jogo sem executavel fica nao jogavel", mg and not mg[0].playable)
    check("jogo sem executavel tem motivo",
          mg and bool(mg[0].reason), mg[0].reason if mg else "")
    check("motivo cita o executavel ausente",
          mg and "nao-existe-xyz-123" in mg[0].reason,
          mg[0].reason if mg else "")

    check("scan_games NAO criou nada no disco", before == after,
          "%r != %r" % (before, after))


# ----------------------------------------------------------------------
# 2) scan_emulators
# ----------------------------------------------------------------------

def test_scan_emulators(tmp):
    print("\n=== scan_emulators (PATH real + emulador falso) ===")
    bindir = os.path.join(tmp, "bin")
    os.makedirs(bindir)
    fake = make_exec(os.path.join(bindir, "retroarch"))

    old_path = os.environ.get("PATH", "")
    os.environ["PATH"] = bindir + os.pathsep + LINUX_PATH
    try:
        emu = GH.scan_emulators()
        names = [e["name"] for e in emu]
        check("emulador falso (retroarch) detectado pelo PATH",
              "retroarch" in names, "%r" % names)
        check("cmd aponta para o binario real",
              any(e["cmd"] == fake for e in emu), "%r" % emu)
        check("todo emulador listado esta instalado=True",
              all(e["installed"] is True for e in emu))
        check("cada dict tem name/cmd/installed",
              all(set(["name", "cmd", "installed"]).issubset(e.keys())
                  for e in emu))

        cat = GH.emulator_catalog()
        check("catalogo lista os emuladores conhecidos",
              len(cat) >= 10, "%d" % len(cat))
        ausentes = [e for e in cat if not e["installed"]]
        check("emuladores ausentes marcados como nao instalados",
              all(e["cmd"] is None for e in ausentes))
    finally:
        os.environ["PATH"] = old_path


# ----------------------------------------------------------------------
# 3) scan_roms
# ----------------------------------------------------------------------

def test_scan_roms(tmp):
    print("\n=== scan_roms (arquivos de ROM falsos) ===")
    roms = os.path.join(tmp, "ROMs")
    os.makedirs(roms)
    with open(os.path.join(roms, "Zelda.gba"), "wb") as f:
        f.write(b"\x00" * 2048)
    sub = os.path.join(roms, "sub")
    os.makedirs(sub)
    with open(os.path.join(sub, "Mario.gba"), "wb") as f:
        f.write(b"\x00" * 1024)
    write(os.path.join(roms, "notas.txt"), "isto nao e uma rom\n")

    before = snapshot(tmp)
    found = GH.scan_roms(dirs=[roms])
    after = snapshot(tmp)

    names = [r.name for r in found]
    check("achou as 2 ROMs (.gba)", len(found) == 2, "%r" % names)
    check("'Zelda' encontrada", "Zelda" in names, "%r" % names)
    check("'Mario' encontrada (subpasta)", "Mario" in names, "%r" % names)
    check("arquivo que nao e ROM ignorado", "notas" not in names)
    check("kind == 'rom'", all(r.kind == "rom" for r in found))
    check("tamanho calculado", all(r.size_bytes > 0 for r in found))
    check("plataforma por extensao",
          all(r.platform == "Game Boy Advance" for r in found))
    check("scan_roms NAO criou nada no disco", before == after)

    # com um emulador instalado a ROM vira jogavel
    bindir = os.path.join(tmp, "bin2")
    os.makedirs(bindir)
    fake_mgba = make_exec(os.path.join(bindir, "mgba"))
    old_path = os.environ.get("PATH", "")
    os.environ["PATH"] = bindir + os.pathsep + LINUX_PATH
    try:
        found2 = GH.scan_roms(dirs=[roms])
        check("com emulador instalado a ROM fica jogavel",
              found2 and all(r.playable for r in found2))
        check("launch_cmd usa o emulador encontrado",
              found2 and all(r.launch_cmd and r.launch_cmd.startswith(
                  fake_mgba) for r in found2),
              found2[0].launch_cmd if found2 else "")
    finally:
        os.environ["PATH"] = old_path


# ----------------------------------------------------------------------
# 4) scan_roms nao cria diretorio
# ----------------------------------------------------------------------

def test_scan_roms_nao_cria(tmp):
    print("\n=== scan_roms nao cria pastas ===")
    alvo = os.path.join(tmp, "NaoExiste", "ROMs")
    check("a pasta alvo nao existe antes", not os.path.exists(alvo))
    GH.scan_roms(dirs=[alvo])
    GH.scan_roms(dirs=[os.path.join(tmp, "NaoExiste")])
    check("scan_roms NAO criou a pasta de ROMs", not os.path.exists(alvo),
          "agora existe: %s" % alvo)
    check("scan_roms NAO criou o diretorio pai",
          not os.path.exists(os.path.join(tmp, "NaoExiste")))


# ----------------------------------------------------------------------
# 5) scan_controllers
# ----------------------------------------------------------------------

def test_scan_controllers(tmp):
    print("\n=== scan_controllers (proc/dev falsos) ===")
    proc = os.path.join(tmp, "proc", "bus", "input")
    os.makedirs(proc)
    dev = os.path.join(tmp, "dev", "input")
    os.makedirs(dev)
    write(os.path.join(dev, "event3"), "")
    write(os.path.join(proc, "devices"),
          "I: Bus=0018 Vendor=0000 Product=0000 Version=0000\n"
          "N: Name=\"Test Gamepad\"\n"
          "H: Handlers=event3 js0\n"
          "B: PROP=0\n"
          "B: ABS=0\n"
          "\n"
          "I: Bus=0011 Vendor=0002 Product=0000 Version=0000\n"
          "N: Name=\"Touchscreen\"\n"
          "H: Handlers=event1\n")

    ctrls = GH.scan_controllers(proc_path=os.path.join(proc, "devices"),
                                dev_dir=dev)
    check("somente o joystick foi listado (touchscreen ignorado)",
          len(ctrls) == 1, "%r" % ctrls)
    if ctrls:
        c = ctrls[0]
        check("nome do controle lido do procfs",
              c["name"] == "Test Gamepad", c["name"])
        check("device aponta para o eventN",
              c["device"].endswith("event3"), c["device"])
        check("present=True quando o device existe", c["present"] is True)
        check("jsN tambem registrado", c["js"].endswith("js0"), c["js"])
    check("campos name/device/present presentes",
          all(set(["name", "device", "present"]).issubset(c.keys())
              for c in ctrls))

    # device ausente => present=False
    os.remove(os.path.join(dev, "event3"))
    ctrls2 = GH.scan_controllers(proc_path=os.path.join(proc, "devices"),
                                 dev_dir=dev)
    check("device ausente => present=False",
          ctrls2 and ctrls2[0]["present"] is False)

    # /dev/input/js* tambem e detectado (proc sem joystick)
    dev2 = os.path.join(tmp, "dev2", "input")
    os.makedirs(dev2)
    write(os.path.join(dev2, "js0"), "")
    proc2 = os.path.join(tmp, "proc2")
    os.makedirs(proc2)
    write(os.path.join(proc2, "devices"),
          "I: Bus=0011 Vendor=0002 Product=0000 Version=0000\n"
          "N: Name=\"Touchscreen\"\n"
          "H: Handlers=event1\n")
    ctrls3 = GH.scan_controllers(proc_path=os.path.join(proc2, "devices"),
                                 dev_dir=dev2)
    check("js0 encontrado pela varredura de /dev/input",
          any(c["device"].endswith("js0") for c in ctrls3), "%r" % ctrls3)


# ----------------------------------------------------------------------
# 6) graphics_status
# ----------------------------------------------------------------------

def test_graphics_status():
    print("\n=== graphics_status ===")
    g = GH.graphics_status()
    check("devolve um dict", isinstance(g, dict))
    check("'accel' e booleano", isinstance(g.get("accel"), bool),
          repr(g.get("accel")))
    check("'gl' e booleano", isinstance(g.get("gl"), bool))
    check("'drm' e lista", isinstance(g.get("drm"), list))
    check("'note' e texto nao vazio",
          isinstance(g.get("note"), str) and g["note"], repr(g.get("note")))
    check("nota coerente com a aceleracao",
          g["accel"] or g["note"].startswith(GH.NO_ACCEL_NOTE), g["note"])
    check("nota honesta quando nao ha GPU/OpenGL",
          (not g["accel"]) or "aceleracao 3D" in g["note"], g["note"])
    check("'drm' traz os conectores reais",
          all(set(["card", "connector"]).issubset(d.keys())
              for d in g["drm"]))
    # Etapa A: card/conector do display nao prova GPU; quem decide
    # e a leitura DT+render (injetada aqui).
    sem = GH.graphics_status(gpu=False)
    check("sem GPU real nao promete aceleracao",
          sem["gpu"] is False and sem["accel"] is False
          and sem["note"].startswith(GH.NO_ACCEL_NOTE), repr(sem))
    com = GH.graphics_status(gpu=True)
    check("accel so com GPU real e OpenGL",
          com["gpu"] is True and com["accel"] == com["gl"], repr(com))


# ----------------------------------------------------------------------
# 7) GameHub: instancia, draw, toques
# ----------------------------------------------------------------------

def test_hub(tmp):
    print("\n=== GameHub: instancia, desenho e toques ===")
    shell = FakeShell()
    hub = GameHub(shell=shell)
    check("titulo", hub.title == "NURA Game Hub", hub.title)
    check("icone", hub.icon == "gamepad", hub.icon)
    check("tamanho minimo", (hub.width, hub.height) == (1080, 680))
    check("tamanho minimo da janela",
          (hub.min_width, hub.min_height) == (640, 440))

    hub.game_dirs = [os.path.join(tmp, "applications")]
    hub.rom_dirs = [os.path.join(tmp, "ROMs")]
    hub.refresh()
    check("refresh achou os 2 jogos falsos", len(hub.entries) == 2,
          "%r" % [e.name for e in hub.entries])
    check("refresh achou as 2 ROMs", len(hub.roms) == 2,
          "%r" % [e.name for e in hub.roms])

    before = snapshot(tmp)

    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1920, 1080)
    ctx = cairo.Context(surf)
    p = Painter(ctx, shell.theme)

    ok = True
    try:
        hub.draw(p)
    except Exception as e:                                     # noqa: BLE001
        ok = False
        print("    excecao no draw: %r" % (e,))
    check("draw() em 1920x1080 sem janela nao levanta excecao", ok)

    win = Window(hub, x=120, y=90, shell=shell)
    ok = True
    try:
        for tab in range(4):
            hub.tab = tab
            hub.draw(p)
            hub.on_tick(0.016)
    except Exception as e:                                     # noqa: BLE001
        ok = False
        print("    excecao ao desenhar as abas: %r" % (e,))
    check("draw() das 4 abas nao levanta excecao", ok)

    # sem aceleracao 3D (estado real do aparelho) e sem nenhum jogo
    hub.gfx = {"accel": False, "gl": False, "drm": [],
               "note": GH.NO_ACCEL_NOTE}
    ok = True
    try:
        for tab in range(4):
            hub.tab = tab
            hub.draw(p)
    except Exception as e:                                     # noqa: BLE001
        ok = False
        print("    excecao no aviso de aceleracao: %r" % (e,))
    check("draw() com o aviso 'sem aceleracao 3D' nao levanta excecao", ok)

    hub.entries = []
    hub.roms = []
    ok = True
    try:
        hub.tab = 0
        hub.draw(p)
    except Exception as e:                                     # noqa: BLE001
        ok = False
        print("    excecao no estado vazio: %r" % (e,))
    check("draw() do estado vazio ('Nenhum jogo instalado') nao levanta "
          "excecao", ok)

    # instancia sem shell nenhum
    hub_solo = GameHub()
    ok = True
    try:
        hub_solo.draw(p)
        hub_solo.on_touch(TouchEvent("tap", 100, 100))
    except Exception as e:                                     # noqa: BLE001
        ok = False
        print("    excecao sem shell: %r" % (e,))
    check("GameHub sem shell instancia e desenha sem excecao", ok)

    # a busca de ROMs e adiada: a janela abre na hora
    hub3 = GameHub(shell=shell)
    hub3.game_dirs = [os.path.join(tmp, "applications")]
    hub3.rom_dirs = [os.path.join(tmp, "ROMs")]
    hub3.on_open()
    check("on_open abre sem esperar a busca de ROMs", hub3.roms == [],
          "%r" % [r.name for r in hub3.roms])
    hub3._open_time = time.time() - 10.0
    hub3.on_tick(0.016)
    check("a busca de ROMs acontece no tick seguinte", len(hub3.roms) == 2,
          "%r" % [r.name for r in hub3.roms])

    # 50 toques aleatorios
    random.seed(20261113)
    ok = True
    touched = 0
    try:
        for i in range(50):
            x = random.randint(0, 1919)
            y = random.randint(0, 1079)
            hub.on_touch(TouchEvent("tap", x, y))
            touched += 1
            hub.on_touch(TouchEvent("down", x, y))
            hub.on_touch(TouchEvent("up", x, y))
            hub.on_touch(TouchEvent("scroll", x, y, amount=random.uniform(
                -300, 300)))
            hub.on_touch(TouchEvent("drag", x, y, dx=0, dy=random.uniform(
                -50, 50)))
    except Exception as e:                                     # noqa: BLE001
        ok = False
        print("    excecao nos toques: %r" % (e,))
    check("50 taps aleatorios sem excecao", ok and touched == 50)

    after = snapshot(tmp)
    check("as interacoes NAO criaram nada no disco", before == after,
          "%r != %r" % (before, after))

    # fluxo real de lancamento
    shell.launched = []
    shell.confirmed = []
    entry = GameEntry(name="Fake Game", path="x", launch_cmd="/bin/true",
                      kind="jogo", playable=True)
    hub._launch_entry(entry)
    check("lancamento pede confirmacao", len(shell.confirmed) == 1,
          "%r" % shell.confirmed)
    check("lancamento executa depois da confirmacao",
          shell.launched == ["/bin/true"], "%r" % shell.launched)

    shell.launched = []
    hub._launch_entry(GameEntry(name="Quebrado", path="x", launch_cmd=None,
                                kind="jogo", playable=False,
                                reason="sem executavel"))
    check("item nao jogavel NAO e executado", shell.launched == [])

    # tela cheia
    hub.fullscreen = False
    hub._toggle_fullscreen()
    check("set_fullscreen do shell foi chamado", shell.fullscreen is True,
          repr(shell.fullscreen))
    hub._toggle_fullscreen()
    check("set_fullscreen alterna", shell.fullscreen is False)

    # shell sem set_fullscreen nao pode quebrar
    s2 = ShellSemFullscreen()
    hub2 = GameHub(shell=s2)
    ok = True
    try:
        hub2._toggle_fullscreen()
    except Exception as e:                                     # noqa: BLE001
        ok = False
        print("    excecao sem set_fullscreen: %r" % (e,))
    check("shell sem set_fullscreen nao quebra o app", ok)
    check("e o app avisa que o shell nao tem o metodo",
          any("set_fullscreen" in m for m, _ in s2.notifications),
          "%r" % s2.notifications)

    # escala e tema
    ok = True
    try:
        hub._change_scale(0.1)
        hub._change_scale(-0.1)
        hub._change_theme("gamer")
        hub._change_theme("neon")
    except Exception as e:                                     # noqa: BLE001
        ok = False
        print("    excecao em escala/tema: %r" % (e,))
    check("mudar escala/tema nao levanta excecao", ok)
    check("escala limitada a 0.8..1.4",
          0.8 <= hub.ui_scale <= 1.4, repr(hub.ui_scale))


# ----------------------------------------------------------------------
# 8) GameEntry
# ----------------------------------------------------------------------

def test_game_entry():
    print("\n=== GameEntry ===")
    e = GameEntry(name="X", path="/tmp/x", launch_cmd="run x", kind="rom",
                  icon="gamepad", size="1.0 MB", platform="NES",
                  playable=False, reason="sem emulador")
    check("campos basicos", e.name == "X" and e.kind == "rom")
    check("reason preservado", e.reason == "sem emulador")
    d = e.as_dict()
    check("as_dict com todas as chaves",
          set(["name", "path", "launch_cmd", "kind", "icon", "size",
               "platform", "playable", "reason"]).issubset(d.keys()))
    check("playable e bool", isinstance(e.playable, bool))


# ----------------------------------------------------------------------

# ----------------------------------------------------------------------
# 9) categorias nativo/port/emulador + estado honesto
# ----------------------------------------------------------------------

def test_categorias(tmp):
    print("\n=== categorias: nativo, port de PC, emulador ===")
    check("jogo Linux comum e nativo",
          GH.classify_source("jogo", "/usr/bin/jogo", []) == "nativo")
    check("Exec via wine e port",
          GH.classify_source("jogo", "wine", ["jogo.exe"]) == "port")
    check("Exec via box64 e port",
          GH.classify_source("jogo", "/opt/box64", ["jogo"]) == "port")
    check("alvo .exe e port",
          GH.classify_source("jogo", "runner", ["NFSU2.EXE"]) == "port")
    check("X-NurArm-Source=port declara port (engine aberta)",
          GH.classify_source("jogo", "/usr/bin/port", [],
                             {"X-NurArm-Source": "port"}) == "port")
    check("ROM e emulador",
          GH.classify_source("rom", "mgba", []) == "emulador")
    check("nome bonito nao inventa port",
          GH.classify_source("jogo", "/usr/bin/corrida", []) == "nativo")

    apps = os.path.join(tmp, "apps-port")
    os.makedirs(apps)
    write(os.path.join(apps, "nativo.desktop"),
          "[Desktop Entry]\nType=Application\nName=Nativo\n"
          "Exec=/bin/true\nCategories=Game;\n")
    write(os.path.join(apps, "port.desktop"),
          "[Desktop Entry]\nType=Application\nName=Port PC\n"
          "Exec=/bin/true\nCategories=Game;\n"
          "X-NurArm-Source=port\n")
    games = GH.scan_games(dirs=[apps])
    por_nome = dict((g.name, g.source) for g in games)
    check("scan_games classifica nativo/port pelo .desktop",
          por_nome == {"Nativo": "nativo", "Port PC": "port"},
          repr(por_nome))

    # estado sem GPU: honesto, sem fingir aceleracao
    class FakeSysInfo(object):
        def cpu_governor(self):
            return ["schedutil", "schedutil"]

        def ram_info(self):
            return {"available_kb": 3 * 1024 * 1024}

    status = GH.system_status(
        sysinfo=FakeSysInfo(),
        gfx={"accel": False, "note": GH.NO_ACCEL_NOTE},
        game={"available": True, "state": "idle", "gpu": False,
              "temp": 47.0, "value": "desligado - sem GPU - 47 C",
              "reason": ""})
    check("governor real no estado", status["governor"] == "schedutil")
    check("RAM livre real no estado",
          status["ram_available"] == "3.0 GB", status["ram_available"])
    check("sem GPU reportado", status["gpu"] is False)
    line1, line2 = GH._status_lines(status)
    check("linha de estado cita CPU/temp",
          "schedutil" in line1 and "47 C" in line1, line1)
    check("linha de estado honesta sem GPU/aceleracao",
          "GPU: ausente" in line2 and "sem aceleracao 3D" in line2,
          line2)

    class EmptySysInfo(object):
        def cpu_governor(self):
            return []

        def ram_info(self):
            return None

    status_off = GH.system_status(sysinfo=EmptySysInfo(), gfx={},
                                  game={})
    check("sem leitura nao inventa numero",
          status_off["governor"] is None
          and status_off["ram_available"] is None)


# ----------------------------------------------------------------------
# 10) Modo jogo por jogo: ligar/restaurar/recusa/falha
# ----------------------------------------------------------------------

class FakeGameMode(object):
    """Servico nura-game-mode falso (mesmo protocolo de respostas)."""

    def __init__(self, start_reply=("live", "", False, 47.0),
                 initial="idle"):
        self.state = initial
        self.start_reply = start_reply
        self.calls = []

    def __call__(self, cmd, path):
        self.calls.append(cmd)
        if cmd == "status":
            return (self.state, "", False, 47.0)
        if cmd == "start":
            if self.start_reply[0] == "live":
                self.state = "live"
            else:
                self.state = self.start_reply[0]
            return self.start_reply
        if cmd == "stop":
            self.state = "idle"
            return ("idle", "", False, 47.0)
        return ("offline", "", False, None)


def _hub_com_modo(shell, fake):
    hub = GameHub(shell=shell)
    hub.game_mode_request_fn = fake
    hub._refresh_game_status()
    return hub


def test_modo_jogo():
    print("\n=== Modo jogo por jogo ===")
    entry = GameEntry(name="Corrida", path="corrida.desktop",
                      launch_cmd="/bin/true", kind="jogo",
                      playable=True)

    # toggle nasce desligado: joga normal, sem tocar no servico
    shell, fake = FakeShell(), FakeGameMode()
    hub = _hub_com_modo(shell, fake)
    check("toggle nasce desligado", not hub.game_mode_enabled(entry))
    hub._launch_entry(entry)
    check("sem toggle nao chama start", "start" not in fake.calls,
          repr(fake.calls))
    check("sem toggle sem prioridade",
          shell.launch_kwargs[-1]["priority"] is False)

    # toggle ligado: start antes, prioridade, restaura ao sair
    shell, fake = FakeShell(), FakeGameMode()
    hub = _hub_com_modo(shell, fake)
    hub._toggle_game_mode(entry)
    check("toggle liga por jogo", hub.game_mode_enabled(entry))
    hub._launch_entry(entry)
    check("start chamado ao jogar", "start" in fake.calls,
          repr(fake.calls))
    check("prioridade pedida ao shell",
          shell.launch_kwargs[-1]["priority"] is True)
    on_exit = shell.launch_kwargs[-1]["on_exit"]
    check("on_exit registrado", callable(on_exit))
    check("modo segue ligado durante o jogo", fake.state == "live")
    on_exit()
    check("sair do jogo restaura (stop)", fake.state == "idle"
          and "stop" in fake.calls, repr(fake.calls))

    # recusa termica: motivo honesto + dono decide jogar sem
    shell = FakeShell()
    fake = FakeGameMode(
        start_reply=("blocked", "superaquecido", False, 58.0))
    hub = _hub_com_modo(shell, fake)
    hub._toggle_game_mode(entry)
    hub._launch_entry(entry)
    check("recusa termica avisa o motivo",
          any("quente demais" in m for m, _ in shell.notifications),
          repr(shell.notifications))
    check("recusa pergunta jogar sem modo jogo",
          any("sem modo jogo" in t for t, _ in shell.confirmed),
          repr(shell.confirmed))
    check("dono aceitou: jogou sem prioridade",
          shell.launched == ["/bin/true"]
          and shell.launch_kwargs[-1]["priority"] is False)
    check("recusa nao forcou governor", fake.state == "blocked")

    # recusa bateria + dono cancela: nada joga
    class ShellCancela(FakeShell):
        def __init__(self):
            FakeShell.__init__(self)
            self.respostas = [True, False]

        def confirm(self, title, message, on_ok=None):
            self.confirmed.append((title, message))
            if self.respostas.pop(0) and on_ok is not None:
                on_ok()

    shell = ShellCancela()
    fake = FakeGameMode(
        start_reply=("blocked", "bateria-baixa", False, 40.0))
    hub = _hub_com_modo(shell, fake)
    hub._toggle_game_mode(entry)
    hub._launch_entry(entry)
    check("recusa bateria cita 30% sem carregador",
          any("bateria abaixo de 30%" in m
              for m, _ in shell.notifications),
          repr(shell.notifications))
    check("dono cancelou: nada foi lancado", shell.launched == [])

    # servico fora do ar: idem, sem fingir modo jogo
    shell = FakeShell()
    fake = FakeGameMode(start_reply=("offline", "", False, None))
    hub = _hub_com_modo(shell, fake)
    hub._toggle_game_mode(entry)
    hub._launch_entry(entry)
    check("servico fora avisa indisponivel",
          any("indisponivel" in m for m, _ in shell.notifications),
          repr(shell.notifications))

    # falha de lancamento com modo ligado restaura na hora
    shell, fake = FakeShell(), FakeGameMode()
    shell.launch_ok = False
    hub = _hub_com_modo(shell, fake)
    hub._toggle_game_mode(entry)
    hub._launch_entry(entry)
    check("falha de lancamento restaura o modo jogo",
          fake.state == "idle" and "stop" in fake.calls,
          repr(fake.calls))

    # ja ligado pelo Control Center: sair do jogo NAO desliga
    shell = FakeShell()
    fake = FakeGameMode(initial="live")
    hub = _hub_com_modo(shell, fake)
    hub._toggle_game_mode(entry)
    hub._launch_entry(entry)
    shell.launch_kwargs[-1]["on_exit"]()
    check("modo ligado por fora nao e desligado pelo hub",
          fake.state == "live" and "stop" not in fake.calls,
          repr(fake.calls))

    # filtro da biblioteca + hotspots do toggle/filtro
    hub.entries = [
        GameEntry(name="Nativo", path="a", launch_cmd="/bin/true",
                  kind="jogo", playable=True, source="nativo"),
        GameEntry(name="Port", path="b", launch_cmd="/bin/true",
                  kind="jogo", playable=True, source="port"),
    ]
    hub.roms = [GameEntry(name="ROM", path="c", launch_cmd="/bin/true",
                          kind="rom", playable=True,
                          source="emulador")]
    hub.filter = "port"
    check("filtro Ports de PC so mostra port instalado",
          [e.name for e in hub._library_items()] == ["Port"])
    hub.filter = "emulador"
    check("filtro Emuladores mostra ROM",
          [e.name for e in hub._library_items()] == ["ROM"])
    hub.filter = "todos"
    geo = hub._layout()
    hot = [h[0] for h in geo["hot"]]
    check("hotspot do toggle Modo jogo por card",
          any(h.startswith("game_mode:") for h in hot), repr(hot))
    check("hotspots dos filtros",
          all(("filter:%s" % k) in hot
              for k, _ in GH.LIBRARY_FILTERS), repr(hot))
    hub._do_action(("filter", "nativo"))
    check("toque no filtro troca a lista",
          hub.filter == "nativo"
          and [e.name for e in hub._library_items()] == ["Nativo"])


def test_ports_web(tmp):
    print("\n=== Ports web pesados: catalogo, selos e aviso sem GPU ===")
    # navegador falso no PATH de teste
    bindir = os.path.join(tmp, "webbin")
    os.makedirs(bindir, exist_ok=True)
    make_exec(os.path.join(bindir, "chromium"))
    cat = GH.web_catalog(path=bindir)
    by_name = dict((e.name, e) for e in cat)
    check("catalogo web tem os ports pesados pedidos",
          len(cat) == len(GH.WEB_PORTS) and len(cat) >= 9,
          "%r" % [e.name for e in cat])
    check("todas as entradas sao source=web/kind=web",
          all(e.source == "web" and e.kind == "web" for e in cat))
    check("filtro Ports web existe",
          ("web", "Ports web") in GH.LIBRARY_FILTERS
          and GH.SOURCE_LABELS.get("web") == "Port web")
    check("classify_source web", GH.classify_source(kind="web") == "web")

    vc = by_name["GTA Vice City (reVC web)"]
    check("Vice City WebGL 2 jogavel com Chromium",
          vc.playable and vc.tech == "webgl2"
          and vc.url == "https://revc.wasm.ltd/"
          and "arquivos da sua copia" in vc.badges
          and vc.launch_cmd is None,
          repr(vc.as_dict()))
    mario = by_name["Super Mario 64 (web)"]
    check("Mario 64 WebGL 2 com toque/controle",
          mario.playable and "toque" in mario.badges
          and "controle" in mario.badges)
    hl = by_name["Half-Life / Counter-Strike 1.6 (webXash)"]
    check("Half-Life pede arquivos da copia",
          hl.playable and "arquivos da sua copia" in hl.badges)

    # WebGPU: fora do Nubia, nunca jogavel aqui, sem URL de jogo
    for nome in ("Need for Speed Underground 2 (Revived)",
                 "Need for Speed Most Wanted (web)"):
        e = by_name[nome]
        check("%s WebGPU fora no Nubia" % nome,
              e.tech == "webgpu" and not e.playable and not e.url
              and "fora no Nubia" in e.badges
              and "WebGPU" in e.reason, repr(e.as_dict()))

    # sem URL limpa: catalogo explica, nao linka dado comercial
    for nome in ("GTA San Andreas (WebAndreas)",
                 "Need for Speed Underground (2003)"):
        e = by_name[nome]
        check("%s sem URL publica limpa" % nome,
              not e.playable and not e.url and "sem URL" in e.badges,
              repr(e.as_dict()))

    crash = by_name["Crash Bandicoot (original)"]
    check("Crash original sem port inventado",
          crash.tech == "sem-port" and not crash.playable
          and not crash.url
          and "sem port de navegador" in crash.badges)

    # Port web sem launch_cmd: flags ANGLE/GLES e perfil sao da
    # janela de jogo do desktop (test_low_desktop), nao do hub.
    check("nenhum port web tem launch_cmd/flags no hub",
          all(e.launch_cmd is None for e in cat)
          and not any("--use-gl" in str(e.as_dict())
                      or "--no-sandbox" in str(e.as_dict())
                      for e in cat))

    # sem navegador: WebGL 2 com URL vira nao jogavel com motivo
    sem_nav = GH.web_catalog(browser="")
    vc2 = [e for e in sem_nav if e.name == vc.name][0]
    check("sem Chromium nao joga e diz o motivo",
          not vc2.playable and "Chromium" in vc2.reason)

    # aviso sem GPU: so port web, so sem aceleracao
    check("aviso sem GPU presente",
          "software" in GH.web_launch_warning(vc, {"accel": False}))
    check("com GPU nao avisa",
          GH.web_launch_warning(vc, {"accel": True}) == "")
    nativo = GameEntry(name="N", kind="jogo", playable=True,
                       source="nativo")
    check("jogo nativo nao recebe aviso web",
          GH.web_launch_warning(nativo, {"accel": False}) == "")

    # filtro da biblioteca + desenho do card com selos
    shell = FakeShell()
    hub = GameHub(shell=shell)
    hub.entries = [nativo]
    hub.web = cat
    hub.roms = []
    hub.filter = "web"
    check("filtro Ports web so mostra port web",
          len(hub._library_items()) == len(cat)
          and all(e.source == "web" for e in hub._library_items()))
    hub.gfx = {"accel": False, "gl": False, "drm": [],
               "note": GH.NO_ACCEL_NOTE}
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1920, 1080)
    p = Painter(cairo.Context(surf), shell.theme)
    ok = True
    try:
        hub.tab = 0
        hub.draw(p)
    except Exception as e:                                     # noqa: BLE001
        ok = False
        print("    excecao no draw web: %r" % (e,))
    check("draw() dos cards web com selos nao levanta excecao", ok)
    hot = [h[0] for h in hub._hot]
    check("hotspot do filtro web", "filter:web" in hot, repr(hot))

    # confirmacao de abertura: janela/perfil descartavel + aviso
    hub._launch_entry(vc)
    detail = shell.confirmed[-1][1] if shell.confirmed else ""
    check("confirmacao avisa software sem GPU",
          "AVISO" in detail and "software" in detail, detail)
    check("confirmacao avisa perfil descartavel sem saves",
          vc.url in detail and "janela de jogo maximizada" in detail
          and "perfil descartavel" in detail
          and "NAO persistem" in detail, detail)
    check("abriu pela janela de jogo, nao por launch_cmd",
          shell.launched == []
          and len(shell.web_opened) == 1
          and shell.web_opened[0]["url"] == vc.url
          and shell.web_opened[0]["title"] == vc.name
          and shell.web_opened[0]["priority"] is False,
          repr(shell.web_opened))

    # Modo jogo em port web: prioridade + on_exit restaura
    shell, fake = FakeShell(), FakeGameMode()
    hub = _hub_com_modo(shell, fake)
    hub._toggle_game_mode(vc)
    hub._launch_entry(vc)
    check("modo jogo web pede prioridade a janela",
          shell.web_opened and shell.web_opened[0]["priority"] is True
          and callable(shell.web_opened[0]["on_exit"])
          and fake.state == "live", repr(shell.web_opened))
    shell.web_opened[0]["on_exit"]()
    check("fechar janela web restaura o modo jogo",
          fake.state == "idle" and "stop" in fake.calls,
          repr(fake.calls))

    # falha ao abrir janela com modo ligado restaura na hora
    shell, fake = FakeShell(), FakeGameMode()
    shell.web_ok = False
    hub = _hub_com_modo(shell, fake)
    hub._toggle_game_mode(vc)
    hub._launch_entry(vc)
    check("janela web recusada restaura o modo jogo",
          fake.state == "idle" and "stop" in fake.calls
          and "recusou a janela de jogo" in hub.status_msg,
          hub.status_msg)

    # shell sem janela de jogo: erro honesto, sem comando solto
    shell = FakeShell()
    shell.open_web_game = None
    hub = GameHub(shell=shell)
    hub._launch_entry(vc)
    check("shell sem open_web_game nao cai p/ perfil padrao",
          shell.launched == [] and shell.confirmed == []
          and "nao tem janela de jogo" in hub.status_msg,
          hub.status_msg)


def test_vazio_log_e_erro(tmp):
    print("\n=== Biblioteca vazia, log proprio e erro com motivo ===")
    # estado vazio honesto por filtro (CANDW: zero .desktop Game)
    linhas = GH.empty_library_lines("todos", web_count=9)
    check("vazio todos explica motivo e como instalar",
          linhas[0] == "Nenhum jogo instalado"
          and any("Categories=Game" in l for l in linhas)
          and any("/usr/share/applications" in l for l in linhas)
          and any("Ports web" in l for l in linhas), repr(linhas))
    check("vazio nativo/port/emulador tem motivo proprio",
          "nativo" in GH.empty_library_lines("nativo")[0]
          and "engine" in " ".join(GH.empty_library_lines("port"))
          and "ROM" in " ".join(GH.empty_library_lines("emulador")))
    # log proprio padrao LD36: cria, anexa, teto, nunca levanta
    log_path = os.path.join(tmp, "run-nura", "gamehub.log")
    check("log padrao e /run/nura/gamehub.log",
          GH.DEFAULT_LOG == "/run/nura/gamehub.log")
    check("gamehub_log grava e cria diretorio",
          GH.gamehub_log("refresh: 0 jogo(s)", log_path)
          and "0 jogo(s)" in open(log_path).read())
    with open(log_path, "wb") as f:
        f.write(b"x" * (GH.LOG_MAX_BYTES + 10) + b"\nultima\n")
    GH.gamehub_log("depois do teto", log_path)
    conteudo = open(log_path, "rb").read()
    check("log com teto (fica metade final + linha nova)",
          len(conteudo) <= GH.LOG_MAX_BYTES // 2 + 200
          and b"depois do teto" in conteudo, len(conteudo))
    check("log desligado/caminho impossivel nao levanta",
          GH.gamehub_log("x", "") is False
          and GH.gamehub_log("x", "/proc/nada/gamehub.log") is False)
    # hub sem jogo instalado: status visivel + refresh no log
    shell = FakeShell()
    hub = GameHub(shell=shell)
    hub.log_path = log_path
    hub.game_dirs = [os.path.join(tmp, "sem-jogos")]
    hub.rom_dirs = [os.path.join(tmp, "sem-roms")]
    hub.refresh()
    check("refresh sem jogo instalado explica na tela",
          "Categories=Game" in hub.status_msg, hub.status_msg)
    check("refresh registrado no log proprio",
          "refresh:" in open(log_path).read())
    # erro visivel com motivo (status_msg mesmo com shell.notify)
    hub._launch_entry(GameEntry(
        name="WebGPU", path="web:x", launch_cmd=None, kind="web",
        playable=False, reason="WebGPU: fora no Nubia",
        source="web"))
    check("item nao jogavel mostra o motivo no hub",
          "fora no Nubia" in hub.status_msg
          and shell.notifications[-1][0] == hub.status_msg,
          hub.status_msg)
    shell.launch_ok = False
    hub._launch_entry(GameEntry(name="Fake", path="x",
                                launch_cmd="/bin/true", kind="jogo",
                                playable=True))
    check("falha de lancamento mostra motivo e log",
          "recusou" in hub.status_msg
          and GH.DEFAULT_LOG in hub.status_msg, hub.status_msg)
    check("erro tambem foi para o log proprio",
          "error:" in open(log_path).read())


def main():
    print("NurArm OS — teste do NURA Game Hub")
    tmp = tempfile.mkdtemp(prefix="nura-gamehub-")
    try:
        test_scan_games(tmp)
        test_scan_emulators(tmp)
        test_scan_roms(tmp)
        test_scan_roms_nao_cria(tmp)
        test_scan_controllers(tmp)
        test_graphics_status()
        test_game_entry()
        test_categorias(tmp)
        test_modo_jogo()
        test_ports_web(tmp)
        test_vazio_log_e_erro(tmp)
        test_hub(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n%s" % ("TODOS OS TESTES PASSARAM" if not falhas
                    else "FALHAS: %s" % falhas))
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())

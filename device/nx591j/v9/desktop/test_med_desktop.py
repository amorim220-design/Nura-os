"""Regressao M3-M7 da auditoria estatica de 16/12/2026 (desktop v9).

Sem X, sem cairo, sem aparelho: extrai as classes/funcoes como o
test_l62.py e exercita os caminhos corrigidos.

  M3  /run/nura fora do sys.path; painel Wi-Fi carregado por caminho
      explicito validando dono/modo (sem sombrear /usr/share/nura/src);
  M4  dialogos/popups do Chromium (grupo do PID / transient) ocultam
      e voltam junto com a janela principal;
  M5  terminate() com prazo de kill() no grupo de processos e limpeza
      dos filhos no encerramento;
  M6  present() com retangulos de dano (desktop/barra separados), sem
      XPutImage integral a cada quadro;
  M7  FPS adaptativo no laco, relogio sujo por minuto (nao por
      segundo), monitor so suja se mudou e cache de bateria.
"""
import ast
import ctypes
import importlib.util
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

here = Path(__file__).resolve().parent
base = here.parent / "src"
source = (here / "desktop.py").read_text()


def extract(file, names, globais):
    tree = ast.parse(Path(file).read_bytes())
    nodes = [n for n in ast.walk(tree)
             if isinstance(n, (ast.ClassDef, ast.FunctionDef))
             and n.name in names]
    assert len(nodes) == len(names), (file, names,
                                      [n.name for n in nodes])
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(file),
                 "exec"), globais)
    return globais


# ---------------------------------------------------------------- M3
spec = importlib.util.spec_from_file_location("desktop_med",
                                              here / "desktop.py")
desktop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desktop)
assert "/run/nura" not in sys.path, sys.path
assert 'insert(0, "/run/nura")' not in source
assert sys.path[0] == "/usr/share/nura/src", sys.path[:3]

with tempfile.TemporaryDirectory() as tmp:
    painel = Path(tmp) / "nura_wifi_panel.py"
    painel.write_text("def install_wifi_panel(shell):\n"
                      "    shell.wifi_panel = True\n")
    painel.chmod(0o644)
    mod = desktop._load_wifi_panel(str(painel))
    assert mod is not None and callable(mod.install_wifi_panel)
    # gravavel por todos: recusado (injecao de modulo)
    painel.chmod(0o666)
    assert desktop._load_wifi_panel(str(painel)) is None
    painel.chmod(0o644)
    # dono inesperado: recusado
    assert desktop._load_wifi_panel(str(painel),
                                    owners=(os.getuid() + 12345,)) is None
    # symlink: recusado
    link = Path(tmp) / "link.py"
    link.symlink_to(painel)
    assert desktop._load_wifi_panel(str(link)) is None
    # inexistente: None, sem excecao
    assert desktop._load_wifi_panel(str(Path(tmp) / "nada.py")) is None
print("PASS M3 sys.path sem /run/nura, painel validado por dono/modo")

# ---------------------------------------------------------------- M4
import signal as _signal
g = {"ctypes": ctypes, "time": __import__("time"), "DESK_W": 1920,
     "DESK_H": 1080, "os": os, "signal": _signal, "closing": [],
     "nura_window": NS(App=object)}
extract(here / "desktop.py",
        ["Clients", "X11Backend", "ChromiumEmbedApp",
         "_kill_group", "_terminate_later", "_reap_closing", "_shutdown_procs"], g)
Clients, X11Backend = g["Clients"], g["X11Backend"]

client = object.__new__(Clients)
props = {
    100: {b"_NET_WM_PID": 42},                      # principal
    101: {b"_NET_WM_PID": 42},                      # dialogo do Chromium
    102: {b"WM_TRANSIENT_FOR": 100},                # transient sem PID
    103: {b"_NET_WM_PID": 99},                      # outro processo
    104: {},                                        # sem dono
    105: {b"_NET_WM_PID": 42, b"WM_TRANSIENT_FOR": 999},
}
client.prop = lambda wid, name: props.get(wid, {}).get(name)
grupo = client.group_windows(set(props), pid=42, main_wid=100)
assert grupo == {101, 102, 105}, grupo

# ocultar mostra/esconde o grupo junto; so remapeia o que ocultamos
app = object.__new__(g["ChromiumEmbedApp"])
app.wid, app.kb_wid = 100, 456
app.proc = NS(pid=42)
app.extra_wids, app._hidden_extras = set(), set()
clients = Mock()
clients.group_windows.return_value = {101, 102}
clients.place.return_value = True
clients.show.return_value = True
backend = NS(clients=clients)
g["backend"] = backend
app._sync_extras(False, {100, 101, 102, 456})
assert clients.place.call_args_list == [
    ((101, None, False),), ((102, None, False),)], clients.place.mock_calls
assert app._hidden_extras == {101, 102}
clients.place.reset_mock()
# dialogo novo aparece ja oculto; ao mostrar, volta so o grupo oculto
clients.group_windows.return_value = {101, 102, 107}
app._sync_extras(False, {100, 101, 102, 107})
assert clients.place.call_args_list == [((107, None, False),)]
app._sync_extras(True, {100, 101, 102})   # 107 morreu enquanto oculto
assert sorted(c.args[0] for c in clients.show.call_args_list) == [101, 102]
assert app._hidden_extras == set()
print("PASS M4 grupo de janelas oculta/volta junto com a principal")

# ---------------------------------------------------------------- M5
assert source.count("start_new_session=True") >= 2, \
    "Chromium e matchbox em sessao/grupo proprio"


class FakeProc:
    def __init__(self, pid, morre_no_terminate=False):
        self.pid, self.vivo = pid, True
        self.morre_no_terminate = morre_no_terminate
        self.terminated = self.killed = False

    def poll(self):
        return None if self.vivo else 0

    def terminate(self):
        self.terminated = True
        if self.morre_no_terminate:
            self.vivo = False

    def kill(self):
        self.killed, self.vivo = True, False

    def wait(self, timeout=None):
        self.vivo = False
        return 0


closing = []
teimoso, docil = FakeProc(1001), FakeProc(1002, morre_no_terminate=True)
g["_terminate_later"](teimoso, closing, grace=3.0, now=100.0)
g["_terminate_later"](docil, closing, grace=3.0, now=100.0)
assert teimoso.terminated and docil.terminated
mortos_pg = []
killpg = lambda pid, sig: (mortos_pg.append((pid, sig)),
                           setattr(teimoso, "vivo", False))
g["_reap_closing"](closing, now=102.0, killpg=killpg)
assert mortos_pg == [] and len(closing) == 1, closing  # docil colhido
g["_reap_closing"](closing, now=103.5, killpg=killpg)
assert mortos_pg and mortos_pg[0][0] == 1001 and closing == []

# encerramento: prazo vencido mata quem ignorou o terminate
relogio = [0.0]
teimoso2, docil2 = FakeProc(2001), FakeProc(2002, True)
g["_shutdown_procs"]([teimoso2, docil2], grace=2.0,
                     monotonic=lambda: relogio[0],
                     sleep=lambda s: relogio.__setitem__(0, relogio[0] + s),
                     killpg=lambda pid, sig: setattr(teimoso2, "vivo", False))
assert teimoso2.terminated and not teimoso2.vivo and not docil2.vivo
print("PASS M5 terminate com prazo, kill no grupo, limpeza ao sair")

# ---------------------------------------------------------------- M6
backend = object.__new__(X11Backend)
backend.bar_h, backend.desk_h = 64, 1016
backend.desktop_win, backend.taskbar_win = 11, 12
backend.dpy, backend.visual, backend.depth = 1, 2, 24
backend.gc_desk, backend.gc_bar = 21, 22
backend._last_bar_raise = 0.0
backend.x11, backend.libc = Mock(), Mock()
imagem = Mock()
imagem.contents.data = 123
backend.x11.XCreateImage.return_value = imagem
surface = Mock()
surface.get_data.return_value = bytearray(1920 * 1080 * 4)
surface.get_stride.return_value = 1920 * 4
g["time"] = NS(monotonic=lambda: 10.0)


def puts():
    return [c.args[1:] for c in backend.x11.XPutImage.call_args_list]


backend.present(surface, damage=[(100, 50, 300, 200)])
assert len(puts()) == 1 and puts()[0][0] == 11, puts()
assert puts()[0][3:] == (100, 50, 100, 50, 300, 200), puts()
backend.x11.XPutImage.reset_mock()
# dano so na barra: desktop nao e redesenhado (e vice-versa)
backend.present(surface, damage=[(1800, 1016, 120, 64)])
assert len(puts()) == 1 and puts()[0][0] == 12, puts()
assert puts()[0][3:] == (1800, 0, 1800, 0, 120, 64), puts()
backend.x11.XPutImage.reset_mock()
backend.present(surface, damage=[])
assert puts() == []
backend.present(surface)  # compatibilidade: integral
assert sorted(p[0] for p in puts()) == [11, 12], puts()
print("PASS M6 present com dano, desktop/barra separados")

# ------------------------------------------------------- M6/M7 shell
agora = [3600.0 * 10 + 30.0]           # 10:00:30
fake_time = NS(time=lambda: agora[0], monotonic=lambda: agora[0],
               localtime=lambda *a: __import__("time").gmtime(agora[0]),
               sleep=lambda s: agora.__setitem__(0, agora[0] + s))
sg = {"time": fake_time, "os": os, "DESK_W": 1920, "DESK_H": 1080}
extract(base / "nura_shell.py", ["NuraShell"], sg)
sh = object.__new__(sg["NuraShell"])
presents = []
sh.__dict__.update(
    windows=[], notices=[], reader=None, dirty=False, bench_timings=None,
    bench_draw=None, surface=None, frames=0, fps=0.0,
    _last_present_at=None, last_frame=agora[0], _monitor_at=agora[0],
    monitor={}, sysinfo=None, render=lambda: None)
sh.fb = NS(supports_damage=True,
           present=lambda surf, rotation=90, timings=None, damage=None:
           presents.append(damage))
sh.update_monitor = lambda: False
# dentro do mesmo minuto: nenhum redesenho (antes: 1 Hz integral)
agora[0] += 10
assert sh.tick() is False and presents == []
# virou o minuto: dano pequeno (widget + relogio da barra), nao integral
agora[0] += 25
assert sh.tick() is True and len(presents) == 1
dano = presents[0]
assert dano and all(w * h < 1920 * 1080 // 4 for _, _, w, h in dano), dano

# monitor: so suja quando o valor exibido muda
sh2 = object.__new__(sg["NuraShell"])
chamadas = {"battery": 0}


class FakeSysinfo:
    def battery(self):
        chamadas["battery"] += 1
        return {"capacity": 80}

    def thermal_zones(self):
        return []

    def cpu_usage(self):
        return {"total": 0.25}

    def ram_info(self):
        return {"used_pct": 50, "used_kb": 1024, "total_kb": 2048}

    def storage_info(self, path):
        return {"used_pct": 10, "used": 1, "total": 10}


sh2.__dict__.update(sysinfo=FakeSysinfo(), monitor={}, dirty=False)
assert sh2.update_monitor() is True and sh2.dirty
sh2.dirty = False
assert sh2.update_monitor() is False and not sh2.dirty

# bateria com cache: varias leituras, uma ida ao sysfs/sysinfo
for _ in range(5):
    assert sh2._battery() == {"capacity": 80}
assert chamadas["battery"] == 1, chamadas
agora[0] += 3600
sh2._battery()
assert chamadas["battery"] == 2, chamadas

# FPS adaptativo: ocioso dorme no ritmo idle, nao a 45 Hz
sh3 = object.__new__(sg["NuraShell"])
sh3.__dict__.update(running=True, dirty=False)
sh3.tick = lambda: False
dormidas = []
fake_time.sleep = lambda s: (dormidas.append(s),
                             agora.__setitem__(0, agora[0] + s))
sh3._close_resources = lambda: None
sh3.run(fps=45, idle_fps=5, frames=200)
assert dormidas[-1] > 0.15, dormidas          # ~1/5 s ocioso
assert dormidas[0] < 0.05, dormidas           # comeca responsivo
# interagindo (tick renderiza): mantem o fps alto
sh3.tick = lambda: True
dormidas.clear()
sh3.run(fps=45, idle_fps=5, frames=10)
assert all(s < 0.05 for s in dormidas), dormidas
print("PASS M7 fps adaptativo, relogio por minuto, cache de bateria")
print("OK M3-M7")

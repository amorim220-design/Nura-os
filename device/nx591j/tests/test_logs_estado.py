#!/usr/bin/env python3
"""CANDW 19/12/2026: logs proprios, cookie X, SSH e bateria honestos.

- journal nao sobe: cada servico escreve /run/nura/<nome>.log
  (0640 grupo dev, teto, carimbo monotonico) e a unidade sai do
  caminho do journal;
- cookie X nao rotaciona em restart so da sessao com o X vivo;
- SSH rede: status blocked sem-chave desde o nascimento;
- bateria: fonte real (PMI8950) ou sem leitura, nunca estado velho.
Tudo simulado; nada aqui prova o aparelho.
"""
import importlib.util
import os
import re
import socket
import stat
import sys
import tempfile
import threading

try:
    import cairo  # noqa: F401
except ImportError:
    import types
    sys.modules["cairo"] = types.ModuleType("cairo")

HERE = os.path.dirname(os.path.abspath(__file__))
NX = os.path.normpath(os.path.join(HERE, ".."))
ROOT = os.path.normpath(os.path.join(NX, "..", ".."))
sys.path.insert(0, os.path.join(NX, "v9", "src"))
sys.path.insert(0, os.path.join(NX, "packaging"))
sys.path.insert(0, os.path.join(ROOT, "components", "ld36"))

import nura_log  # noqa: E402

falhas = []


def check(nome, cond, detalhe=""):
    print(("[ OK ] " if cond else "[FALHA] ") + nome
          + ("" if cond else " " + str(detalhe)))
    if not cond:
        falhas.append(nome)


def ler(*partes):
    with open(os.path.join(*partes), encoding="utf-8",
              errors="replace") as f:
        return f.read()


with tempfile.TemporaryDirectory() as td:
    # --- nura_log: arquivo, modo, carimbo, teto -------------------
    logdir = os.path.join(td, "run-nura")
    nura_log.LOG_DIR = logdir
    path = nura_log.write_log("game-mode", "blocked superaquecido")
    check("log proprio criado no diretorio", path == os.path.join(
        logdir, "game-mode.log") and os.path.isfile(path))
    check("log 0640 (legivel por grupo, nao por todos)",
          stat.S_IMODE(os.stat(path).st_mode) == 0o640)
    check("diretorio do log 0750",
          stat.S_IMODE(os.stat(logdir).st_mode) == 0o750)
    try:
        import grp
        dev_gid = grp.getgrnam("dev").gr_gid
    except (KeyError, ImportError):
        dev_gid = None
    if dev_gid is not None and os.geteuid() == 0:
        check("log grupo dev", os.stat(path).st_gid == dev_gid)
    linha = open(path).read().strip()
    check("carimbo monotonico de boot na linha",
          re.match(r"\[\+\d+\.\ds\] game-mode: blocked superaquecido$",
                   linha) is not None, linha)
    # teto: enche acima do maximo e a proxima escrita corta
    with open(path, "a") as f:
        f.write("x" * (nura_log.LOG_MAX_BYTES + 10) + "\n")
    nura_log.write_log("game-mode", "depois do teto")
    check("teto simples corta o log",
          os.path.getsize(path) <= nura_log.LOG_MAX_BYTES
          and "depois do teto" in open(path).read())
    # caminho explicito (ld36) e respeitado
    outro = os.path.join(td, "ld36.log")
    nura_log.write_log("ld36", "mode live", path=outro)
    check("log com caminho explicito + carimbo",
          re.search(r"\[\+\d+\.\ds\] ld36: mode live",
                    open(outro).read()) is not None)

    # --- unidades fora do journal ---------------------------------
    for unidade, nome, dono in (
            ("nura-game-mode.service", "game-mode", "root"),
            ("nura-ld36.service", "ld36", "root"),
            ("nura-tv-audio.service", "tv-audio", "root"),
            ("nura-ssh-rede.service", "ssh-rede", "dev"),
            ("nura-wake.service", "wake", "dev"),
            ("nura-shell.service", "shell", "dev")):
        texto = ler(NX, "packaging", unidade)
        check("%s sem journal, log proprio" % unidade,
              "StandardOutput=null" in texto
              and "StandardError=append:/run/nura/%s.log" % nome in texto
              and "journal" not in texto.split("StandardOutput")[1]
              .splitlines()[0])
        check("%s prepara /run/nura legivel por dev" % unidade,
              "install -d -o root -g dev -m 0750 /run/nura" in texto
              and "chown %s:dev /run/nura/%s.log" % (dono, nome) in texto
              and "chmod 0640 /run/nura/%s.log" % nome in texto)
    # cada servico escreve no proprio nome (padrao LD36)
    for rel, nome in (
            (("packaging", "game_mode_service.py"), "game-mode"),
            (("packaging", "ssh_rede_service.py"), "ssh-rede"),
            (("v9", "src", "nura_shell.py"), "shell"),
            (("v9", "desktop", "wake", "wake.py"), "wake"),
            (("v9", "src", "nura_assistant.py"), "assistant")):
        texto = ler(NX, *rel)
        check("%s loga como %s" % (rel[-1], nome),
              re.search(r"write_log\(\s*['\"]%s['\"]" % nome,
                        texto) is not None)
    for nome in ("tv-audio", "ld36"):
        arquivo = "tv_audio_service.py" if nome == "tv-audio" \
            else "ld36_service.py"
        texto = ler(ROOT, "components", "ld36", arquivo)
        check("%s loga como %s" % (arquivo, nome),
              'write_log(%r' % nome in texto
              or 'write_log("%s"' % nome in texto)

    # --- SSH rede: status unico sem chave --------------------------
    import ssh_rede_service as ssh
    keys = os.path.join(td, "authorized_keys")
    svc = ssh.SshRede(discover=lambda: "192.168.1.139",
                      spawn=lambda argv: None,
                      run=lambda argv: (0, ""), sshd="/bin/true",
                      state_dir=os.path.join(td, "ssh-state"),
                      keys_path=keys, allowed_owners={os.geteuid(), 0})
    check("ssh nasce blocked sem-chave (status, sem start)",
          svc.request("status") == "blocked sem-chave-autorizada")
    check("ssh stop diz o mesmo que o status",
          svc.request("stop") == "blocked sem-chave-autorizada")
    check("ssh start diz o mesmo motivo",
          svc.request("start") == "blocked sem-chave-autorizada")
    with open(keys, "w") as f:
        f.write("ssh-ed25519 AAAAfake dev@nurarm\n")
    os.chmod(keys, 0o600)
    check("chave chegou: status volta a idle sozinho",
          svc.request("status") == "idle")
    os.unlink(keys)
    check("chave sumiu: status blocked de novo",
          svc.request("status") == "blocked sem-chave-autorizada")

    # --- cookie X estavel com X vivo -------------------------------
    spec = importlib.util.spec_from_file_location(
        "nura_xauth_t", os.path.join(NX, "packaging", "nura-xauth.py"))
    xauth = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(xauth)
    xpath = os.path.join(td, "xauthority")
    xauth.generate(xpath)
    antes = open(xpath, "rb").read()
    xauth.ensure(xpath, alive=True)
    check("X vivo: ensure nao rotaciona o cookie",
          open(xpath, "rb").read() == antes)
    check("cookie mantido 0600",
          stat.S_IMODE(os.stat(xpath).st_mode) == 0o600)
    xauth.ensure(xpath, alive=False)
    check("X morto/novo: ensure rotaciona",
          open(xpath, "rb").read() != antes)
    with open(xpath, "wb") as f:
        f.write(b"lixo")
    xauth.ensure(xpath, alive=True)
    check("X vivo sem cookie valido: gera um valido",
          xauth.read_cookie(xpath) is not None)
    # deteccao de X vivo: lock + /proc falsos
    lockdir = os.path.join(td, "tmp")
    procdir = os.path.join(td, "proc", "4242")
    os.makedirs(lockdir)
    os.makedirs(procdir)
    with open(os.path.join(lockdir, ".X0-lock"), "w") as f:
        f.write("      4242\n")
    with open(os.path.join(procdir, "cmdline"), "wb") as f:
        f.write(b"/usr/libexec/Xorg\0:0\0")
    check("x_server_alive com lock+cmdline Xorg",
          xauth.x_server_alive("0", lockdir, os.path.join(td, "proc")))
    with open(os.path.join(procdir, "cmdline"), "wb") as f:
        f.write(b"/usr/bin/python3\0")
    check("pid reaproveitado nao e X vivo",
          not xauth.x_server_alive("0", lockdir,
                                   os.path.join(td, "proc")))
    check("sem lock nao e X vivo",
          not xauth.x_server_alive("1", lockdir,
                                   os.path.join(td, "proc")))
    shell_unit = ler(NX, "packaging", "nura-shell.service")
    check("shell usa --keep-if-alive no ExecStartPre",
          "--keep-if-alive" in shell_unit
          and "XAUTHORITY=/run/nura/xauthority" in shell_unit)

    # --- bateria: fonte real ou sem leitura ------------------------
    def fake_sys(com_pmi=True, capacity=None):
        base = tempfile.mkdtemp(dir=td)
        sysroot = os.path.join(base, "sys")
        os.makedirs(os.path.join(sysroot, "class", "power_supply"))
        if capacity is not None:
            bat = os.path.join(sysroot, "class", "power_supply",
                               "battery")
            os.makedirs(bat)
            open(os.path.join(bat, "type"), "w").write("Battery\n")
            open(os.path.join(bat, "capacity"), "w").write(
                "%s\n" % capacity)
        if com_pmi:
            dev = os.path.join(
                sysroot, "bus", "platform", "drivers",
                "nx591j-pmi8950-soc-probe", "dev0")
            os.makedirs(dev)
            open(os.path.join(dev, "soc_raw"), "w").write("128\n")
            open(os.path.join(dev, "soc_state"), "w").write(
                "battery_missing=0\nfirst_estimate_done=1\n")
        return sysroot

    import nura_sysinfo
    import nura_controlcenter as cc
    import nura_assistant as assistant

    vazio = fake_sys(com_pmi=False)
    check("power_supply vazio sem PMI8950: sysinfo sem leitura",
          nura_sysinfo.SysInfo(root=vazio).battery() is None)
    probe = cc.probe_battery(vazio)
    check("power_supply vazio: cartao sem leitura com motivo",
          probe["available"] is False
          and "sem leitura" in probe["reason"], probe)
    check("assistente diz sem leitura, nao inventa %",
          "bateria sem leitura" in assistant.system_status(
              root=vazio, proc=os.path.join(td, "proc-vazio")))
    com_pmi = fake_sys(com_pmi=True)
    bat = nura_sysinfo.SysInfo(root=com_pmi).battery()
    check("power_supply vazio com PMI8950: fonte real 50%",
          bat is not None and bat["capacity"] == 50, bat)
    check("cartao usa PMI8950 quando power_supply vazio",
          cc.probe_battery(com_pmi)["capacity"] == 50)
    check("assistente usa PMI8950",
          "bateria 50%" in assistant.system_status(
              root=com_pmi, proc=os.path.join(td, "proc-vazio")))
    invalida = fake_sys(com_pmi=False, capacity=150)
    check("capacity invalida nao vira bateria presente",
          nura_sysinfo.SysInfo(root=invalida).battery() is None
          and cc.probe_battery(invalida)["available"] is False)
    boa = fake_sys(com_pmi=True, capacity=87)
    check("power_supply valido vence o fuel gauge",
          nura_sysinfo.SysInfo(root=boa).battery()["capacity"] == 87)

    # --- carga: estado velho rotulado, ao vivo vence ---------------
    import nura_charge
    helper = os.path.join(td, "helper")
    open(helper, "w").write("#!/bin/sh\n")
    os.chmod(helper, 0o755)
    estado = os.path.join(td, "state")
    open(estado, "w").write("state=desligado\nupdated=100\n")
    s = nura_charge.session(helper=helper, path=estado, now=1000.0,
                            socket_path=None)
    check("estado velho nao aparece como atual",
          s["fresh"] is False and "Sem leitura" in s["value"], s)
    open(estado, "w").write("state=ativo\nupdated=999\n")
    s = nura_charge.session(helper=helper, path=estado, now=1000.0,
                            socket_path=None)
    check("estado fresco ativo vale", s["active"] is True
          and s["fresh"] is True, s)
    # broker ao vivo responde status: vence o arquivo velho
    sock_path = os.path.join(td, "power.sock")
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(sock_path)
    srv.listen(1)

    def responde():
        conn, _ = srv.accept()
        conn.recv(64)
        conn.sendall(b"ok state=ativo\n")
        conn.close()
        srv.close()

    threading.Thread(target=responde, daemon=True).start()
    open(estado, "w").write("state=desligado\nupdated=100\n")
    s = nura_charge.session(helper=helper, path=estado, now=1000.0,
                            socket_path=sock_path)
    check("broker ao vivo e a fonte real",
          s["active"] is True and s["fresh"] is True, s)

    # --- assistente: AdminLog com mono + log proprio ---------------
    own = os.path.join(td, "assistant.log")
    admin = assistant.AdminLog(path=os.path.join(td, "admin.log"),
                               own_log=own)
    entry = admin.record("alerta", "temperatura alta")
    check("AdminLog grava carimbo monotonico",
          entry["mono"] is not None and entry["mono"] > 0, entry)
    check("assistant.log proprio com carimbo e 0640",
          re.search(r"\[\+\d+\.\ds\] assistant: alerta: temperatura",
                    open(own).read()) is not None
          and stat.S_IMODE(os.stat(own).st_mode) == 0o640)

    # --- instalador: log, docs apontadas, assets decodificados -----
    inst = ler(NX, "packaging", "install-nura.sh")
    for trecho in ('"$DEST/nura_log.py"', '"$DEST/ld36/nura_log.py"',
                   '"$DEST/src/nura_log.py"', "v9/src/nura_log.py",
                   '"$SRC/../../docs/"*.md',
                   "muse-avatar.png", "nurarm-wallpaper.png",
                   "b64decode"):
        check("instalador: " + trecho, trecho in inst)
    import subprocess
    r = subprocess.run(
        ["/bin/sh", os.path.join(NX, "packaging", "install-nura.sh"),
         "--dry-run"], capture_output=True, text=True,
        env=dict(os.environ, NURA_INSTALL_FREE_KB="999999999"),
        timeout=30)
    check("dry-run anuncia log/docs/assets",
          r.returncode == 0 and "nura_log.py" in r.stdout
          and "docs apontadas" in r.stdout
          and "decodificados" in r.stdout, r.stdout[-400:])

    # --- glamor sem modulo kbd --------------------------------------
    conf = ler(NX, "packaging", "nura-xorg-glamor.conf")
    check("glamor sem kbd (AllowEmptyInput + Disable)",
          'Option "AllowEmptyInput" "true"' in conf
          and 'Disable "kbd"' in conf)

print("FALHAS:", falhas if falhas else "nenhuma")
sys.exit(1 if falhas else 0)

#!/usr/bin/env python3
"""Coletor de diagnostico somente leitura do NurArm OS.

Nasceu da coleta de 23/12/2026, em que o coletor avulso nao leu a
bateria (power_supply vazio neste aparelho; a fonte real e o fuel
gauge PMI8950) nem o journal (sem permissao sem sudo), e as secoes
vieram vazias sem dizer por que.

Regras:
- somente leitura: nao grava, nao reinicia, nao instala nada;
- cada secao imprime o fato ou o motivo honesto da ausencia
  (nunca secao vazia silenciosa);
- bateria reusa nura_sysinfo (power_supply valido ou fuel gauge
  PMI8950), a mesma leitura da bola flutuante;
- journal: tenta ler; sem permissao, diz isso e aponta os logs
  proprios por servico em /run/nura/*.log.
"""
import glob
import os
import shutil
import subprocess
import sys

# No repo: device/nx591j/tools -> ../v9/src. No aparelho o instalador
# pode colocar os dois no mesmo diretorio; tenta os dois.
_HERE = os.path.dirname(os.path.abspath(__file__))
for _cand in (os.path.join(_HERE, "..", "v9", "src"), _HERE,
              "/usr/share/nura/src", "/usr/share/nura"):
    if os.path.isfile(os.path.join(_cand, "nura_sysinfo.py")):
        sys.path.insert(0, _cand)
        break

try:
    import nura_sysinfo
except ImportError:  # pragma: no cover - aparelho sem o modulo
    nura_sysinfo = None


def secao(titulo):
    print("\n== %s ==" % titulo)


def bateria(sys_root="/sys"):
    """Dict da bateria via nura_sysinfo, ou motivo da ausencia."""
    if nura_sysinfo is None:
        return None, "nura_sysinfo nao encontrado; sem leitura"
    info = nura_sysinfo.SysInfo(root=sys_root)
    bat = info.battery()
    if bat is None:
        return None, ("sem leitura: power_supply sem capacity valida "
                      "e fuel gauge PMI8950 sem estimativa")
    return bat, None


def journal(run_dir="/run/nura", runner=subprocess.run):
    """(linhas, motivo) do journal do boot; honesto sem permissao."""
    if shutil.which("journalctl") is None:
        return [], "journalctl ausente"
    try:
        r = runner(["journalctl", "-b", "--no-pager", "-n", "200"],
                   capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [], "journalctl falhou: %s" % exc
    texto = (r.stdout or "") + (r.stderr or "")
    if "insufficient permissions" in texto or "No journal files" in texto:
        logs = sorted(glob.glob(os.path.join(run_dir, "*.log")))
        return [], ("journal ilegivel sem sudo; logs proprios por "
                    "servico: %s" % (", ".join(logs) if logs
                                      else "nenhum em " + run_dir))
    linhas = [l for l in texto.splitlines() if l.strip()]
    if not linhas:
        return [], "journal vazio neste boot"
    return linhas, None


def _le(path):
    try:
        with open(path) as fh:
            return fh.read().strip()
    except OSError:
        return None


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    sys_root = argv[0] if argv else "/sys"
    secao("identidade")
    print("kernel:", _le("/proc/sys/kernel/osrelease") or "ilegivel")
    print("uptime_s:", (_le("/proc/uptime") or "?").split()[0])
    print("cmdline:", _le("/proc/cmdline") or "ilegivel")

    secao("bateria")
    bat, motivo = bateria(sys_root)
    if bat:
        print("capacidade: %s%% (%s)" % (bat["capacity"], bat["name"]))
        print("status:", bat.get("status") or "sem status nesta fonte")
    else:
        print(motivo)

    secao("memoria")
    print(_le("/proc/meminfo") or "ilegivel")

    secao("dri")
    dri = sorted(glob.glob("/dev/dri/*"))
    if not dri:
        print("sem /dev/dri")
    for no in dri:
        st = os.stat(no)
        print("%s uid=%d gid=%d modo=%04o" % (no, st.st_uid, st.st_gid,
                                              st.st_mode & 0o7777))

    secao("residuos conhecidos")
    print("cpufreq:", "presente" if glob.glob(
        os.path.join(sys_root, "devices/system/cpu/cpu*/cpufreq"))
        else "ausente (kernel)")
    print("bluetooth:", "presente" if glob.glob(
        os.path.join(sys_root, "class/bluetooth/hci*"))
        else "sem controlador hci* (kernel/hardware)")
    print("audio PCM:", "presente" if glob.glob("/dev/snd/pcm*")
          else "sem PCM em /dev/snd (kernel/ADSP/codec)")
    print("tv-audio.conf:", "presente" if os.path.isfile(
        "/etc/nura/tv-audio.conf") else "ausente (receptor nao "
        "configurado; depende de Bluetooth)")
    print("~/.ssh:", "presente" if os.path.isdir(
        os.path.expanduser("~/.ssh")) else "ausente")

    secao("journal")
    linhas, motivo = journal()
    if linhas:
        print("\n".join(linhas[-50:]))
    else:
        print(motivo)
    return 0


if __name__ == "__main__":
    sys.exit(main())

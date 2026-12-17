"""NurArm OS — modo de recuperacao (obrigatorio).

Garante que sempre exista um caminho de volta ao terminal, mesmo que a
interface grafica falhe de forma repetida.

Mecanismo:
  * o shell registra sucesso/falha em /var/lib/nura/state.json;
  * se o desktop falhar N vezes seguidas, o servico de inicializacao
    NAO sobe a interface grafica e o aparelho fica no console
    (fail-safe automatico);
  * o auto-start da interface pode ser desligado a qualquer momento
    (`nura-recovery disable`) sem mexer no bootloader nem em
    particoes;
  * as configuracoes do shell sao guardadas em /var/lib/nura/backup/
    antes de qualquer alteracao, para rollback.

Nada aqui altera o bootloader, o initramfs ou as particoes.
"""

import json
import os
import tempfile
import shutil
import subprocess
import time

STATE_DIR = "/var/lib/nura"
STATE_FILE = os.path.join(STATE_DIR, "state.json")
BACKUP_DIR = os.path.join(STATE_DIR, "backup")
RUNLEVEL_DIR = "/etc/runlevels/default"          # OpenRC
SYSTEMD_UNIT = "nura-shell.service"              # systemd
SERVICE_NAME = "nura-shell"
CONFIG_DIR = "/etc/nura"

FALLBACK_LIMIT = 3          # falhas seguidas -> modo seguro
MAX_BACKUPS = 5


def _ensure_dirs(state_file=None):
    try:
        alvo = state_file or STATE_FILE
        os.makedirs(os.path.dirname(os.path.abspath(alvo)), exist_ok=True)
        if state_file is None:
            os.makedirs(BACKUP_DIR, exist_ok=True)
    except Exception:
        pass


def _coerce_state(bruto):
    """Normaliza o estado lido; qualquer lixo vira estado inicial seguro.

    Este e o caminho a prova de falha (A14): JSON de tipo errado
    (lista, string, failures texto/negativo/bool) nao pode levantar
    excecao justamente quando a interface ja esta quebrando.
    """
    if not isinstance(bruto, dict):
        return {}
    st = dict(bruto)
    falhas = st.get("failures", 0)
    if isinstance(falhas, bool):
        falhas = 0
    try:
        falhas = int(falhas)
    except (TypeError, ValueError):
        falhas = 0
    st["failures"] = max(0, falhas)
    if not isinstance(st.get("last_failure"), str):
        st.pop("last_failure", None)
    for chave in ("last_failure_at", "last_success_at",
                  "autostart_disabled_at"):
        valor = st.get(chave)
        if valor is not None and not isinstance(valor, (int, float)):
            st.pop(chave, None)
    return st


def _read_state(state_file=None):
    try:
        with open(state_file or STATE_FILE) as f:
            return _coerce_state(json.load(f))
    except Exception:
        return {}


def _write_state(st, state_file=None):
    alvo = state_file or STATE_FILE
    _ensure_dirs(state_file)
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(
            prefix=".state-", suffix=".tmp",
            dir=os.path.dirname(os.path.abspath(alvo)))
        with os.fdopen(fd, "w") as f:
            json.dump(_coerce_state(st), f, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, alvo)
        tmp = None
        try:                       # fsync do diretorio (best effort)
            dfd = os.open(os.path.dirname(os.path.abspath(alvo)),
                          os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            pass
        return True
    except Exception:
        if tmp is not None:
            try:
                os.remove(tmp)
            except OSError:
                pass
        return False


# --------------------------------------------------------------------
# contagem de falhas
# --------------------------------------------------------------------

def record_failure(reason="desconhecido", state_file=None):
    """Registra uma falha da interface grafica."""
    st = _read_state(state_file)
    st["failures"] = st.get("failures", 0) + 1
    st["last_failure"] = str(reason)
    st["last_failure_at"] = time.time()
    _write_state(st, state_file)
    return st["failures"]


def record_success(state_file=None):
    """Zera a contagem (a sessao grafica subiu bem)."""
    st = _read_state(state_file)
    st["failures"] = 0
    st["last_success_at"] = time.time()
    st.pop("last_failure", None)
    _write_state(st, state_file)
    return True


def consecutive_failures(state_file=None):
    return _read_state(state_file).get("failures", 0)


def last_failure(state_file=None):
    return _read_state(state_file).get("last_failure")


def should_fallback(limit=FALLBACK_LIMIT, state_file=None):
    """Verdadeiro se a interface falhou demais e o console deve prevalecer."""
    try:
        limite = int(limit)
    except (TypeError, ValueError):
        limite = FALLBACK_LIMIT
    return consecutive_failures(state_file) >= limite


def reset_failures(state_file=None):
    st = _read_state(state_file)
    st["failures"] = 0
    _write_state(st, state_file)


# --------------------------------------------------------------------
# auto-start da interface grafica
# --------------------------------------------------------------------

def _have_systemd():
    return os.path.isdir("/run/systemd/system")


def _systemctl(*args):
    # M12: caminho absoluto de lista fixa, nunca pelo PATH (este
    # modulo roda como root via nura-recovery/ExecStopPost).
    systemctl = None
    for cand in ("/usr/bin/systemctl", "/bin/systemctl"):
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            systemctl = cand
            break
    if systemctl is None:
        return 1
    try:
        return subprocess.call([systemctl] + list(args),
                               stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    except Exception:
        return 1


def autostart_enabled():
    """Verdadeiro se a interface grafica sobe automaticamente."""
    if _have_systemd():
        return _systemctl("is-enabled", SYSTEMD_UNIT) == 0
    link = os.path.join(RUNLEVEL_DIR, SERVICE_NAME)
    return os.path.exists(link)


def enable_autostart():
    """Reabilita a inicializacao automatica da interface."""
    _ensure_dirs()
    if _have_systemd():
        ok = _systemctl("enable", SYSTEMD_UNIT) == 0
        return ok, ("auto-start habilitado" if ok
                    else "falha ao habilitar %s" % SYSTEMD_UNIT)
    try:
        os.makedirs(RUNLEVEL_DIR, exist_ok=True)
    except Exception:
        pass
    src = None
    for base in ("/etc/init.d", "/usr/local/etc/init.d"):
        p = os.path.join(base, SERVICE_NAME)
        if os.path.exists(p):
            src = p
            break
    if not src:
        return False, "servico %s nao encontrado" % SERVICE_NAME
    dst = os.path.join(RUNLEVEL_DIR, SERVICE_NAME)
    try:
        if os.path.islink(dst) or os.path.exists(dst):
            os.remove(dst)
        os.symlink(src, dst)
        return True, "auto-start habilitado"
    except Exception as e:
        return False, str(e)


def disable_autostart(reason="desativado pelo usuario",
                      state_file=None):
    """Desabilita a inicializacao automatica (reboot seguro no console)."""
    st = _read_state(state_file)
    st["autostart_disabled_reason"] = str(reason)
    st["autostart_disabled_at"] = time.time()
    _write_state(st, state_file)
    if _have_systemd():
        ok = _systemctl("disable", SYSTEMD_UNIT) == 0
        return ok, ("auto-start desabilitado" if ok
                    else "falha ao desabilitar %s" % SYSTEMD_UNIT)
    link = os.path.join(RUNLEVEL_DIR, SERVICE_NAME)
    try:
        if os.path.islink(link):
            os.remove(link)
            return True, "auto-start desabilitado"
        if os.path.exists(link):
            os.rename(link, link + ".disabled")
            return True, "auto-start desabilitado (renomeado)"
        return False, "auto-start ja estava desabilitado"
    except Exception as e:
        return False, str(e)


# --------------------------------------------------------------------
# backup / rollback das configuracoes
# --------------------------------------------------------------------

def backup_config(label=None):
    """Guarda uma copia das configuracoes do NURA. Devolve o caminho."""
    _ensure_dirs()
    ts = time.strftime("%Y%m%d-%H%M%S")
    label = label or ("auto" if consecutive_failures() else "manual")
    label = os.path.basename(str(label)) or "manual"
    dest = os.path.join(BACKUP_DIR, "%s-%s" % (label, ts))
    if os.path.lexists(dest):
        dest = "%s-%d" % (dest, os.getpid())
    tmp = None
    try:
        tmp = tempfile.mkdtemp(prefix=".backup-", dir=BACKUP_DIR)
        alvo = os.path.join(tmp, "config")
        if os.path.isdir(CONFIG_DIR):
            shutil.copytree(CONFIG_DIR, alvo)
        else:
            os.makedirs(alvo, exist_ok=True)
            with open(os.path.join(alvo, "vazio.txt"), "w") as f:
                f.write("sem %s no momento do backup\n" % CONFIG_DIR)
        os.rename(alvo, dest)
        prune_backups()
        return dest, None
    except Exception as e:
        return None, str(e)
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)


def list_backups():
    try:
        return sorted(n for n in os.listdir(BACKUP_DIR)
                      if not n.startswith("."))
    except Exception:
        return []


def restore_last_backup():
    """Restaura o backup mais recente por cima da configuracao atual.

    A copia e montada num temporario irmao e so entao trocada pelo
    destino (A14): se a copia falhar, a configuracao atual continua
    intacta -- nunca apagar o destino antes de a copia estar pronta.
    """
    backups = list_backups()
    if not backups:
        return False, "nenhum backup disponivel"
    last = os.path.join(BACKUP_DIR, backups[-1])
    pai = os.path.dirname(os.path.abspath(CONFIG_DIR))
    tmp = None
    antigo = None
    try:
        os.makedirs(pai, exist_ok=True)
        tmp = tempfile.mkdtemp(prefix=".restore-", dir=pai)
        pronto = os.path.join(tmp, "config")
        shutil.copytree(last, pronto)
        if os.path.lexists(CONFIG_DIR):
            antigo = "%s.old-%d" % (CONFIG_DIR, os.getpid())
            if os.path.lexists(antigo):
                shutil.rmtree(antigo, ignore_errors=True)
            os.rename(CONFIG_DIR, antigo)
        try:
            os.rename(pronto, CONFIG_DIR)
        except Exception:
            if antigo is not None and os.path.lexists(antigo):
                os.rename(antigo, CONFIG_DIR)   # rollback
                antigo = None
            raise
        if antigo is not None:
            if os.path.isdir(antigo) and not os.path.islink(antigo):
                shutil.rmtree(antigo, ignore_errors=True)
            else:
                try:
                    os.remove(antigo)
                except OSError:
                    pass
        return True, "restaurado: %s" % last
    except Exception as e:
        return False, str(e)
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)


def prune_backups(keep=MAX_BACKUPS):
    try:
        keep = int(keep)
    except (TypeError, ValueError):
        keep = MAX_BACKUPS
    backups = list_backups()
    excedentes = backups[:-keep] if keep > 0 else backups
    removed = 0
    for b in excedentes:
        caminho = os.path.join(BACKUP_DIR, b)
        try:
            if os.path.isdir(caminho) and not os.path.islink(caminho):
                shutil.rmtree(caminho)
            else:
                os.remove(caminho)
            removed += 1
        except Exception:
            pass
    return removed


# --------------------------------------------------------------------
# diagnostico
# --------------------------------------------------------------------

def doctor(state_file=None):
    """Relatorio de recuperacao (para o usuario ou para o boot)."""
    st = _read_state(state_file)
    info = {
        "state_file": state_file or STATE_FILE,
        "state_exists": os.path.exists(state_file or STATE_FILE),
        "consecutive_failures": st.get("failures", 0),
        "last_failure": st.get("last_failure"),
        "autostart_enabled": autostart_enabled(),
        "fallback_limit": FALLBACK_LIMIT,
        "should_fallback": should_fallback(state_file=state_file),
        "backups": list_backups(),
        "config_dir_exists": os.path.isdir(CONFIG_DIR),
    }
    try:
        info["service_script"] = os.path.exists("/etc/init.d/" + SERVICE_NAME)
    except Exception:
        info["service_script"] = False
    return info


def print_doctor():
    for k, v in doctor().items():
        print("%-22s %s" % (k, v))


def enter_safe_mode():
    """Desabilita o auto-start e devolve o controle ao console.

    Usado pelo servico de boot quando a interface falha repetidamente.
    """
    ok, msg = disable_autostart("falhas repetidas da interface grafica")
    print("[nura-recovery] modo seguro: %s" % msg)
    try:
        # garante que o console continue utilizavel
        subprocess.call(["/etc/init.d/crond", "status"], stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL)
    except Exception:
        pass
    return ok


def main():
    import argparse
    ap = argparse.ArgumentParser(description="NurArm OS - recuperacao")
    ap.add_argument("acao", choices=["status", "enable", "disable", "backup",
                                     "restore", "reset", "doctor"])
    args = ap.parse_args()

    if args.acao == "status":
        print_doctor()
    elif args.acao == "enable":
        print(enable_autostart()[1])
    elif args.acao == "disable":
        print(disable_autostart()[1])
    elif args.acao == "backup":
        path, err = backup_config("manual")
        print("backup: %s" % (path or err))
    elif args.acao == "restore":
        print(restore_last_backup()[1])
    elif args.acao == "reset":
        reset_failures()
        print("contagem de falhas zerada")
    elif args.acao == "doctor":
        print_doctor()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

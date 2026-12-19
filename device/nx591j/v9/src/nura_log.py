#!/usr/bin/env python3
"""Log proprio por servico, padrao LD36 (CANDW, 19/12/2026).

O journal do aparelho nao sobe (socket ausente: "No entries" mesmo
como root e "Failed to connect stdout to journal socket"), entao
cada servico NurArm escreve o proprio log em /run/nura/<nome>.log,
como o ld36_service ja fazia: teto simples de tamanho, arquivo
0640 grupo dev (legivel pelo desktop/diagnostico sem root) e
diretorio 0750 grupo dev. As unidades systemd saem do caminho do
journal (StandardOutput=null, StandardError=append: no mesmo
arquivo, so para traceback nao se perder).

O relogio de parede nasce errado no aparelho (07/11 na CANDW), por
isso cada linha leva carimbo monotonico de boot
(CLOCK_BOOTTIME, o mesmo relogio do estado de carga): "[+123.4s]"
ordena os eventos mesmo com a data errada.

Nunca levanta: log nao pode derrubar servico. A linha tambem vai
para stdout (OpenRC/terminal continuam vendo; no systemd o stdout
e null e quem vale e o arquivo).
"""
import os
import pwd
import time

LOG_DIR = os.environ.get("NURA_LOG_DIR", "/run/nura")
LOG_MAX_BYTES = 256 * 1024
LOG_GROUP = "dev"


def monotonic():
    """Segundos desde o boot (inclui suspensao quando disponivel)."""
    return time.clock_gettime(
        getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC))


def log_path(name, path=None):
    if path:
        return path
    return os.path.join(LOG_DIR, "%s.log" % name)


def _dev_gid():
    try:
        return pwd.getpwnam(LOG_GROUP).pw_gid
    except (KeyError, OSError):
        return None


def _ensure_dir(directory):
    os.makedirs(directory, mode=0o750, exist_ok=True)
    # /run/nura e compartilhado: dono root ou dev, grupo dev, 0750
    # -- o desktop atravessa e le os logs; outros usuarios, nao.
    # So acerta quando consegue (servico dev nao chowna dir root,
    # mas o grupo ja e dev de quem criou primeiro com este helper).
    try:
        os.chmod(directory, 0o750)
    except OSError:
        pass
    gid = _dev_gid()
    if gid is not None:
        try:
            os.chown(directory, -1, gid)
        except OSError:
            pass


def _trim(path):
    """Teto simples: acima do maximo, fica a metade final."""
    try:
        if os.path.getsize(path) <= LOG_MAX_BYTES:
            return
        with open(path, "rb") as fh:
            tail = fh.read()[-LOG_MAX_BYTES // 2:]
        with open(path, "wb") as fh:
            fh.write(tail.split(b"\n", 1)[-1])
    except OSError:
        pass


def write_log(name, line, path=None):
    """Uma linha com carimbo monotonico no log proprio; nunca levanta."""
    text = str(line).replace("\n", " ").strip()
    print("%s: %s" % (name, text), flush=True)
    target = log_path(name, path)
    try:
        directory = os.path.dirname(target)
        if directory:
            _ensure_dir(directory)
        _trim(target)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_APPEND,
                     0o640)
        try:
            os.fchmod(fd, 0o640)
            gid = _dev_gid()
            if gid is not None:
                try:
                    os.fchown(fd, -1, gid)
                except OSError:
                    pass
            os.write(fd, ("[+%.1fs] %s: %s\n"
                          % (monotonic(), name, text))
                     .encode("utf-8", "replace"))
        finally:
            os.close(fd)
    except OSError:
        pass
    return target

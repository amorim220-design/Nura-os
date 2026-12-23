#!/usr/bin/env python3
"""Coletor de diagnostico: bateria pelo fuel gauge e journal honesto.

Coleta de 23/12/2026: secoes de bateria/journal vazias sem motivo.
Aqui: power_supply vazio cai para o PMI8950, ausencia total diz o
motivo, e journal sem permissao aponta os logs por servico.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "tools"))
import nura_coleta  # noqa: E402

falhas = []


def check(nome, cond, detalhe=""):
    print(("  [ OK ] " if cond else "  [FALHA] ") + nome, detalhe)
    if not cond:
        falhas.append(nome)


def escreve(path, texto):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(texto)


with tempfile.TemporaryDirectory() as tmp:
    # power_supply vazio + fuel gauge com estimativa: le o PMI8950.
    dev = os.path.join(tmp, "bus/platform/drivers",
                       "nx591j-pmi8950-soc-probe", "dev0")
    escreve(os.path.join(dev, "soc_raw"), "200\n")
    escreve(os.path.join(dev, "soc_state"),
            "battery_missing=0\nfirst_estimate_done=1\n")
    bat, motivo = nura_coleta.bateria(tmp)
    check("bateria cai para o fuel gauge PMI8950",
          bat is not None and bat["name"] == "PMI8950 fuel gauge"
          and 0 < bat["capacity"] <= 100, repr(bat))

with tempfile.TemporaryDirectory() as tmp:
    bat, motivo = nura_coleta.bateria(tmp)
    check("sem fonte nenhuma: motivo honesto, nao secao vazia",
          bat is None and "sem leitura" in motivo, repr(motivo))


class R(object):
    stdout = ""
    stderr = ("No journal files were opened due to insufficient "
              "permissions.")


with tempfile.TemporaryDirectory() as tmp:
    escreve(os.path.join(tmp, "nura-shell.log"), "x\n")
    linhas, motivo = nura_coleta.journal(
        run_dir=tmp, runner=lambda *a, **k: R())
    check("journal sem permissao aponta logs por servico",
          linhas == [] and "nura-shell.log" in motivo, repr(motivo))

print("FALHAS:", falhas if falhas else "nenhuma")
sys.exit(1 if falhas else 0)

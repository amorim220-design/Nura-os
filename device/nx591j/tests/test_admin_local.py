#!/usr/bin/env python3
"""Admin local (docs/ADMIN-LOCAL.md): fronteiras do nura-update."""
import os, subprocess, sys
ROOT = os.path.join(os.path.dirname(__file__), "..", "..", "..")
def read(p):
    with open(os.path.join(ROOT, p)) as f: return f.read()
fails = []
def check(name, cond):
    print(("[ OK ] " if cond else "[FALHA] ") + name)
    if not cond: fails.append(name)

sudoers = read("device/nx591j/packaging/nura-update-sudoers").strip()
check("sudoers: so nura-update, sem argumentos, sem ALL de comando",
      sudoers == 'dev ALL=(root) NOPASSWD: /usr/bin/nura-update ""')
wrap = read("device/nx591j/packaging/nura-update")
check("wrapper recusa argumentos", '"$#" -ne 0' in wrap)
check("wrapper exige root", 'id -u' in wrap)
check("staging fixo", "/var/lib/nura/update/incoming" in wrap)
check("staging symlink recusado", "[ -L" in wrap)
check("SHA conferido antes de instalar",
      wrap.index("sha256sum -c") < wrap.index("exec /bin/sh"))
check("sem env herdado de caminho", "PATH=/usr/sbin" in wrap)
inst = read("device/nx591j/packaging/install-nura.sh")
check("instalador instala wrapper+sudoers com visudo",
      "visudo -cf \"$SRC/packaging/nura-update-sudoers\"" in inst
      and "/etc/sudoers.d/nura-update" in inst)
check("instalador nao da sudo geral", "dev ALL=(ALL" not in inst)
r = subprocess.run(["sh", os.path.join(ROOT, "device/nx591j/packaging/nura-update"), "x"],
                   capture_output=True, text=True)
check("wrapper com argumento sai 2", r.returncode == 2)
doc = read("docs/ADMIN-LOCAL.md")
check("doc registra achado su/PAM e limite do SHA",
      "authentication service cannot retrieve" in doc and "autenticidade" in doc)
print("TODOS OS TESTES PASSARAM" if not fails else f"FALHAS: {fails}")
sys.exit(1 if fails else 0)

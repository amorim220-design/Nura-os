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
      wrap.index("sha256sum -c") < wrap.index('/bin/sh "$INSTALLER"'))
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
# --- su/PAM: causa confirmada no Nubia (sem pam.d/su, su sem setuid)
pam = read("device/nx591j/packaging/nura-su.pam")
check("pam.d/su usa base-* como o sshd, sem enfraquecer",
      all(f"include  base-{x}" in pam for x in ("auth","account","password","session"))
      and not any(w in ln for ln in pam.splitlines() if not ln.startswith("#")
                  for w in ("pam_permit", "nullok")))
r = subprocess.run(["sh", os.path.join(ROOT,"device/nx591j/packaging/install-nura.sh"), "--dry-run"],
                   capture_output=True, text=True)
check("dry-run anuncia pam.d/su + setuid e nao altera",
      r.returncode == 0 and "/etc/pam.d/su" in r.stdout and "setuid" in r.stdout
      and "nenhuma alteracao" in r.stdout)
import tempfile, stat
with tempfile.TemporaryDirectory() as td:
    pamdir = os.path.join(td, "pam.d"); os.mkdir(pamdir)
    fake_su = os.path.join(td, "su")
    open(fake_su, "w").write("#!/bin/sh\n"); os.chmod(fake_su, 0o755)
    env = dict(os.environ, NURA_PAM_SU=os.path.join(pamdir, "su"),
               NURA_SU_BINS=fake_su, NURA_SU_BACKUP=os.path.join(td, "bk"))
    helper = os.path.join(ROOT, "device/nx591j/packaging/nura-fix-su.sh")
    r1 = subprocess.run(["sh", helper], env=env, capture_output=True, text=True)
    ok1 = (r1.returncode == 0
           and open(os.path.join(pamdir, "su")).read() == pam
           and bool(os.stat(fake_su).st_mode & stat.S_ISUID)
           and os.path.exists(os.path.join(td, "bk", "su-modos-anteriores.txt")))
    check("sandbox: instala pam.d/su, restaura setuid, backup de modos", ok1)
    r2 = subprocess.run(["sh", helper], env=env, capture_output=True, text=True)
    check("sandbox: idempotente na segunda rodada",
          r2.returncode == 0 and "sem alteracao" in r2.stdout)
print("TODOS OS TESTES PASSARAM" if not fails else f"FALHAS: {fails}")
sys.exit(1 if fails else 0)

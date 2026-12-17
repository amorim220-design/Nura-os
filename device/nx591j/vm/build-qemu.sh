#!/usr/bin/env bash
# Build a downloadable QEMU demo disk. Run on a disposable Linux runner.
set -euo pipefail
source_dir=$(cd "$(dirname "$0")/.." && pwd)
out="$PWD/nura-vm"
work=$(mktemp -d)
mkdir -p "$out"
kvm_acl_user=
trap 'if [[ -n ${pid:-} ]]; then kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi; if [[ -n ${kvm_acl_user:-} ]]; then sudo setfacl -x "u:$kvm_acl_user" /dev/kvm 2>/dev/null || true; fi; rm -rf "$work"' EXIT
cd "$work"

base_url=https://cloud-images.ubuntu.com/noble/current
base=noble-server-cloudimg-amd64.img
# B10: HTTPS forcado (sem downgrade p/ http em redirect). O SHA256
# vem da mesma origem; verificar a assinatura GPG (SHA256SUMS.gpg)
# com a chave da Canonical e o passo recomendado em
# docs/SUPPLY-CHAIN.md (residuo: chave nao importada neste script).
curl --proto '=https' --tlsv1.2 -fsSLo "$base" "$base_url/$base"
curl --proto '=https' --tlsv1.2 -fsSLo SHA256SUMS "$base_url/SHA256SUMS"
grep -E "[ *]$base$" SHA256SUMS | sha256sum --check
qemu-img create -f qcow2 -F qcow2 -b "$work/$base" work.qcow2
qemu-img resize work.qcow2 8G
cp /usr/share/OVMF/OVMF_CODE_4M.fd "$out/OVMF_CODE_4M.fd"
cp /usr/share/OVMF/OVMF_VARS_4M.fd "$out/OVMF_VARS_4M.fd"

mkdir -p payload
cp -r "$source_dir/src" "$source_dir/assets" "$source_dir/vm" payload/
tar -czf nura.tgz -C payload .
printf 'instance-id: nura-vm\nlocal-hostname: nura-vm\n' >meta-data
cat >user-data <<'EOF'
#cloud-config
apt:
  preserve_sources_list: true
package_update: true
packages:
  - xserver-xorg-core
  - xserver-xorg-input-libinput
  - xinit
  - openbox
  - python3-cairo
  - python3-tk
  - python3-pil.imagetk
  - fonts-dejavu-core
write_files:
  - path: /usr/local/bin/nura-vm-session
    permissions: '0755'
    content: |
      #!/bin/sh
      exec /usr/sbin/runuser -u nura -- /bin/sh -c '/usr/bin/openbox & exec /usr/bin/python3 -B /opt/nura/vm/nura-desktop.py'
  - path: /etc/systemd/system/nura-vm.service
    permissions: '0644'
    content: |
      [Unit]
      Description=NurArm OS desktop for QEMU
      After=systemd-user-sessions.service

      [Service]
      TimeoutStartSec=600
      Restart=on-failure
      RestartSec=5
      ExecStartPre=/usr/bin/install -d -m 0700 -o nura -g nura /run/nura-vm
      ExecStartPre=/usr/bin/rm -f /run/nura-vm/ready
      ExecStart=/usr/bin/xinit /usr/local/bin/nura-vm-session -- /usr/bin/Xorg :0 vt7 -keeptty -nolisten tcp -auth /run/nura/xauthority
      StandardOutput=journal+console
      StandardError=journal+console
      ExecStartPost=/bin/sh -c 'for i in $(seq 1 480); do if [ -f /run/nura-vm/ready ]; then echo NURA_VM_READY > /dev/ttyS0; exit 0; fi; sleep 1; done; exit 1'

      [Install]
      WantedBy=multi-user.target
  - path: /usr/local/bin/nura-vm-mobile-setup
    permissions: '0755'
    content: |
      #!/bin/sh
      set -eu
      cp -p /etc/fstab /etc/fstab.nura-original
      # O firmware e o GRUB ja leem essas particoes antes do Linux.
      # Se udev demorar a achar os rotulos, o desktop ainda pode iniciar.
      awk '$1 !~ /^#/ && ($2 == "/boot" || $2 == "/boot/efi") {
        $4 = $4 ",nofail,x-systemd.device-timeout=15s"
        $6 = 0
      } {print}' /etc/fstab > /etc/fstab.nura
      cat /etc/fstab.nura > /etc/fstab
      rm /etc/fstab.nura
      systemctl mask --now snapd.service snapd.socket snapd.seeded.service \
        ModemManager.service udisks2.service
  # M13: o disco exportado e o da primeira boot. Sem limpeza, todos
  # os downloads compartilhariam machine-id e chaves SSH de host.
  # Este script roda uma unica vez, na boot de build (marcador
  # criado no runcmd e removido aqui), depois do cloud-init e do
  # desktop subirem; o build so exporta apos o marcador serial.
  - path: /usr/local/bin/nura-vm-export-clean
    permissions: '0755'
    content: |
      #!/bin/sh
      set -eu
      rm -f /etc/ssh/ssh_host_*
      : > /etc/machine-id
      rm -f /var/lib/dbus/machine-id
      cloud-init clean --logs || true
      # Sem isto o cloud-init rerodaria na boot do usuario (sem seed)
      # e poderia atrasar/reconfigurar a VM ja pronta.
      touch /etc/cloud/cloud-init.disabled
      journalctl --rotate >/dev/null 2>&1 || true
      journalctl --vacuum-time=1s >/dev/null 2>&1 || true
      rm -rf /var/log/journal/* /var/lib/cloud/instances /var/lib/cloud/instance
      for f in /var/log/*.log; do
        if [ -f "$f" ]; then : > "$f"; fi
      done
      : > /var/log/wtmp || true
      : > /var/log/btmp || true
      rm -f /root/.bash_history /home/nura/.bash_history
      rm -f /var/lib/nura-vm/export-clean-pending
      sync
      echo NURA_VM_CLEANED > /dev/ttyS0
  - path: /etc/systemd/system/nura-vm-export-clean.service
    permissions: '0644'
    content: |
      [Unit]
      Description=Remove first-boot identity before disk export
      After=cloud-final.service nura-vm.service
      ConditionPathExists=/var/lib/nura-vm/export-clean-pending

      [Service]
      Type=oneshot
      ExecStart=/usr/local/bin/nura-vm-export-clean

      [Install]
      WantedBy=multi-user.target
  # Na boot do usuario as chaves de host removidas acima sao
  # regeneradas unicas (machine-id o systemd regenera sozinho a
  # partir do arquivo vazio).
  - path: /etc/systemd/system/nura-vm-identity.service
    permissions: '0644'
    content: |
      [Unit]
      Description=Generate unique SSH host keys on first user boot
      Before=ssh.service sshd.service
      ConditionPathExists=!/etc/ssh/ssh_host_ed25519_key

      [Service]
      Type=oneshot
      ExecStart=/usr/bin/ssh-keygen -A
      RemainAfterExit=yes

      [Install]
      WantedBy=multi-user.target
runcmd:
  - [/usr/local/bin/nura-vm-mobile-setup]
  - [adduser, --disabled-password, --gecos, '', nura]
  - [mkdir, -p, /mnt/nura-seed, /opt/nura]
  - [mount, -o, ro, LABEL=cidata, /mnt/nura-seed]
  - [tar, -xzf, /mnt/nura-seed/nura.tgz, -C, /opt/nura]
  - [umount, /mnt/nura-seed]
  - [mkdir, -p, /var/lib/nura-vm]
  - [touch, /var/lib/nura-vm/export-clean-pending]
  - [systemctl, daemon-reload]
  - [systemctl, enable, nura-vm-identity.service, nura-vm-export-clean.service]
  - [systemctl, enable, --now, nura-vm.service]
  # --no-block: o job espera o After=cloud-final.service sem travar
  # o proprio runcmd que o enfileirou.
  - [systemctl, --no-block, start, nura-vm-export-clean.service]
EOF
genisoimage -quiet -output seed.iso -volid cidata -joliet -rock user-data meta-data nura.tgz

accel=(-accel tcg -cpu max)
# B11: nunca chmod a+rw (KVM gravavel por qualquer usuario local ate
# o reboot). Acesso normal e pelo grupo kvm; fora da CI, concede ACL
# so para este usuario e reverte no trap de saida.
if [[ -c /dev/kvm && -r /dev/kvm && -w /dev/kvm ]]; then
  accel=(-accel kvm -cpu host)
elif [[ -c /dev/kvm ]] && command -v setfacl >/dev/null 2>&1 \
    && sudo setfacl -m "u:$(id -un):rw" /dev/kvm; then
  kvm_acl_user=$(id -un)
  accel=(-accel kvm -cpu host)
else
  echo "Sem acesso a /dev/kvm (grupo kvm?); usando emulacao TCG." >&2
fi
qemu-system-x86_64 "${accel[@]}" -m 3072 -smp 4 -machine q35 \
  -drive "if=pflash,format=raw,readonly=on,file=$out/OVMF_CODE_4M.fd" \
  -drive "if=pflash,format=raw,file=$out/OVMF_VARS_4M.fd" \
  -drive if=virtio,format=qcow2,file=work.qcow2 \
  -drive media=cdrom,format=raw,file=seed.iso \
  -nic user,model=virtio-net-pci -device qemu-xhci -device usb-tablet \
  -display none -serial file:serial.log -monitor unix:monitor.sock,server,nowait &
pid=$!

wait_for_desktop() {
  for ((i=0;i<540;i++)); do
    if grep -q NURA_VM_READY serial.log 2>/dev/null; then return; fi
    kill -0 "$pid"
    sleep 3
  done
  tail -100 serial.log
  return 1
}
wait_for_cleaned() {
  # M13: nao exportar antes de a identidade da primeira boot ser
  # removida dentro do guest (marcador serial do export-clean).
  for ((i=0;i<180;i++)); do
    if grep -q NURA_VM_CLEANED serial.log 2>/dev/null; then return; fi
    kill -0 "$pid"
    sleep 3
  done
  tail -100 serial.log
  return 1
}
poweroff_vm() {
  printf 'system_powerdown\n' | socat - UNIX-CONNECT:monitor.sock
  for ((i=0;i<90;i++)); do
    if ! kill -0 "$pid" 2>/dev/null; then wait "$pid"; pid=; return; fi
    sleep 2
  done
  return 1
}
wait_for_desktop
echo "First boot rendered the desktop"
wait_for_cleaned
echo "First-boot identity cleaned for export"
poweroff_vm
qemu-img convert -c -O qcow2 work.qcow2 "$out/nura-os.qcow2"
qemu-img check "$out/nura-os.qcow2"

# Boot a temporary overlay of the exported disk with no installer ISO.
qemu-img create -f qcow2 -F qcow2 -b "$out/nura-os.qcow2" smoke.qcow2
cp /usr/share/OVMF/OVMF_VARS_4M.fd smoke-vars.fd
rm -f serial.log monitor.sock
qemu-system-x86_64 -accel tcg -cpu max -m 2048 -smp 2 -machine q35 \
  -drive "if=pflash,format=raw,readonly=on,file=$out/OVMF_CODE_4M.fd" \
  -drive if=pflash,format=raw,file=smoke-vars.fd \
  -drive if=virtio,format=qcow2,file=smoke.qcow2 \
  -nic none -device qemu-xhci -device usb-tablet \
  -display none -serial file:serial.log -monitor unix:monitor.sock,server,nowait &
pid=$!
wait_for_desktop
echo "Exported disk booted and rendered the desktop"
poweroff_vm
cp /usr/share/OVMF/OVMF_VARS_4M.fd "$out/OVMF_VARS_4M.fd"
cat >"$out/README.txt" <<'EOF'
NurArm OS para QEMU x86_64

Extraia o ZIP. Em um computador com QEMU, execute na pasta extraida:

qemu-system-x86_64 -machine q35 -m 3072 -smp 4 -drive if=pflash,format=raw,readonly=on,file=OVMF_CODE_4M.fd -drive if=pflash,format=raw,file=OVMF_VARS_4M.fd -drive if=virtio,format=qcow2,file=nura-os.qcow2 -device qemu-xhci -device usb-tablet -nic none

O NURA abre automaticamente. Use mouse e teclado. Esc sai da tela cheia.
Para desligar pelo monitor do QEMU: Ctrl+Alt+2 e system_powerdown.
No Termux, execute na pasta extraida:
qemu-system-x86_64 -machine q35 -accel tcg -cpu max -m 2048 -smp 2 -drive if=pflash,format=raw,readonly=on,file=OVMF_CODE_4M.fd -drive if=pflash,format=raw,file=OVMF_VARS_4M.fd -drive if=virtio,format=qcow2,file=nura-os.qcow2 -device qemu-xhci -device usb-tablet -nic none -vnc 127.0.0.1:0 -serial mon:stdio
No AVNC, conecte a 127.0.0.1, porta 5900.

O disco usa Ubuntu x86_64 e UEFI.
O disco e para VM; o kernel e os drivers do NX591J nao fazem parte dele.
EOF
(cd "$out" && sha256sum nura-os.qcow2 > SHA256SUMS)

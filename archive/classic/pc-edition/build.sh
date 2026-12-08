#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEBIAN_VERSION="${DEBIAN_VERSION:-12}"
case "$DEBIAN_VERSION" in
  10) CODENAME=buster; MIRROR=http://archive.debian.org/debian; SECURITY_MIRROR=http://archive.debian.org/debian-security; ARCHIVE_AREAS="main contrib non-free" ;;
  11) CODENAME=bullseye; MIRROR=http://archive.debian.org/debian; SECURITY_MIRROR=http://archive.debian.org/debian-security; ARCHIVE_AREAS="main contrib non-free" ;;
  12) CODENAME=bookworm; MIRROR=http://deb.debian.org/debian; SECURITY_MIRROR=http://security.debian.org/debian-security; ARCHIVE_AREAS="main contrib non-free non-free-firmware" ;;
  *) echo "Unsupported DEBIAN_VERSION=$DEBIAN_VERSION (choose 10, 11, or 12)" >&2; exit 2 ;;
esac

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run this build script as root inside a Debian build container." >&2
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends cpio live-build debootstrap xorriso squashfs-tools grub-pc-bin grub-efi-amd64-bin mtools dosfstools ca-certificates curl

BUILD_DIR="$(mktemp -d "${TMPDIR:-/tmp}/neoos-live-build.XXXXXX")"
OUT="$ROOT/out"
trap 'rm -rf "$BUILD_DIR"' EXIT
mkdir -p "$OUT" "$BUILD_DIR/config"

cd "$BUILD_DIR"
lb config \
  --mode debian \
  --distribution "$CODENAME" \
  --architectures amd64 \
  --binary-images iso-hybrid \
  --archive-areas "$ARCHIVE_AREAS" \
  --mirror-bootstrap "$MIRROR" \
  --mirror-chroot "$MIRROR" \
  --mirror-chroot-security "$SECURITY_MIRROR" \
  --mirror-binary "$MIRROR" \
  --debian-installer live \
  --iso-application "NeoOS PC Edition Debian $DEBIAN_VERSION" \
  --iso-publisher "NeoOS Project" \
  --iso-volume "NEOOS_D$DEBIAN_VERSION" \
  --bootappend-live "boot=live components quiet splash username=neoos"

mkdir -p config/package-lists config/includes.chroot/usr/local/bin \
  config/includes.chroot/usr/local/lib/yangyang-core \
  config/includes.chroot/usr/share/applications \
  config/includes.chroot/etc/xdg/autostart \
  config/includes.chroot/etc/apt/apt.conf.d

cat > config/package-lists/neoos.list.chroot <<'PACKAGES'
task-kde-desktop
sddm
konsole
dolphin
kate
firefox-esr
network-manager
sudo
python3
python3-tk
fonts-noto-cjk
fonts-noto-core
locales
live-boot
live-config
live-config-systemd
plymouth
plymouth-themes
pciutils
lshw
mesa-vulkan-drivers
vulkan-tools
firmware-linux
firmware-linux-nonfree
htop
git
curl
wget
ca-certificates
PACKAGES

cp "$ROOT/yangyang-core/providers.py" config/includes.chroot/usr/local/lib/yangyang-core/providers.py
cp "$ROOT/yangyang-core/desktop.py" config/includes.chroot/usr/local/lib/yangyang-core/desktop.py
cp "$ROOT/os/welcome.py" config/includes.chroot/usr/local/lib/neoos-welcome.py
cat > config/includes.chroot/usr/local/bin/yangyang-ai <<'LAUNCHER'
#!/usr/bin/env bash
exec /usr/bin/python3 /usr/local/lib/yangyang-core/desktop.py "$@"
LAUNCHER
cat > config/includes.chroot/usr/local/bin/neoos-welcome <<'LAUNCHER'
#!/usr/bin/env bash
exec /usr/bin/python3 /usr/local/lib/neoos-welcome.py "$@"
LAUNCHER
cat > config/includes.chroot/usr/local/bin/neoos-hardware <<'HARDWARE'
#!/usr/bin/env bash
set -u
echo "=== NeoOS Hardware ==="
echo
echo "[CPU]"
lscpu | grep -E 'Model name|CPU\(s\)|Architecture' || true
echo
echo "[GPU]"
lspci | grep -Ei 'vga|3d|display' || true
echo
echo "[Memory]"
free -h
echo
echo "[Storage]"
lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINTS 2>/dev/null || true
echo
echo "[Kernel]"
uname -a
echo
echo "[OpenGL]"
if command -v glxinfo >/dev/null 2>&1; then
  glxinfo -B 2>/dev/null | grep -E 'OpenGL vendor|OpenGL renderer|OpenGL version' || true
else
  echo "glxinfo not installed"
fi
HARDWARE
chmod +x config/includes.chroot/usr/local/bin/yangyang-ai config/includes.chroot/usr/local/bin/neoos-welcome config/includes.chroot/usr/local/bin/neoos-hardware

cat > config/includes.chroot/usr/share/applications/yangyang-ai.desktop <<'DESKTOP'
[Desktop Entry]
Type=Application
Name=YangYang AI
GenericName=AI Chat
Comment=Choose a model provider and chat with YangYang AI
Exec=/usr/local/bin/yangyang-ai
Icon=applications-internet
Terminal=false
Categories=Utility;Chat;
DESKTOP
cat > config/includes.chroot/etc/xdg/autostart/neoos-welcome.desktop <<'DESKTOP'
[Desktop Entry]
Type=Application
Name=NeoOS Welcome
Comment=Welcome and first-boot choices for NeoOS PC Edition
Exec=/usr/local/bin/neoos-welcome
Terminal=false
X-KDE-autostart-after=panel
DESKTOP
cat > config/includes.chroot/etc/neoos-release <<EOF
NAME="NeoOS PC Edition"
DEBIAN_VERSION="$DEBIAN_VERSION"
DEBIAN_CODENAME="$CODENAME"
PRETTY_NAME="NeoOS PC Edition (Debian $DEBIAN_VERSION $CODENAME)"
EOF
cat > config/includes.chroot/etc/issue <<EOF
NeoOS PC Edition (Debian $DEBIAN_VERSION $CODENAME) \\n \\l
EOF
cat > config/includes.chroot/etc/apt/apt.conf.d/99neoos-archive <<'APTCONF'
Acquire::Check-Valid-Until "false";
APTCONF

lb build
shopt -s nullglob
images=("$BUILD_DIR"/*.iso)
if [[ "${#images[@]}" -eq 0 ]]; then
  echo "live-build finished without producing an ISO." >&2
  find "$BUILD_DIR" -maxdepth 2 -type f -name '*.iso' -print >&2
  exit 1
fi
cp "${images[0]}" "$OUT/neoos-pc-debian${DEBIAN_VERSION}.iso"
sha256sum "$OUT/neoos-pc-debian${DEBIAN_VERSION}.iso" > "$OUT/neoos-pc-debian${DEBIAN_VERSION}.sha256"
ls -lh "$OUT/neoos-pc-debian${DEBIAN_VERSION}.iso" "$OUT/neoos-pc-debian${DEBIAN_VERSION}.sha256"

#!/bin/sh
# install.sh [PREFIX]: install gpu-check and gpu-frame on an installed system
# (Omarchy on Orchard), from this directory or the unpacked gpu-check-dist.tar.gz.
#   ./install.sh               ~/.local/bin (no root needed)
#   sudo ./install.sh /usr/local   /usr/local/bin for every user
# gpu-frame uses the system's glvnd and Mesa (libEGL, libGLESv2, libgbm, Zink).
set -eu
D=$(cd "$(dirname "$0")" && pwd)
PREFIX=${1:-$HOME/.local}
frame=$D/build/gpu-frame
[ -x "$frame" ] || frame=$D/gpu-frame
check=$D/rootfs/usr/bin/gpu-check
[ -f "$check" ] || check=$D/gpu-check
[ -x "$frame" ] || { echo "install.sh: no gpu-frame (run make on an aarch64 Linux machine first)" >&2; exit 1; }
if ldd "$frame" | grep 'not found'; then
    echo "install.sh: gpu-frame needs the libraries above (mesa, libglvnd, wayland)" >&2
    exit 1
fi
mkdir -p "$PREFIX/bin"
install -m 755 "$frame" "$PREFIX/bin/gpu-frame"
install -m 755 "$check" "$PREFIX/bin/gpu-check"
echo "installed $PREFIX/bin/gpu-check and $PREFIX/bin/gpu-frame"
ls /usr/lib/dri/zink_dri.so >/dev/null 2>&1 || echo "note: no /usr/lib/dri/zink_dri.so: GLES cannot reach the GPU through Zink"
ls /usr/share/vulkan/icd.d/powervr* >/dev/null 2>&1 || echo "note: no powervr Vulkan ICD in /usr/share/vulkan/icd.d"
case ":$PATH:" in *":$PREFIX/bin:"*) ;; *) echo "note: $PREFIX/bin is not on PATH; run $PREFIX/bin/gpu-check" ;; esac
echo "run it in the desktop's terminal (or over SSH as the desktop's user): gpu-check"

#!/bin/sh
# SPDX-License-Identifier: MIT
# bundle.sh GPU_FRAME OUT [MESA_ROOT]: gpu-frame with Mesa's GL-on-Vulkan stack and
# every library they need, in one directory, for a RAM payload (which has BusyBox
# and no glibc). Like OrchardLinux's a7vk and a8vk Vulkan bundles: everything starts
# through the bundled glibc loader (lib/ld-linux-aarch64.so.1 --library-path lib),
# nothing is installed.
#
# MESA_ROOT (default /) is where Mesa comes from: / takes this machine's Mesa; a
# directory with the J71's packages extracted into it (mesa, libglvnd,
# vulkan-icd-loader from Orchard's Omarchy repository; bsdtar -xf PKG -C DIR) takes
# theirs. Its libraries' own dependencies come from this machine (same ABI: aarch64
# Arch Linux). OUT gets:
#   gpu-frame                    the wrapper gpu-check runs (/opt/gpu-check/gpu-frame)
#   bin/gpu-frame
#   lib/                         glibc and the loader, glvnd's libEGL/libGLESv2, libEGL_mesa,
#                                libgallium (Zink), libgbm and dri_gbm, libvulkan, the
#                                powervr Vulkan driver and its ICD manifest
#   share/glvnd/egl_vendor.d/    Mesa as the only EGL vendor
#   vk/                          the A7 compute ladder, when A7VK (an a7vk bundle) is given
# Only the powervr Vulkan driver is bundled, so Zink cannot fall back to lavapipe.
set -eu
FRAME=${1:?usage: bundle.sh GPU_FRAME OUT [MESA_ROOT]}
OUT=${2:?usage: bundle.sh GPU_FRAME OUT [MESA_ROOT]}
ROOT=${3:-/}
[ "$(uname -m)" = aarch64 ] || { echo "bundle.sh: run it on aarch64 Linux" >&2; exit 1; }
L=$ROOT/usr/lib

find_lib() { # the first match of a glob under the Mesa root's lib directory
    for f in $L/$1; do [ -e "$f" ] && { echo "$f"; return 0; }; done
    return 1
}
gallium=$(find_lib 'libgallium-*.so') || { echo "bundle.sh: no libgallium in $L" >&2; exit 1; }
need="$L/libEGL.so.1 $L/libGLESv2.so.2 $L/libEGL_mesa.so.0 $gallium $L/libgbm.so.1 $L/libvulkan.so.1"
for f in $need $L/gbm/dri_gbm.so; do
    [ -e "$f" ] || { echo "bundle.sh: missing $f" >&2; exit 1; }
done
pvr=$(find_lib libvulkan_powervr_mesa.so) || echo "bundle.sh: warning: no libvulkan_powervr_mesa.so in $L: Zink will find no GPU" >&2

rm -rf "$OUT"
mkdir -p "$OUT/bin" "$OUT/lib/gbm" "$OUT/lib/dri" "$OUT/share/glvnd/egl_vendor.d"
cp "$FRAME" "$OUT/bin/gpu-frame"
for f in $need; do cp -L "$f" "$OUT/lib/"; done
cp -L "$L/gbm/dri_gbm.so" "$OUT/lib/gbm/"
[ -e "$L/dri/zink_dri.so" ] && cp -L "$L/dri/zink_dri.so" "$OUT/lib/dri/"
if [ -n "${pvr:-}" ]; then
    cp -L "$pvr" "$OUT/lib/"
    printf '{ "file_format_version": "1.0.1", "ICD": { "library_path": "./libvulkan_powervr_mesa.so", "api_version": "1.4.0" } }\n' \
        > "$OUT/lib/powervr_icd.json"
fi
printf '{ "file_format_version": "1.0.0", "ICD": { "library_path": "libEGL_mesa.so.0" } }\n' \
    > "$OUT/share/glvnd/egl_vendor.d/50_mesa.json"
[ -e "$ROOT/usr/share/drirc.d/00-mesa-defaults.conf" ] && mkdir -p "$OUT/share/drirc.d" &&
    cp "$ROOT/usr/share/drirc.d/00-mesa-defaults.conf" "$OUT/share/drirc.d/"

# Every library they need, the Mesa root's first, then this machine's; and the loader.
missing=
for x in "$OUT"/bin/gpu-frame "$OUT"/lib/*.so* "$OUT"/lib/gbm/*.so "$OUT"/lib/dri/*.so; do
    [ -e "$x" ] || continue
    LD_LIBRARY_PATH=$L ldd "$x" 2>/dev/null
done > "$OUT/.ldd"
missing=$(grep 'not found' "$OUT/.ldd" | awk '{print $1}' | sort -u | tr '\n' ' ')
awk '/=> \//{print $3}' "$OUT/.ldd" | sort -u | while read -r l; do
    [ -e "$OUT/lib/${l##*/}" ] || cp -L "$l" "$OUT/lib/"
done
rm -f "$OUT/.ldd"
cp -L /lib/ld-linux-aarch64.so.1 "$OUT/lib/"
[ -z "$missing" ] || { echo "bundle.sh: libraries not found: $missing" >&2; exit 1; }

# The A7 compute ladder for stage 2 (an a7vk bundle: run.sh and its own lib/).
if [ -n "${A7VK:-}" ]; then
    cp -a "$A7VK" "$OUT/vk"
fi

cat > "$OUT/gpu-frame" <<'SH'
#!/bin/sh
# gpu-frame with the bundle's glibc, glvnd and Mesa (Zink on the powervr Vulkan driver).
D=$(cd "$(dirname "$0")" && pwd)
export __EGL_VENDOR_LIBRARY_DIRS=$D/share/glvnd/egl_vendor.d GBM_BACKENDS_PATH=$D/lib/gbm
export LIBGL_DRIVERS_PATH=$D/lib/dri VK_DRIVER_FILES=$D/lib/powervr_icd.json VK_ICD_FILENAMES=$D/lib/powervr_icd.json
export MESA_SHADER_CACHE_DISABLE=true XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-/tmp}
[ -d "$D/share/drirc.d" ] && export DRIRC_CONFIGDIR=$D/share/drirc.d
exec "$D/lib/ld-linux-aarch64.so.1" --library-path "$D/lib" "$D/bin/gpu-frame" "$@"
SH
chmod 755 "$OUT/gpu-frame"
(cd "$OUT" && find . -type f | sort | xargs sha256sum > SHA256SUMS)
size=$(du -sm "$OUT" | cut -f1)
echo "bundle.sh: $OUT, $size MB"
ls "$OUT/lib" | grep -q '^libLLVM' &&
    echo "bundle.sh: note: libgallium links LLVM (llvmpipe); a Mesa built with -Dllvm=disabled -Dgallium-drivers=zink is far smaller" >&2
exit 0

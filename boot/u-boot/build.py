#!/usr/bin/env python3
"""Build U-Boot for a chip and pack it for the bootloader that starts it.

The chip's `[u-boot]` (chips/<soc>.toml) names the configuration. The output is
the image that goes into the phone's boot partition. `orchard run` calls this;
don't run it by hand (AGENTS.md).
"""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tomllib

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT / 'producers')]
import buildenv
import samsung_image

IMAGE = 'localhost/orchard-hardware-kernel-toolchain:bookworm'
BUILD = r'''
export CROSS_COMPILE=aarch64-linux-gnu- KBUILD_BUILD_USER=orchard KBUILD_BUILD_HOST=orchard
make -C "$ORCHARD_SRC" O="$ORCHARD_OUT" "$@"
make -C "$ORCHARD_SRC" O="$ORCHARD_OUT" -j"$(nproc)"
'''


def build(soc, source, output):
    chip = tomllib.loads((ROOT / 'chips' / f'{soc}.toml').read_text())
    settings = chip.get('u-boot')
    if not settings:
        raise SystemExit(f'chips/{soc}.toml has no [u-boot]')
    if not (source / 'doc/board').is_dir():
        raise SystemExit(f'No U-Boot source tree: {source}')
    # Beside the source, as a kernel tree's build output is.
    out = source / '.orchard-out/u-boot'
    out.mkdir(parents=True, exist_ok=True)
    epoch = subprocess.check_output(['git', '-C', str(source), 'log', '-1', '--format=%ct'], text=True).strip()
    buildenv.build(IMAGE, ROOT / 'kernel/Containerfile', ROOT / 'kernel')
    buildenv.run(IMAGE, ['bash', '-euc', BUILD, 'build', *settings['config']],
                 [(source, '/src', False), (out, '/out', False)], env={'SOURCE_DATE_EPOCH': epoch})
    # U-Boot with its own device tree behind it, which it takes before S-Boot's.
    packed = samsung_image.image(chip['cpid'], (out / 'u-boot.bin').read_bytes(), (out / 'u-boot.dtb').read_bytes())
    output.parent.mkdir(parents=True, exist_ok=True)
    partial = output.with_name(output.name + '.partial')
    partial.write_bytes(packed)
    os.replace(partial, output)
    print(f'U-Boot for {soc}: {output} ({len(packed)} bytes)')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('chip', help='the chip file in chips/, without .toml')
    parser.add_argument('--source', type=Path, required=True, help='a U-Boot tree, built as it is')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    build(args.chip, args.source.resolve(), args.output.resolve())


if __name__ == '__main__':
    main()

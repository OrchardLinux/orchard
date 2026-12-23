#!/usr/bin/env python3
"""Package public hardware outputs and bind quiet assets to their build patches."""
import argparse
import hashlib
import json
from pathlib import Path
import tarfile
import tomllib


def receipt(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('Expected regular component: ' + str(path))
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1048576), b''):
            digest.update(block)
    return {'bytes': path.stat().st_size, 'sha256': digest.hexdigest()}


def package(directory, output, device='j71b', platform=None):
    """A platform bundle carries every DTB in kernel/dtbs; a device bundle only its own.

    The boot tools and m1n1/Pongo are arm64, for the arm64 platforms that boot through m1n1: a
    32-bit platform (apple-armv7, mediatek-armv7) gets a bundle of its kernel alone.
    """
    if output.exists():
        raise FileExistsError(output)
    here = Path(__file__).resolve().parents[1]
    described = {'arch': 'arm64', 'image': 'Image.gz', 'loader': 'm1n1'}
    if platform:
        described = tomllib.loads((here / 'platforms' / f'{platform}.toml').read_text())['kernel']
    arm64 = described['arch'] == 'arm64' and described['loader'] == 'm1n1'
    dtb = 'kernel/dtbs' if platform else f'kernel/{device}.dtb'
    if platform and not any((directory / dtb).glob('*.dtb')):
        raise ValueError('Platform device trees are missing')
    tools = ('boot/busybox', 'boot/dropbear', 'boot/dropbearkey', 'boot/wpa_supplicant', 'boot/wpa_cli', 'boot/iw',
             'quiet/m1n1.bin', 'quiet/pongo.bin')
    for name in (f"kernel/{described['image']}", *(() if platform else (dtb,)), 'kernel/kernel.release',
                 *(tools if arm64 else ())):
        receipt(directory / name)
    if not any((directory / 'kernel/lib/modules').rglob('*.ko')):
        raise ValueError('Kernel modules are missing')
    if arm64:
        quiet = {'schema': 1, 'profile': platform or device, 'presentation': 'black',
                 'files': {role: receipt(directory / 'quiet' / name)
                           for role, name in (('loader', 'm1n1.bin'), ('pongo', 'pongo.bin'))},
                 'patches': {name: receipt(here / 'boot/quiet' / name)['sha256']
                             for name in ('pongo.patch',)}}
        # Pongo's kernel patcher (boot/quiet/README.md), where the build made it.
        if (directory / 'quiet/pongo-kpf.bin').is_file():
            quiet['files']['kernel_patcher'] = receipt(directory / 'quiet/pongo-kpf.bin')
        (directory / 'quiet/quiet-boot.json').write_text(json.dumps(quiet, indent=2) + '\n')
    files = {}
    for path in sorted(directory.rglob('*')):
        if path.is_symlink():
            raise ValueError('Linked component refused')
        if path.is_file() and path.name != 'components.json':
            files[path.relative_to(directory).as_posix()] = receipt(path)
    (directory / 'components.json').write_text(json.dumps({'schema': 1, 'files': files}, indent=2) + '\n')
    output.parent.mkdir(parents=True, exist_ok=True)
    # Level 6: a bundle is mostly compressed kernel and modules, where level 9 takes
    # eight times as long for 0.3 % less.
    with tarfile.open(output, 'x:gz', compresslevel=6) as archive:
        archive.add(directory, arcname='components')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    target = parser.add_mutually_exclusive_group()
    target.add_argument('--device', default='j71b')
    target.add_argument('--platform')
    args = parser.parse_args()
    package(args.directory, args.output, args.device, args.platform)

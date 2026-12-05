#!/usr/bin/env python3
"""Build Orchard's one Pongo: black screen, used by every distro and launch; no device access."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
# palera1n's fork at the revision palera1n 3.0.0-beta.4 builds (its .github/workflows/build.yml):
# palera1n uploads its own kernel patcher, ramdisk and overlay into Pongo to boot iPadOS, and
# they fit only its fork. One Pongo then serves both that boot and Linux's (bootm).
# It includes ad8b2d1 ("Fix for Xcode 16.3: don't depend on section order"): with
# Xcode 16.3+ older revisions copy only part of the image to SRAM and never reach USB.
URL = 'https://github.com/palera1n/PongoOS.git'
COMMIT = 'e98323f8a09abd80fc4cbcd74dee023b91a1ec22'
NEWLIB = 'f9ea5054de8fb51dff6f6d3c2e7cdd4aa89744b8'


def run(*args):
    subprocess.run(args, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--kpf-output', type=Path, help="also build the fork's kernel patcher, a Pongo module")
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--work-dir', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists() or args.output.is_symlink():
        parser.error('Choose a new output path')
    if args.kpf_output and (args.kpf_output.exists() or args.kpf_output.is_symlink()):
        parser.error('Choose a new kernel patcher output path')
    source = args.work_dir / 'source'
    patch = HERE / 'pongo.patch'
    if args.resume:
        head = subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip()
        if head != COMMIT:
            raise ValueError('Wrong Pongo revision')
        run('git', '-C', str(source), 'apply', '--reverse', '--check', str(patch))
    else:
        if source.exists():
            parser.error('Source exists; use --resume after checking its identity')
        source.mkdir(parents=True)
        run('git', '-C', str(source), 'init', '-q')
        run('git', '-C', str(source), 'remote', 'add', 'origin', URL)
        run('git', '-C', str(source), 'fetch', '--depth', '1', 'origin', COMMIT)
        run('git', '-C', str(source), 'checkout', '-q', '--detach', 'FETCH_HEAD')
        run('git', '-C', str(source), 'apply', '--check', str(patch))
        run('git', '-C', str(source), 'apply', str(patch))
    run('git', '-C', str(source), 'submodule', 'update', '--init', '--recursive', '--depth', '1')
    if subprocess.check_output(['git', '-C', str(source / 'newlib'), 'rev-parse', 'HEAD'], text=True).strip() != NEWLIB:
        raise ValueError('Wrong pinned newlib revision')
    run('make', '-C', str(source), '-j4', 'PONGO_CFLAGS=-DQUIET_BOOT', 'build/Pongo.bin')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('xb') as target, (source / 'build/Pongo.bin').open('rb') as binary:
        shutil.copyfileobj(binary, target)
    print('Quiet Pongo:', args.output)
    if args.kpf_output:
        # The module palera1n loads into Pongo before it boots iPadOS, from the same source,
        # with pongo.patch's one addition: a ramdisk that is the root itself (rd=md0).
        run('make', '-C', str(source), '-j4', 'build/checkra1n-kpf-pongo')
        args.kpf_output.parent.mkdir(parents=True, exist_ok=True)
        with args.kpf_output.open('xb') as target, (source / 'build/checkra1n-kpf-pongo').open('rb') as binary:
            shutil.copyfileobj(binary, target)
        print('Kernel patcher:', args.kpf_output)


if __name__ == '__main__':main()

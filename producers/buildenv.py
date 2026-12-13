"""Run the same build recipes with Podman locally or directly on native CI.

Recipes address inputs through ORCHARD_* path variables. Native mode provides
real paths; local mode provides the corresponding container mount paths. Native
mode is not a sandbox and is only for trusted, disposable Linux ARM workers.
"""
import argparse
import os
from pathlib import Path
import platform
import subprocess
import tempfile


def native():
    value = os.environ.get('ORCHARD_BUILD_NATIVE', '0')
    if value not in ('0', '1'):
        raise ValueError('ORCHARD_BUILD_NATIVE must be 0 or 1')
    if value == '1':
        if platform.system() != 'Linux' or platform.machine().lower() not in HOST_ARCHES.keys() - {'x86_64', 'amd64'}:
            raise ValueError('Native builds require Linux ARM64 or ARMv7')
        if not os.environ.get('ORCHARD_BUILD_ENV_ID'):
            raise ValueError('Native builds require ORCHARD_BUILD_ENV_ID')
        return True
    return False


# Podman's names for host machines it can build for. armv8l is a 64-bit ARM
# kernel's 32-bit mode (linux32, as in a 32-bit container on GitHub's arm64
# runners): the CPU runs ARMv7 code itself.
HOST_ARCHES = {'x86_64': 'amd64', 'amd64': 'amd64', 'aarch64': 'arm64', 'arm64': 'arm64',
               'armv7l': 'arm', 'armv7': 'arm', 'armhf': 'arm', 'armv8l': 'arm'}


def architecture_arguments(arch):
    # OCI's ARM architecture needs a variant; plain arm can resolve to ARMv5.
    return ['--platform', 'linux/arm/v7'] if arch == 'arm' else (['--arch', arch] if arch else [])


def check_native_architecture(arch):
    if arch is not None and HOST_ARCHES.get(platform.machine().lower()) != arch:
        raise ValueError(f'Native target {arch} differs from host architecture '
                         f'{HOST_ARCHES.get(platform.machine().lower(), platform.machine())}')


def build(image, containerfile, context, arch=None):
    if native():
        check_native_architecture(arch)
        print('Using provisioned native environment: ' + identity(image), flush=True)
    else:
        # Always name the architecture: recipes share base images such as
        # debian:bookworm, and an arm64 recipe re-points that local tag, which
        # a host-architecture build would otherwise silently inherit.
        arch = arch or HOST_ARCHES.get(platform.machine().lower())
        argv = ['podman', 'build', *architecture_arguments(arch)]
        subprocess.run([*argv, '-f', str(containerfile), '-t', image, str(context)], check=True)


def identity(image):
    if native():
        return 'native:' + os.environ['ORCHARD_BUILD_ENV_ID']
    return subprocess.check_output(['podman', 'image', 'inspect', '--format', '{{.Id}}', image], text=True).strip()


def path_variable(target):
    return 'ORCHARD_' + target.strip('/').replace('/', '_').upper()


def translate(value, mounts):
    for source, target, _ in sorted(mounts, key=lambda row: len(row[1]), reverse=True):
        if value == target or value.startswith(target + '/'):
            return str(Path(source).resolve()) + value[len(target):]
    return value


def run(image, command, mounts=(), *, env=None, cwd=None, root=False, network=False, arch=None, memory=None):
    """MEMORY: keep ORCHARD_WORK in memory of this size where a container runs it (e.g. '12g')."""
    if native():
        check_native_architecture(arch)
        with tempfile.TemporaryDirectory(prefix='orchard-recipe-') as temporary:
            work, tmp = Path(temporary) / 'work', Path(temporary) / 'tmp'
            work.mkdir()
            tmp.mkdir()
            paths = {'ORCHARD_WORK': str(work), 'ORCHARD_TMP': str(tmp)}
            paths.update({path_variable(target): str(Path(source).resolve()) for source, target, _ in mounts})
            extra = {key: translate(value, mounts) for key, value in (env or {}).items()}
            subprocess.run([translate(value, mounts) for value in command],
                           cwd=translate(cwd, mounts) if cwd else None,
                           env={**os.environ, **paths, **extra}, check=True)
    else:
        argv = ['podman', 'run', '--rm', '--userns', 'keep-id:uid=0,gid=0' if root else 'keep-id']
        argv += architecture_arguments(arch)
        if not network:
            argv += ['--network', 'none']
        if memory:
            argv += ['--tmpfs', f'/work:size={memory},exec']
        paths = {'ORCHARD_WORK': '/work', 'ORCHARD_TMP': '/tmp'}
        for source, target, readonly in mounts:
            # Shared labels allow concurrent recipe containers to read the same
            # sources on SELinux hosts such as Fedora.
            argv += ['-v', str(Path(source).resolve()) + ':' + target + (':ro,z' if readonly else ':rw,z')]
            paths[path_variable(target)] = target
        for key, value in {**paths, **(env or {})}.items():
            argv += ['-e', key + '=' + value]
        if cwd:
            argv += ['-w', cwd]
        subprocess.run([*argv, image, *command], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    image = actions.add_parser('build')
    image.add_argument('--image', required=True)
    image.add_argument('--file', required=True, type=Path)
    image.add_argument('--context', required=True, type=Path)
    image.add_argument('--arch')
    execute = actions.add_parser('run')
    execute.add_argument('--image', required=True)
    execute.add_argument('--bind', action='append', default=[])
    execute.add_argument('--env', action='append', default=[])
    execute.add_argument('--cwd')
    execute.add_argument('--root', action='store_true')
    execute.add_argument('--network', action='store_true')
    execute.add_argument('--arch')
    execute.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.action == 'build':
        build(args.image, args.file, args.context, arch=args.arch)
    else:
        mounts = []
        for value in args.bind:
            parts = value.split(':')
            if len(parts) not in (2, 3) or (len(parts) == 3 and parts[2] not in ('ro', 'rw')):
                parser.error('Expected --bind SOURCE:TARGET[:ro|rw]')
            mounts.append((parts[0], parts[1], len(parts) == 3 and parts[2] == 'ro'))
        command = args.command[1:] if args.command[:1] == ['--'] else args.command
        if not command:
            parser.error('A recipe command is required')
        run(args.image, command, mounts, env=dict(value.split('=', 1) for value in args.env),
            cwd=args.cwd, root=args.root, network=args.network, arch=args.arch)


if __name__ == '__main__':
    main()

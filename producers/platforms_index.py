#!/usr/bin/env python3
"""What an orchard build offers a distribution: finished platform layers, the install tools, and platforms.toml.

A distribution names an orchard version and takes its kernels, loaders and
install tools from these files, so it publishes only its root. Files are named
relative to wherever platforms.toml was fetched from, because a dev build's tag
isn't known while it is built.

One index per root architecture: platforms.toml for arm64 roots, and next to
it platforms-armv7.toml for 32-bit ones (architecture = "arm": its layers, its
own install tools, and a Cascadia loader per board in place of Pongo and m1n1).
An arm64 distribution reads only platforms.toml and sees nothing new.
"""
import argparse
import gzip
import importlib.util
import io
import json
from pathlib import Path
import shutil
import tarfile
import tempfile
import tomllib

# The repository root, also when this text runs under its old module path.
ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / 'producers/contract.toml').is_file())
try:
    from . import platform          # under its old module path
except ImportError:
    _spec = importlib.util.spec_from_file_location('orchard_producer_platform', ROOT / 'producers/platform_layer.py')
    platform = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(platform)
sha = platform.sha

# What a release ships for installers that read only the release (board-data.tar.gz).
BOARD_DATA = ('devices', 'chips', 'platforms', 'features.toml', 'routes.toml', 'methods.toml')


def board_data_files(root=None):
    """{relative path: Path} of the board data a release ships, sorted; ROOT by default."""
    root = Path(root or ROOT)
    files = {}
    for name in BOARD_DATA:
        path = root / name
        for item in (sorted(p for p in path.rglob('*') if p.is_file()) if path.is_dir() else [path]):
            files[item.relative_to(root).as_posix()] = item
    return files


def toml(document, prefix=()):
    lines = []
    if prefix:
        lines.append('[' + '.'.join(json.dumps(key) for key in prefix) + ']')
    for key, value in document.items():
        if not isinstance(value, dict):
            lines.append(json.dumps(key) + ' = ' + json.dumps(value))
    for key, value in document.items():
        if isinstance(value, dict):
            lines.extend(['', toml(value, prefix + (key,))])
    return '\n'.join(lines) + '\n'


INSTALL_TOOLS = ('orchard-write', 'orchard-install-usb', 'dropbear', 'resize2fs', 'tune2fs')
# Packed where the tools have them: the disk carrier (docs/disk-protocol.md) is newer than the
# published tools a build may take; the Fire TV Stick's eMMC access and boot pieces
# (boot/mediatek/tank) are built for the armv7 tools only.
OPTIONAL_INSTALL_TOOLS = ('orchard-disk-usb', 'orchard-emmc', 'tank-lk-payload.bin', 'tank-microloader.bin')
# The installer system's start script and DHCP setup, and the finishing program the USB
# receiver runs inside the new root with the boot-entries script it calls, packed beside
# the tools so an installer that only has the release can build the add-on; and the hook that
# starts a system from a disk file on the computer (orchard launch --disk).
INSTALL_FILES = ROOT / 'boot/initramfs/install'
INSTALL_DATA = ('run', 'udhcpd.conf', 'install_device.py', 'boot-entries', 'disk-root')
INSTALL_SOURCES = {name: INSTALL_FILES / name for name in INSTALL_DATA}
LOADERS = ('pongo.bin', 'm1n1.bin')
# Listed where the build has them: Pongo's kernel patcher (boot/quiet/README.md), for the tools'
# ramdisk route. A reader that doesn't know a loader's name leaves it out.
OPTIONAL_LOADERS = ('pongo-kpf.bin',)
REPOSITORY = 'OrchardLinux/orchard'
# The index of each root architecture (orchard's kernel ARCH names).
INDEX = {'arm64': 'platforms.toml', 'arm': 'platforms-armv7.toml'}


def receipt(path):
    return {'file': path.name, 'bytes': path.stat().st_size, 'sha256': sha(path)}


def write_install_tools(tools, output):
    """What the installer adds to a kernel's initrd, as a reproducible archive: the static
    programs, then its start script, DHCP setup, finishing program and boot-entries script."""
    files = [(tools / name, 0o755) for name in INSTALL_TOOLS]
    files += [(tools / name, 0o644 if name.endswith('.bin') else 0o755)
              for name in OPTIONAL_INSTALL_TOOLS if (tools / name).is_file()]
    files += [(INSTALL_SOURCES[name], 0o644) for name in INSTALL_DATA]
    with output.open('xb') as raw, gzip.GzipFile(fileobj=raw, mode='wb', filename='', mtime=0) as compressed, \
            tarfile.open(fileobj=compressed, mode='w|', format=tarfile.PAX_FORMAT) as archive:
        for path, mode in files:
            data = path.read_bytes()
            member = tarfile.TarInfo(path.name)
            member.size, member.mode = len(data), mode
            member.uname = member.gname = 'root'
            archive.addfile(member, io.BytesIO(data))


def write_board_data(output, root=None):
    """The board data (hardware.board_data_files) as a reproducible archive, so an installer that
    has only a release knows its boards without a separate catalog."""
    files = board_data_files(root)
    with output.open('xb') as raw, gzip.GzipFile(fileobj=raw, mode='wb', filename='', mtime=0) as compressed, \
            tarfile.open(fileobj=compressed, mode='w|', format=tarfile.PAX_FORMAT) as archive:
        for name, path in files.items():
            data = path.read_bytes()
            member = tarfile.TarInfo(name)
            member.size, member.mode = len(data), 0o644
            member.uname = member.gname = 'root'
            archive.addfile(member, io.BytesIO(data))


def receipts(document):
    """Every file an index names. The 32-bit index keeps its loaders by kind and board."""
    loaders = [entry for value in document['loaders'].values()
               for entry in ([value] if 'sha256' in value else value.values())]
    return [*loaders, document['install_tools'], *([document['board_data']] if 'board_data' in document else []),
            *document['platforms'].values()]


def build(directory, *, kernels, tools, commit, loaders=None):
    """Write the layers of KERNELS ({platform: bundle}), the install tools and platforms.toml into DIRECTORY.

    TOOLS is the directory of static tools. LOADERS ({'pongo': Path, 'm1n1': Path}) are copied
    there; by default they're already in DIRECTORY, where they are published. Those of
    OPTIONAL_LOADERS are listed when they are in DIRECTORY.
    """
    for name, path in (loaders or {}).items():
        shutil.copyfile(path, directory / f'{name}.bin')
    layers = {name: platform.build(name, directory, bundle=bundle, busybox=tools / 'busybox')
              for name, bundle in kernels.items()}
    write_install_tools(tools, directory / 'install-tools.tar.gz')
    write_board_data(directory / 'board-data.tar.gz')
    document = {'schema': 1, 'kind': 'orchard.platforms', 'commit': commit,
                'loaders': {path.stem: receipt(path) for path in (
                    *(directory / name for name in LOADERS),
                    *(directory / name for name in OPTIONAL_LOADERS if (directory / name).is_file()))},
                'install_tools': receipt(directory / 'install-tools.tar.gz'),
                'board_data': receipt(directory / 'board-data.tar.gz'),
                'platforms': layers}
    (directory / 'platforms.toml').write_text(toml(document))
    return document


def build_armv7(directory, *, kernels, tools, commit, loaders):
    """Write the ARMv7 layers of KERNELS ({platform: bundle}), their install tools and platforms-armv7.toml.

    TOOLS is the directory of ARMv7 static tools; LOADERS ({board: loader.bin}) the boards'
    Cascadia loaders, built for each board's addresses (devices/BOARD/cascadia.toml).
    """
    cascadia = {}
    for board, path in sorted(loaders.items()):
        target = directory / f'cascadia-{board}.bin'
        shutil.copyfile(path, target)
        cascadia[board] = receipt(target)
    layers = {name: platform.build(name, directory, bundle=bundle, busybox=tools / 'busybox', root_architecture='arm')
              for name, bundle in kernels.items()}
    write_install_tools(tools, directory / 'install-tools-armv7.tar.gz')
    board_data = directory / 'board-data.tar.gz'
    if not board_data.exists():     # the same bytes as the arm64 index's, when both share DIRECTORY
        write_board_data(board_data)
    document = {'schema': 1, 'kind': 'orchard.platforms', 'architecture': 'arm', 'commit': commit,
                'loaders': {'cascadia': cascadia},
                'install_tools': receipt(directory / 'install-tools-armv7.tar.gz'),
                'board_data': receipt(board_data),
                'platforms': layers}
    (directory / INDEX['arm']).write_text(toml(document))
    return document


def from_inputs(directory, inputs):
    """platforms.toml and its files, from a document of orchard.inputs: this build's own kernels."""
    with tempfile.TemporaryDirectory() as temporary:
        tools = Path(temporary)
        for name, path in inputs['shared']['tools'].items():
            shutil.copyfile(path, tools / name)
        if inputs.get('architecture') == 'arm':
            return build_armv7(directory, kernels={name: Path(row['kernel']) for name, row in inputs['platforms'].items()},
                               tools=tools, commit=(inputs.get('orchard') or {}).get('commit') or 'unknown',
                               loaders={board: Path(path) for row in inputs['platforms'].values()
                                        for board, path in row['loaders'].items()})
        return build(directory, kernels={name: Path(row['kernel']) for name, row in inputs['platforms'].items()},
                     tools=tools, commit=(inputs.get('orchard') or {}).get('commit') or 'unknown',
                     loaders={name: inputs['shared'][name] for name in ('pongo', 'm1n1')})


def fetch(url, path, entry=None):
    """URL into PATH, checked against ENTRY's receipt when given."""
    import time
    from urllib.request import urlopen
    # A download that drops (CI runners lose the network for seconds at a
    # time) is tried again; the receipt still decides.
    for attempt in range(5):
        try:
            with urlopen(url, timeout=60) as response, path.open('wb') as output:
                shutil.copyfileobj(response, output, 1 << 20)
            break
        except OSError:
            path.unlink(missing_ok=True)
            if attempt == 4:
                raise
            time.sleep(5 * (attempt + 1))
    if entry and sha(path) != entry['sha256']:
        raise ValueError(f'{url} differs from its receipt')


def from_release(directory, tag, platforms=None, *, repository=REPOSITORY, architecture='arm64'):
    """An index and its files from a published orchard build, by its immutable tag.

    PLATFORMS keeps only those; the index then records base_url, so orchard.image.publish links
    these files instead of hosting copies. ARCHITECTURE picks the index (INDEX).
    """
    name = INDEX[architecture]
    base = f'https://github.com/{repository}/releases/download/{tag}'
    with tempfile.TemporaryDirectory() as temporary:
        index = Path(temporary) / name
        fetch(base + '/' + name, index)
        document = tomllib.loads(index.read_text())
    if (document.get('schema') != 1 or document.get('kind') != 'orchard.platforms' or
            document.get('architecture', 'arm64') != architecture):
        raise ValueError(f'{tag} has no {name} this orchard reads')
    if platforms:
        missing = sorted(set(platforms) - set(document['platforms']))
        if missing:
            raise ValueError(f'{tag} lacks {", ".join(missing)}')
        document['platforms'] = {name: document['platforms'][name] for name in platforms}
    for entry in receipts(document):
        fetch(base + '/' + entry['file'], directory / entry['file'], entry)
    document['base_url'] = base
    (directory / name).write_text(toml(document))
    return document


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('directory', type=Path, help='everything is written here')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--release', metavar='TAG', help='take it finished from this published orchard build')
    source.add_argument('--inputs', type=Path, help='build it from a document of orchard.inputs')
    source.add_argument('--kernels', type=Path, help='build it from PLATFORM/components/kernel below this directory')
    parser.add_argument('--tools', type=Path, help="with --kernels: orchard's static tools")
    parser.add_argument('--commit', help='with --kernels: the commit they were built from')
    parser.add_argument('--platform', action='append', help='with --release: only this platform; repeat')
    parser.add_argument('--architecture', choices=sorted(INDEX), default='arm64',
                        help='with --release or --kernels: the root architecture whose index to write (default arm64)')
    parser.add_argument('--loader', action='append', default=[], metavar='BOARD=FILE',
                        help="with --kernels --architecture arm: a board's Cascadia loader; repeat")
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    if args.release:
        from_release(args.directory, args.release, args.platform, architecture=args.architecture)
    elif args.inputs:
        from_inputs(args.directory, json.loads(args.inputs.read_text()))
    else:
        if not (args.tools and args.commit):
            parser.error('--kernels needs --tools and --commit')
        kernels = {name: args.kernels / name / 'components/kernel'
                   for name in platform.platforms(architecture=args.architecture)}
        if args.architecture == 'arm64':
            if args.loader:
                parser.error('--loader is for --architecture arm')
            build(args.directory, kernels=kernels, tools=args.tools, commit=args.commit)
        else:
            loaders = dict(value.split('=', 1) for value in args.loader if '=' in value)
            if len(loaders) != len(args.loader) or not loaders:
                parser.error('--architecture arm needs --loader BOARD=FILE for each board with a Cascadia loader')
            build_armv7(args.directory, kernels=kernels, tools=args.tools, commit=args.commit,
                        loaders={board: Path(path) for board, path in loaders.items()})


if __name__ == '__main__':
    main()

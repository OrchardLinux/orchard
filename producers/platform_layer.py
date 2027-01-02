#!/usr/bin/env python3
"""The platform layer: what orchard puts into every installed system of one platform.

`usr/lib/modules/RELEASE/` holds the kernel (`vmlinuz`), orchard's initrd
(`initrd`, see boot/initramfs/root), the DTB of every board of the platform
(`dtb/`) and the modules. The regulatory database, the platform's
redistributable firmware from linux-firmware (`system/linux-firmware`), the hardware defaults
of `system/defaults` (vendor configuration, the sound cards' UCM profiles)
and `usr/lib/orchard/screens.json` (the screens' scale, size, rounded corners
and notches) complete it, and
`usr/lib/orchard/platform.json` says what it is. The installer writes the
layer into a root after the distro's root image, then writes the boot entry
with the layer's `usr/lib/orchard/boot-entries`, which every later kernel
update runs too (docs/boot-contract.md). Root images carry no kernel, so one
serves every platform, and a kernel change needs a new layer, not a new root
image. The layer is distribution-neutral: OrchardLinux/packages installs a
release's layer unchanged as each base's kernel package (pacman, apk), whose
hooks or triggers call boot-entries.

Members are regular files under `usr/` only, owned by root, with fixed
times, so the same inputs give the same archive.
"""
import argparse
import gzip
import hashlib
import importlib.util
import io
import json
import re
import struct
import tomllib
from pathlib import Path
import stat
import subprocess
import sys
import tarfile
import tempfile
import zlib

# The repository root, also when this text runs under its old module path.
ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / 'producers/contract.toml').is_file())


def _sibling(name):
    """The producer NAME beside this one, as a module."""
    spec = importlib.util.spec_from_file_location('orchard_producer_' + name, ROOT / 'producers' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for data in iter(lambda: stream.read(1048576), b''):
            digest.update(data)
    return digest.hexdigest()


def _series(hardware, *args):
    return subprocess.check_output([sys.executable, str(Path(hardware) / 'kernel/series.py'), *args], text=True)


def descriptor(hardware, device):
    """The platform descriptor's kernel table (platforms/<platform>.toml): arch,
    image, dtbs and the repository paths of upstream, series and config."""
    return json.loads(_series(hardware, '--platform', device))


def boards_by_platform(hardware):
    """{platform: {board: dtb}} for every board the hardware describes with a kernel."""
    result = {}
    for path in sorted((Path(hardware) / 'devices').glob('*/device.toml')):
        if path.is_symlink() or path.parent.is_symlink():
            continue
        if 'kernel' not in tomllib.loads(path.read_text()):
            continue    # identity only
        platform, dtb = _series(hardware, '--resolve', path.parent.name).split()
        if dtb != '-':
            result.setdefault(platform, {})[path.parent.name] = dtb
    return result


def _parts(data):
    if data[:4] != b'\x7fELF':
        return None
    if len(data) < 16 or data[5:7] != b'\x01\x01' or data[4] not in (1, 2):
        raise ValueError('Unsupported ELF encoding')
    width = data[4]
    header_size, program_size = (52, 32) if width == 1 else (64, 56)
    if len(data) < header_size:
        raise ValueError('Incomplete ELF header')
    machine = struct.unpack_from('<H', data, 18)[0]
    offset = struct.unpack_from('<I' if width == 1 else '<Q', data, 28 if width == 1 else 32)[0]
    size, count = struct.unpack_from('<HH', data, 42 if width == 1 else 54)
    if count and (size < program_size or offset < header_size or offset + size * count > len(data)):
        raise ValueError('ELF program headers exceed the file')
    segments = []
    for index in range(count):
        position = offset + size * index
        if width == 1:
            kind, file_offset, virtual, _, file_size, _, _, _ = struct.unpack_from('<8I', data, position)
        else:
            kind, _, file_offset, virtual, _, file_size, _, _ = struct.unpack_from('<II6Q', data, position)
        if file_offset + file_size > len(data):
            raise ValueError('ELF segment exceeds the file')
        segments.append((kind, virtual, file_offset, file_size))
    return width, machine, segments


def elf_architecture(data):
    """Return Orchard's architecture for an ARM executable or shared object."""
    parsed = _parts(data)
    if parsed is None:
        raise ValueError('Expected an ELF executable')
    width, machine, _ = parsed
    if width == 2 and machine == 183:
        return 'arm64'
    if width == 1 and machine == 40:
        flags = struct.unpack_from('<I', data, 36)[0]
        if flags >> 24 != 5 or not flags & 0x400 or flags & 0x200:
            raise ValueError('ARM recovery requires EABI5 hard-float executables')
        return 'arm'
    raise ValueError('Unsupported recovery ELF architecture')


def module_files(modules_dir: Path):
    """(kernel release, {path: (data, mode)}) for the one staged module tree."""
    releases = [p for p in modules_dir.iterdir() if p.is_dir() and not p.is_symlink()]
    if len(releases) != 1:
        raise ValueError('Expected one kernel module release')
    release = releases[0].name
    if (modules_dir.parent.parent / 'kernel.release').read_text().strip() != release:
        raise ValueError('Kernel module release differs')
    result = {}
    for path in sorted(releases[0].rglob('*')):
        if path.is_symlink():
            raise ValueError('Public module tree contains a symlink')
        if path.is_file():
            result['usr/lib/modules/' + release + '/' + path.relative_to(releases[0]).as_posix()] = (path.read_bytes(), 0o644)
    return release, result


def regulatory_files():
    """The public wireless regulatory database, checked against its pinned source.

    cfg80211 needs the database AND its upstream detached signature before
    Wi-Fi probing, in recovery and installed systems alike. This is not
    private device firmware.
    """
    regulatory = ROOT / 'system/regulatory'
    source = json.loads((regulatory / 'source.json').read_text())
    result = {}
    for name, target in (('regulatory.db', 'usr/lib/firmware/regulatory.db'),
                         ('regulatory.db.p7s', 'usr/lib/firmware/regulatory.db.p7s'),
                         ('LICENSE', 'usr/share/licenses/orchard-regdb/LICENSE')):
        data = (regulatory / name).read_bytes()
        if len(data) != source['files'][name]['bytes'] or hashlib.sha256(data).hexdigest() != source['files'][name]['sha256']:
            raise ValueError('Public regulatory data differs from pinned source: ' + name)
        result[target] = (data, 0o644)
    result['usr/share/licenses/orchard-regdb/source.json'] = ((regulatory / 'source.json').read_bytes(), 0o644)
    return result


FIRMWARE_NAME = re.compile(r'[A-Za-z0-9_+-][A-Za-z0-9_.,+-]*(/[A-Za-z0-9_+-][A-Za-z0-9_.,+-]*)*')


def linux_firmware_files(hardware, platform):
    """PLATFORM's redistributable firmware from linux-firmware, checked against its pinned source.

    platforms/PLATFORM.toml names it in [firmware] public, by the name the kernel requests
    under /usr/lib/firmware; system/linux-firmware/source.json maps each name to a file of
    the pinned linux-firmware commit (a WHENCE `Link:` becomes the file under the linked
    name: the layer holds regular files only) and to the licences it needs, which go with
    it under /usr/share/licenses/orchard-linux-firmware, beside the WHENCE lines that name
    them. Per-device firmware that can't be redistributed comes from a firmware recipe.
    """
    hardware = Path(hardware or ROOT)
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]*', platform):
        raise ValueError('Invalid platform name')
    settings = tomllib.loads((hardware / 'platforms' / (platform + '.toml')).read_text())
    names = settings.get('firmware', {}).get('public', [])
    if (not isinstance(names, list) or len(names) != len(set(names)) or
            any(not isinstance(name, str) or not FIRMWARE_NAME.fullmatch(name) for name in names)):
        raise ValueError(f'platforms/{platform}.toml: firmware.public must be distinct paths below /usr/lib/firmware')
    if not names:
        return {}
    source_dir = hardware / 'system/linux-firmware'
    source = json.loads((source_dir / 'source.json').read_text())

    def pinned(name):
        pin = source['files'].get(name)
        data = (source_dir / name).read_bytes() if pin else b''
        if not pin or len(data) != pin['bytes'] or hashlib.sha256(data).hexdigest() != pin['sha256']:
            raise ValueError('Public linux-firmware file differs from pinned source: ' + name)
        return data

    licences = 'usr/share/licenses/orchard-linux-firmware/'
    result = {}
    for name in names:
        entry = source['firmware'].get(name)
        if entry is None:
            raise ValueError(f'platforms/{platform}.toml: {name} is not in system/linux-firmware/source.json')
        result['usr/lib/firmware/' + name] = (pinned(entry['file']), 0o644)
        for licence in entry['licences']:
            result[licences + Path(licence).name] = (pinned(licence), 0o644)
    result[licences + 'WHENCE'] = (pinned('WHENCE'), 0o644)
    result[licences + 'source.json'] = ((source_dir / 'source.json').read_bytes(), 0o644)
    return result


def checksums(files):
    """A SHA256SUMS listing of FILES, by absolute path."""
    return ''.join(hashlib.sha256(data).hexdigest() + '  /' + name + '\n'
                   for name, (data, _) in sorted(files.items())).encode()


SCHEMA = 1
# What the initrd loads before it looks for the root, in order. Everything
# else storage needs is built in; modprobe adds dependencies from modules.dep.
# nvme is PCIe storage; nvme-apple is the Apple ANS2 controller of the A11
# (d221). A platform may lack either one, but not both.
STORAGE_MODULES = ('nvme', 'nvme-apple')
# The USB gadget the initrd and the install add-on set up (configfs, NCM and
# ACM). The arm64 kernels build it in; where a kernel has it as modules, the
# initrd carries them and loads them first, and a missing one costs USB only.
USB_MODULES = ('libcomposite', 'usb_f_ncm', 'usb_f_acm')
# Where system/defaults may put files: vendor configuration under /usr/lib,
# the boards' ALSA UCM profiles where alsa-lib looks for them, and WirePlumber
# fragments where WirePlumber looks for them (it reads none under /usr/lib).
DEFAULTS_UNDER = ('usr/lib/', 'usr/share/alsa/ucm2/', 'usr/share/wireplumber/',
                  # orchard's own commands, on every system's PATH (docs/keyboards.md).
                  'usr/bin/orchard-')


def emmc_boot_dtbs(hardware, board_dtbs):
    """{board: dtb} of the boards of BOARD_DTBS whose install writes their whole eMMC and starts
    them there with a device tree of their own (devices/<board>/emmc.toml, [boot] dtb: behind
    the maker's secure world, docs/bring-up/tank.md)."""
    result = {}
    for board in sorted(board_dtbs):
        path = Path(hardware) / 'devices' / board / 'emmc.toml'
        if path.is_file() and not path.is_symlink():
            dtb = tomllib.loads(path.read_text()).get('boot', {}).get('dtb')
            if not isinstance(dtb, str) or not re.fullmatch(r'[A-Za-z0-9._,+-]+', dtb) or dtb.endswith('.dtb'):
                raise ValueError(f'{path}: [boot] dtb must name a device tree, without .dtb')
            result[board] = dtb
    return result


def boot_image_boards(hardware, board_dtbs):
    """The boards of BOARD_DTBS whose installed system starts from U-Boot's boot image, which
    android-boot makes on the device (devices/<board>/install.toml, loader u-boot)."""
    result = []
    for board in sorted(board_dtbs):
        path = Path(hardware) / 'devices' / board / 'install.toml'
        if path.is_file() and not path.is_symlink() and tomllib.loads(path.read_text()).get('loader') == 'u-boot':
            result.append(board)
    return result


def boards(platform, hardware=None):
    """{board: dtb} for every board of PLATFORM that the hardware describes."""
    known = boards_by_platform(hardware or ROOT)
    if platform not in known:
        raise ValueError(f'Unknown platform {platform}; known: {", ".join(sorted(known))}')
    return known[platform]


ROOT_ARCH = 'arm64'  # distributions build one arm64 root for every platform


def platforms(hardware=None, architecture=ROOT_ARCH):
    """Every platform with at least one described board whose kernel runs the
    shared arm64 root, sorted. A platform of another architecture (apple-armv7)
    has no platform layer until a root of its architecture exists."""
    hardware = hardware or ROOT
    return sorted(platform for platform, boards in boards_by_platform(hardware).items()
                  if architecture is None or descriptor(hardware, sorted(boards)[0])['arch'] == architecture)


def kernel(platform, *, hardware=None, cache=None):
    """The staged kernel bundle of PLATFORM. This script takes it as given; a
    build tool that can make or fetch one stands in here."""
    raise ValueError(f'Give the staged kernel bundle of {platform} (--kernel-dir)')


def tools(hardware=None, cache=None, platform='apple-16k'):
    """orchard's static BusyBox. This script takes it as given."""
    raise ValueError("Give orchard's static BusyBox (--busybox)")


def initrd(modules, release, busybox, *, hardware=None, storage_modules=STORAGE_MODULES):
    """orchard's initrd for installed systems: BusyBox, the storage modules and their dependencies.

    MODULES is {path: (data, mode)} as module_files gives it.
    """
    hardware = Path(hardware or ROOT)
    base = f'usr/lib/modules/{release}/'
    depends = {}
    for line in modules[base + 'modules.dep'][0].decode().splitlines():
        name, _, needs = line.partition(':')
        depends[name] = needs.split()
    by_name = {Path(name).name.split('.ko')[0].replace('_', '-'): name for name in depends}
    loaded = [name for name in storage_modules if name.replace('_', '-') in by_name]
    if storage_modules and not loaded:
        raise ValueError(f'Kernel bundle has no storage module: {", ".join(storage_modules)}')
    usb = [name for name in USB_MODULES if name.replace('_', '-') in by_name]
    wanted, pending = [], [by_name[name.replace('_', '-')] for name in loaded + usb]
    while pending:
        name = pending.pop()
        if name not in wanted:
            wanted.append(name)
            pending.extend(depends[name])
    directory = stat.S_IFDIR | 0o755
    entries = {name: (directory, b'') for name in ('bin', 'dev', 'proc', 'sys', 'etc', 'etc/orchard', 'newroot',
                                                    'lib', 'lib/modules', 'lib/modules/' + release)}
    entries['init'] = (stat.S_IFREG | 0o755, (hardware / 'boot/initramfs/root/init').read_bytes())
    entries['etc/orchard/failure-qr'] = (stat.S_IFREG | 0o644, (hardware / 'boot/initramfs/root/failure-qr').read_bytes())
    entries['etc/orchard/usb-identity'] = (stat.S_IFREG | 0o644, (hardware / 'boot/session/usb-identity').read_bytes())
    entries['bin/busybox'] = (stat.S_IFREG | 0o755, Path(busybox).read_bytes())
    entries['etc/orchard/modules'] = (stat.S_IFREG | 0o644, ('\n'.join(loaded) + '\n').encode())
    if usb:
        entries['etc/orchard/usb-modules'] = (stat.S_IFREG | 0o644, ('\n'.join(usb) + '\n').encode())
    dependency_lines = []
    for name in sorted(wanted):
        target = f'lib/modules/{release}/{name}'
        for parent in reversed(Path(target).parents[:-4]):
            entries.setdefault(parent.as_posix(), (directory, b''))
        entries[target] = (stat.S_IFREG | 0o644, modules[base + name][0])
        dependency_lines.append(f'{name}: {" ".join(depends[name])}'.rstrip(' '))
    entries[f'lib/modules/{release}/modules.dep'] = (stat.S_IFREG | 0o644, ('\n'.join(dependency_lines) + '\n').encode())
    write_initramfs = _sibling('initramfs').write
    with tempfile.TemporaryDirectory() as temporary:
        output = Path(temporary) / 'initrd'
        write_initramfs(entries, output)
        return output.read_bytes()


def storage_modules(hardware, platform):
    """The platform's early-root modules; an empty list denotes built-in storage."""
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]*', platform):
        raise ValueError('Invalid platform name')
    settings = tomllib.loads((Path(hardware) / 'platforms' / (platform + '.toml')).read_text())
    modules = settings.get('root', {}).get('storage_modules', list(STORAGE_MODULES))
    if (not isinstance(modules, list) or
            any(not isinstance(name, str) or not re.fullmatch(r'[a-zA-Z0-9_+-]+', name) for name in modules) or
            len(modules) != len(set(modules))):
        raise ValueError('Platform root.storage_modules must be distinct kernel module names')
    return tuple(modules)


def outline_notch(outline, width, height):
    """{'left', 'right', 'bottom'} of the notch in Apple's OUTLINE (an SVG path in physical pixels
    of the panel held upright, y down), or None for a screen without one. The top edge of a
    notched mask is two straight runs, one either side of the notch: the notch spans from the
    inner end of the left run to the inner end of the right run, down to the lowest point of
    the outline between them in the top half, each to the nearest whole pixel."""
    numbers = r'[-+]?(?:\d+\.?\d*|\.\d+)'
    current, runs, points = None, [], []
    for command, operands in re.findall(r'([MLCZ])([^MLCZ]*)', outline):
        values = [float(value) for value in re.findall(numbers, operands)]
        pairs = list(zip(values[0::2], values[1::2]))
        if command == 'L' and current is not None:
            for point in pairs:
                if current[1] <= 0.5 and point[1] <= 0.5:
                    runs.append(sorted((current[0], point[0])))
                current = point
        elif pairs:
            current = pairs[-1]
        points += pairs
    middle = width / 2
    if not runs or any(start < middle < end for start, end in runs):
        return None
    left = [end for start, end in runs if end <= middle]
    right = [start for start, end in runs if start >= middle]
    if not left or not right:
        return None
    left, right = max(left), min(right)
    bottom = max((y for x, y in points if left <= x <= right and y < height / 2), default=0)
    if bottom <= 0.5:
        return None
    return {'left': round(left), 'right': round(right), 'bottom': round(bottom)}


def screens(hardware, board_dtbs):
    """usr/lib/orchard/screens.json: the screen of every board of the platform that Apple's
    data describes (devices/<board>/screen.json, from tools/catalog/generate screens), under
    its device tree compatible, for any distribution's desktop and the boot entries' console
    font: its scale, the panel's pixels and real pixels per point where Apple gives them,
    and its rounded corners and notch. An entry without corner_radius or outline is a plain
    rectangle. Every board with a screen has one; the Apple TVs have none."""
    entries = []
    for board in sorted(board_dtbs):
        path = Path(hardware) / 'devices' / board / 'screen.json'
        if not path.is_file():
            continue
        screen = json.loads(path.read_text())
        described = tomllib.loads((path.parent / 'device.toml').read_text())
        for compatible in described['device'].get('dt_compatible', []):
            entry = {'compatible': compatible, 'scale': screen['scale']}
            entry.update({key: screen[key] for key in ('artwork_scale', 'pixels_per_point', 'corner_radius', 'width', 'height', 'outline') if key in screen})
            notch = outline_notch(screen['outline'], screen['width'], screen['height']) if 'outline' in screen else None
            if notch:
                entry['notch'] = notch
            entries.append(entry)
    document = {'schema': 1,
                'units': 'scale and pixels_per_point: physical pixels per point; '
                         'corner_radius: points (times scale for physical pixels); width, height, '
                         'outline and notch: physical pixels of the panel held upright, y down',
                'screens': sorted(entries, key=lambda entry: entry['compatible'])}
    return (json.dumps(document, indent=1) + '\n').encode()


def _block(text, start):
    """The text between the brace at or after START and its matching brace."""
    opening = text.index('{', start)
    depth = 0
    for index in range(opening, len(text)):
        depth += {'{': 1, '}': -1}.get(text[index], 0)
        if depth == 0:
            return text[opening + 1:index]
    raise ValueError('Unbalanced braces in a UCM profile')


# The software volume orchard gives speakers that have no hardware one (docs/buttons.md): the
# control of a softvol PCM in the speaker card's ALSA default device, with alsa-lib's own
# softvol settings (orchard-buttons.c creates the control the same way).
SOFTWARE_VOLUME = 'Speaker Software Playback Volume'
SOFTWARE_VOLUME_MAX = 255
# alsa-lib's card names are the kernel's short names, at most 31 characters.
CARD_NAME_MAX = 31


def speakers(system):
    """The playback volume of every speaker card, as (driver, card long name, control, highest
    value, PCM device or None) rows, from SYSTEM (orchard's system/): the UCM profiles of its
    defaults, and speakers.toml for the cards that no profile describes. A speaker
    device's hardware volume is its "Master Playback Volume" where it sets one, else its other
    "... Playback Volume" controls, at the value the profile sets; amplifier gains ("Left
    Speaker Volume") are no volume. A card whose speakers have none gets the software volume
    (SOFTWARE_VOLUME, 0 dB at its highest value) on the device its profile plays them on."""
    ucm = Path(system) / 'defaults/usr/share/alsa/ucm2'
    rows = set()
    for card in sorted((ucm / 'conf.d').glob('*/*.conf')):
        driver, longname = card.parent.name, card.stem
        hardware, devices = set(), set()
        for reference in re.findall(r'File\s+"(/[^"]+)"', card.read_text()):
            profile = (ucm / reference.lstrip('/')).read_text()
            for device in re.finditer(r'SectionDevice\."(Speaker[^"]*)"', profile):
                body = _block(profile, device.end())
                enable = re.search(r'EnableSequence\s*\[(.*?)\]', body, re.S)
                controls = re.findall(r"cset\s+\"name='([^']*Playback Volume)'\s+(\d+)\"", enable.group(1) if enable else '')
                master = [(name, value) for name, value in controls if name == 'Master Playback Volume']
                hardware.update((name, int(value)) for name, value in master or controls)
                # A device split off by a UCM macro names no PCM of its own; its plain twin does.
                devices.update(int(number) for number in re.findall(r'PlaybackPCM\s+"hw:\$\{CardId\},(\d+)"', body))
        rows.update((driver, longname, name, value, None) for name, value in hardware)
        if devices and not hardware:
            if len(devices) != 1:
                raise ValueError(f'{card.name}: the speakers play on several PCMs {sorted(devices)}')
            if len(longname) > CARD_NAME_MAX:
                raise ValueError(f'{card.name}: alsa-lib knows the card by its short name, at most '
                                 f'{CARD_NAME_MAX} characters')
            rows.add((driver, longname, SOFTWARE_VOLUME, SOFTWARE_VOLUME_MAX, devices.pop()))
    profiled = {(row[0], row[1]) for row in rows}
    for card in tomllib.loads((Path(system) / 'speakers.toml').read_text())['card']:
        driver, longname = card['driver'], card['name']
        if (driver, longname) in profiled:
            raise ValueError(f'speakers.toml: {longname} has a UCM profile, which says its volume')
        if ('volume' in card) == ('pcm' in card):
            raise ValueError(f'speakers.toml: {longname} needs either volume or pcm')
        if 'pcm' in card:
            if len(longname) > CARD_NAME_MAX:
                raise ValueError(f'speakers.toml: {longname}: alsa-lib knows the card by its short name, '
                                 f'at most {CARD_NAME_MAX} characters')
            rows.add((driver, longname, SOFTWARE_VOLUME, SOFTWARE_VOLUME_MAX, int(card['pcm'])))
        else:
            rows.update((driver, longname, name, int(value), None) for name, value in card['volume'].items())
    return sorted(rows)


def speaker_volume(system):
    """usr/lib/orchard/speaker-volume: every speaker card's playback volume control
    (speakers()), for orchard-buttons. One line per control: the card's driver and long name
    (the conf.d path alsa-lib finds the profile by), the control and its highest value, the
    most the volume keys give the speakers, and "software" for the software volume, which
    orchard-buttons creates where nothing has played yet."""
    head = ('# The speakers\' playback volume (producers/platform_layer.py, from the UCM profiles\n'
            '# and system/speakers.toml):\n'
            '# driver, card long name, control, highest value, "software" for a softvol control;\n'
            '# tab-separated.\n')
    lines = [f'{driver}\t{longname}\t{name}\t{value}' + ('\tsoftware' if device is not None else '') + '\n'
             for driver, longname, name, value, device in speakers(system)]
    return (head + ''.join(lines)).encode()


def software_volume_cards(system):
    """{usr/share/alsa/cards/DRIVER.conf: text}: the software volume in the ALSA default device
    of every speaker card without a hardware one (speakers()). alsa-lib reads DRIVER.conf for
    each card of the driver (alsa.conf's load_for_all_cards) and opens a card's "default" as
    the file's DRIVER.pcm.default: here plug, then softvol, then the speakers' PCM. A card of
    the driver not named here keeps alsa-lib's own default (plughw). A sound server is not
    affected: PipeWire opens the speakers through the UCM profile, past this device, and the
    default it installs for plain ALSA programs (pipewire-alsa) replaces alsa-lib's."""
    cards = {}
    for driver, longname, name, _value, device in speakers(system):
        if device is not None:
            cards.setdefault(driver, []).append((longname, device))
    result = {}
    for driver, entries in sorted(cards.items()):
        text = [
            f'# The software volume of the {driver} speaker cards (docs/buttons.md), written by\n',
            '# producers/platform_layer.py from orchard\'s UCM profiles and system/speakers.toml:\n',
            '# their speakers have no hardware volume, so a card\'s default device plays through\n',
            '# a softvol control',
            f' ("{SOFTWARE_VOLUME}"), which the volume keys step on a console.\n',
            '# PipeWire plays past it (UCM opens the speakers directly), and its own default\n',
            '# device (pipewire-alsa) replaces this one, so under PipeWire its volume is in charge.\n',
            '\n',
            f'{driver}.pcm.!default {{\n',
            '\t@args [ CARD ]\n',
            '\t@args.CARD {\n\t\ttype string\n\t}\n',
            '\ttype empty\n',
            '\tslave.pcm {\n',
            '\t\t@func refer\n',
            '\t\tname {\n',
            '\t\t\t@func concat\n',
            '\t\t\tstrings [\n',
            f'\t\t\t\t"cards.{driver}.orchard_speakers."\n',
            '\t\t\t\t{\n\t\t\t\t\t@func card_name\n\t\t\t\t\tcard $CARD\n\t\t\t\t}\n',
            '\t\t\t\t":CARD=" $CARD\n',
            '\t\t\t]\n',
            '\t\t}\n',
            '\t\t# Any other card of the driver: alsa-lib\'s own default.\n',
            '\t\tdefault {\n\t\t\ttype plug\n\t\t\tslave.pcm {\n\t\t\t\ttype hw\n\t\t\t\tcard $CARD\n\t\t\t}\n\t\t}\n',
            '\t}\n',
            '}\n',
        ]
        for longname, device in sorted(entries):
            text += [
                '\n',
                f'{driver}.orchard_speakers."{longname}" {{\n',
                '\t@args [ CARD ]\n',
                '\t@args.CARD {\n\t\ttype string\n\t}\n',
                '\ttype plug\n',
                '\tslave.pcm {\n',
                '\t\ttype softvol\n',
                f'\t\tslave.pcm {{\n\t\t\ttype hw\n\t\t\tcard $CARD\n\t\t\tdevice {device}\n\t\t}}\n',
                f'\t\tcontrol {{\n\t\t\tname "{SOFTWARE_VOLUME}"\n\t\t\tcard $CARD\n\t\t\tcount 2\n\t\t}}\n',
                '\t\tmin_dB -51.0\n',
                '\t\tmax_dB 0.0\n',
                f'\t\tresolution {SOFTWARE_VOLUME_MAX + 1}\n',
                '\t}\n',
                '}\n',
            ]
        result[f'usr/share/alsa/cards/{driver}.conf'] = ''.join(text).encode()
    return result


def stored_m1n1_dtbs(hardware, board_dtbs):
    """The DTB names of the boards that keep m1n1 with their boot files: every Apple chip's."""
    chips = {chip['cpid'] for chip in map(tomllib.loads, (path.read_text() for path in (hardware / 'chips').glob('*.toml')))
             if chip.get('image_format') in ('im4p', 'img3')}
    result = set()
    for board, dtb in board_dtbs.items():
        match = tomllib.loads((hardware / 'devices' / board / 'device.toml').read_text()).get('match', {})
        if match.get('dfu', {}).get('chip') in chips:
            result.add(dtb + '.dtb')
    return sorted(result)


def stored_m1n1(macho, stub):
    """m1n1 for the boot files: in Apple's `complzss` form with the monitor stub behind it,
    one file for every 64-bit chip. autoboot=1 makes m1n1 start the installed system by itself.

    Literals only, no match search: an eighth larger than m1n1, and nothing to get wrong."""
    for name, data in (('m1n1-idevice.macho', macho), ('monitor-stub.macho', stub)):
        if data[:4] != b'\xcf\xfa\xed\xfe':
            raise ValueError(f'{name} is not a 64-bit Mach-O')
    kernel = macho + b'autoboot=1\n' + bytes(4)
    body = b''.join(b'\xff' + kernel[i:i + 8] for i in range(0, len(kernel), 8))
    head = b'complzss' + struct.pack('>4I', zlib.adler32(kernel), len(kernel), len(body), 1)
    return head.ljust(0x180, b'\0') + body + stub


def stored_m1n1_32(macho):
    """The 32-bit m1n1 for the boot files: the Mach-O, with autoboot=1 behind it.

    What loads it goes by its segments, and m1n1 looks for the variable behind its own memory: the
    empty last segment, __LAST, gets the payload, a whole page, as tools packs one
    (orchard_formats::m1n1, behind_arm)."""
    if macho[:4] != b'\xce\xfa\xed\xfe':
        raise ValueError('m1n1-armv7.macho is not a 32-bit Mach-O')
    payload = b'autoboot=1\n'.ljust(0x1000, b'\0')
    at = 28
    for _ in range(struct.unpack_from('<I', macho, 16)[0]):
        command, size = struct.unpack_from('<2I', macho, at)
        if command == 1 and macho[at + 8:at + 24].rstrip(b'\0') == b'__LAST':
            break
        at += size
    else:
        raise ValueError('m1n1-armv7.macho has no __LAST segment for a payload')
    _, memory, start, length = struct.unpack_from('<4I', macho, at + 24)
    if (memory, start, length) != (0, len(macho), 0):
        raise ValueError("m1n1-armv7.macho's __LAST segment is not the empty end of the file")
    image = bytearray(macho + payload)
    struct.pack_into('<I', image, at + 28, len(payload))
    struct.pack_into('<I', image, at + 36, len(payload))
    return bytes(image)


def files(bundle, platform, board_dtbs, *, busybox, hardware=None, buttons=None, keyboard=None,
          smart_connector=None, m1n1=None):
    """(kernel release, {path: (data, mode)}) of PLATFORM's layer from a staged kernel BUNDLE.

    BUTTONS is orchard's static orchard-buttons (docs/buttons.md) of the platform's architecture;
    without it the layer has no button service, as from tools published before it. KEYBOARD is
    orchard's static buffyboard, the console's touch keyboard (docs/keyboards.md), and
    SMART_CONNECTOR orchard-smart-connector, the Smart Connector's keyboard cases
    (docs/keyboards.md), the same way. M1N1 is the directory of an m1n1 build (boot/m1n1/build): its
    m1n1 goes in for the boot partition (docs/boot-contract.md, m1n1 on the boot partition)."""
    hardware = Path(hardware or ROOT)
    described = descriptor(hardware, sorted(board_dtbs)[0])
    bundle = Path(bundle)
    release, result = module_files(bundle / 'lib/modules')
    base = f'usr/lib/modules/{release}/'
    result[base + 'vmlinuz'] = ((bundle / described['image']).read_bytes(), 0o644)
    modules_to_load = storage_modules(hardware, platform)
    result[base + 'initrd'] = (initrd(result, release, busybox, hardware=hardware,
                                     storage_modules=modules_to_load), 0o644)
    for dtb in sorted(set(board_dtbs.values())):
        path = bundle / 'dtbs' / (dtb + '.dtb')
        if path.is_symlink() or not path.is_file():
            raise ValueError(f'Kernel bundle lacks {path.name}')
        result[base + 'dtb/' + path.name] = (path.read_bytes(), 0o644)
    # A board installed onto its whole eMMC: its installed boot's device tree, and the program
    # that makes its boot image again on every kernel change (boot-entries runs it where the
    # install asked for it). That tree comes with the kernel that has it (OrchardLinux/linux);
    # a layer of a kernel without it has none, and the install stops before writing anything.
    emmc = emmc_boot_dtbs(hardware, board_dtbs)
    for dtb in sorted(set(emmc.values())):
        path = bundle / 'dtbs' / (dtb + '.dtb')
        if path.is_file() and not path.is_symlink():
            result[base + 'dtb/' + path.name] = (path.read_bytes(), 0o644)
    if emmc or boot_image_boards(hardware, board_dtbs):
        result['usr/lib/orchard/android-boot'] = (
            (hardware / 'boot/initramfs/install/android-boot').read_bytes(), 0o755)
    result.update(regulatory_files())
    for name, entry in linux_firmware_files(hardware, platform).items():
        if name in result:
            raise ValueError(f'Public linux-firmware file collides with another layer file: {name}')
        result[name] = entry
    defaults = hardware / 'system/defaults'
    for path in sorted(defaults.rglob('*')):
        if path.is_symlink():
            raise ValueError(f'System defaults must not contain links: {path}')
        if path.is_file():
            name = path.relative_to(defaults).as_posix()
            if not name.startswith(DEFAULTS_UNDER):
                raise ValueError(f'System defaults belong under /usr/lib, /usr/share/alsa/ucm2 or '
                                 f'/usr/share/wireplumber: {name}')
            result[name] = (path.read_bytes(), 0o755 if path.stat().st_mode & 0o111 else 0o644)
    result['usr/lib/orchard/screens.json'] = (screens(hardware, board_dtbs), 0o644)
    result['usr/lib/orchard/speaker-volume'] = (speaker_volume(hardware / 'system'), 0o644)
    for name, data in software_volume_cards(hardware / 'system').items():
        result[name] = (data, 0o644)
    if buttons is not None:
        data = Path(buttons).read_bytes()
        if elf_architecture(data) != described['arch']:
            raise ValueError(f'orchard-buttons is not of the {described["arch"]} platform {platform}')
        result['usr/lib/orchard/orchard-buttons'] = (data, 0o755)
    if keyboard is not None:
        data = Path(keyboard).read_bytes()
        if elf_architecture(data) != described['arch']:
            raise ValueError(f'buffyboard is not of the {described["arch"]} platform {platform}')
        result['usr/lib/orchard/buffyboard'] = (data, 0o755)
    if smart_connector is not None:
        data = Path(smart_connector).read_bytes()
        if elf_architecture(data) != described['arch']:
            raise ValueError(f'orchard-smart-connector is not of the {described["arch"]} platform {platform}')
        result['usr/lib/orchard/orchard-smart-connector'] = (data, 0o755)
    dtbs = stored_m1n1_dtbs(hardware, board_dtbs)
    if m1n1 is not None and dtbs:
        m1n1 = Path(m1n1)
        time = (m1n1 / 'm1n1.time').read_text().strip()
        if not re.fullmatch(r'[1-9][0-9]{8,10}', time):
            raise ValueError(f'm1n1.time is not a time in seconds: {time!r}')
        if described['arch'] == 'arm':
            stored = stored_m1n1_32((m1n1 / 'm1n1-armv7.macho').read_bytes())
        else:
            stored = stored_m1n1((m1n1 / 'm1n1-idevice.macho').read_bytes(), (m1n1 / 'monitor-stub.macho').read_bytes())
        result['usr/lib/orchard/m1n1/BOOT.BIN'] = (stored, 0o644)
        result['usr/lib/orchard/m1n1/time'] = (f'{time}\n'.encode(), 0o644)
        result['usr/lib/orchard/m1n1/devicetrees'] = (''.join(f'{dtb}\n' for dtb in dtbs).encode(), 0o644)
    # One implementation of the entries, for the installer and every later kernel update.
    result['usr/lib/orchard/boot-entries'] = ((hardware / 'boot/initramfs/install/boot-entries').read_bytes(), 0o755)
    description = {'schema': SCHEMA, 'platform': platform, 'kernel_release': release,
                   'boards': dict(sorted(board_dtbs.items()))}
    if described['arch'] != ROOT_ARCH:
        # arm64 layers stay as they were; another architecture says what it is.
        description.update(architecture=described['arch'], image=described['image'])
    result['usr/lib/orchard/platform.json'] = ((json.dumps(description, indent=2) + '\n').encode(), 0o644)
    result['usr/lib/orchard/platform.SHA256SUMS'] = (checksums(result), 0o644)
    return release, result


def write(layer, output):
    """Write LAYER's files to OUTPUT (a new .tar.gz); returns (expanded bytes, members)."""
    expanded = 0
    # Level 6: level 9 takes eight times as long on a kernel and its modules for 0.3 % less.
    with Path(output).open('xb') as raw, \
            gzip.GzipFile(fileobj=raw, mode='wb', compresslevel=6, filename='', mtime=0) as compressed, \
            tarfile.open(fileobj=compressed, mode='w|', format=tarfile.PAX_FORMAT) as archive:
        for name, (data, mode) in sorted(layer.items()):
            member = tarfile.TarInfo(name)
            member.size, member.mode, member.mtime = len(data), mode, 0
            member.uname = member.gname = 'root'
            archive.addfile(member, io.BytesIO(data))
            expanded += len(data)
    return expanded, len(layer)


def build(platform, output_directory, *, hardware=None, cache=None, bundle=None, busybox=None,
          root_architecture=None, buttons=None, keyboard=None, smart_connector=None, m1n1=None):
    """PLATFORM's layer as OUTPUT_DIRECTORY/platform-PLATFORM.tar.gz, plus its receipt.

    BUNDLE is a staged kernel bundle and BUSYBOX orchard's static BusyBox;
    without them they are built or reused from the cache. BUTTONS is
    orchard-buttons, KEYBOARD buffyboard and SMART_CONNECTOR orchard-smart-connector,
    by default those beside BUSYBOX in its tools directory where they are there. M1N1 is
    the directory of an m1n1 build, by default a build's `quiet` beside that tools directory;
    without one the layer has no m1n1 and leaves the boot partition's as it is.
    """
    board_dtbs = boards(platform, hardware)
    if root_architecture is not None:
        architecture = descriptor(hardware or ROOT, sorted(board_dtbs)[0])['arch']
        if architecture != root_architecture:
            raise ValueError(f'Platform {platform} architecture {architecture} differs from root {root_architecture}')
    bundle = Path(bundle) if bundle is not None else kernel(platform, hardware=hardware, cache=cache)
    busybox = Path(busybox) if busybox is not None else tools(hardware, cache, platform)
    if root_architecture is not None:
        if elf_architecture(busybox.read_bytes()) != root_architecture:
            raise ValueError('Platform initrd BusyBox differs from the root architecture')
    if buttons is None and (busybox.parent / 'orchard-buttons').is_file():
        buttons = busybox.parent / 'orchard-buttons'
    if keyboard is None and (busybox.parent / 'buffyboard').is_file():
        keyboard = busybox.parent / 'buffyboard'
    if smart_connector is None and (busybox.parent / 'orchard-smart-connector').is_file():
        smart_connector = busybox.parent / 'orchard-smart-connector'
    if m1n1 is None and (busybox.parent.parent / 'quiet/m1n1.time').is_file():
        m1n1 = busybox.parent.parent / 'quiet'
    release, layer = files(bundle, platform, board_dtbs, busybox=busybox, hardware=hardware, buttons=buttons,
                           keyboard=keyboard, smart_connector=smart_connector, m1n1=m1n1)
    output = Path(output_directory) / f'platform-{platform}.tar.gz'
    expanded, members = write(layer, output)
    receipt = {'file': output.name, 'bytes': output.stat().st_size, 'sha256': sha(output),
               'compression': 'gzip', 'expanded_bytes': expanded, 'members': members,
               'kernel_release': release, 'boards': sorted(board_dtbs)}
    architecture = json.loads(layer['usr/lib/orchard/platform.json'][0]).get('architecture')
    if architecture:
        receipt['architecture'] = architecture
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('platform', help='e.g. apple-16k')
    parser.add_argument('--output', type=Path, required=True, help='directory for the layer')
    parser.add_argument('--kernel-dir', type=Path, help='a staged kernel bundle (default: build or reuse it)')
    parser.add_argument('--busybox', type=Path, help="orchard's static BusyBox (default: build or reuse it)")
    parser.add_argument('--buttons', type=Path,
                        help="orchard's static orchard-buttons (default: the one beside --busybox, where it is)")
    parser.add_argument('--keyboard', type=Path,
                        help="orchard's static buffyboard (default: the one beside --busybox, where it is)")
    parser.add_argument('--smart-connector', type=Path,
                        help="orchard's static orchard-smart-connector (default: the one beside --busybox, where it is)")
    parser.add_argument('--m1n1', type=Path,
                        help="the directory of an m1n1 build (default: quiet beside --busybox's directory, where it is)")
    parser.add_argument('--receipt', type=Path, help="also write the layer's receipt (JSON) here")
    parser.add_argument('--root-architecture', choices=('arm', 'arm64'),
                        help='require the platform to match this root architecture')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    receipt = build(args.platform, args.output, bundle=args.kernel_dir, busybox=args.busybox,
                    root_architecture=args.root_architecture, buttons=args.buttons,
                    keyboard=args.keyboard, smart_connector=args.smart_connector, m1n1=args.m1n1)
    if args.receipt:
        args.receipt.write_text(json.dumps(receipt, indent=2, sort_keys=True) + '\n')
    print(json.dumps(receipt, indent=2))


if __name__ == '__main__':
    main()

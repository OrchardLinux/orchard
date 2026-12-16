"""Keyboards (docs/keyboards.md): the console's touch keyboard (buffyboard, orchard-keyboard, its
units) and orchard-pair, and how the platform layer carries them to every system."""
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest

from orchard.hardware import ROOT
from orchard.image import platform

from test_buttons import elf

DEFAULTS = ROOT / 'system/defaults'
KEYBOARD = DEFAULTS / 'usr/bin/orchard-keyboard'
PAIR = DEFAULTS / 'usr/bin/orchard-pair'
RECIPE = ROOT / 'boot/initramfs/recovery'


def run(script, *arguments, env=None, input=None):
    return subprocess.run(['sh', str(script), *arguments], capture_output=True, text=True, timeout=30,
                          env={**os.environ, **(env or {})}, input=input)


class TouchKeyboard(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        lib = self.root / 'usr/lib/orchard'
        lib.mkdir(parents=True)
        # Records its arguments instead of drawing a keyboard.
        program = lib / 'buffyboard'
        program.write_text('#!/bin/sh\necho "$@"\n')
        program.chmod(0o755)
        screens = {'schema': 1, 'screens': [{'compatible': 'apple,j71b', 'scale': 2, 'width': 1536},
                                            {'compatible': 'apple,n66', 'scale': 2.5}]}
        (lib / 'screens.json').write_text(json.dumps(screens, indent=1) + '\n')
        (self.root / 'proc/device-tree').mkdir(parents=True)
        (self.root / 'sys/class/graphics/fbcon').mkdir(parents=True)

    def start(self, compatible, rotate=None):
        (self.root / 'proc/device-tree/compatible').write_bytes(compatible)
        if rotate is not None:
            (self.root / 'sys/class/graphics/fbcon/rotate').write_text(rotate + '\n')
        result = run(KEYBOARD, 'run', env={'ORCHARD_KEYBOARD_ROOT': str(self.root)})
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.split()

    def test_it_starts_the_consoles_way_up_at_the_screens_scale(self):
        self.assertEqual(self.start(b'apple,j71b\0apple,t8010\0', '1'), ['--rotate=1', '--dpi=320'])
        self.assertEqual(self.start(b'apple,n66\0apple,s8000\0', '0'), ['--rotate=0', '--dpi=400'])

    def test_an_unknown_screen_or_rotation_falls_back_to_upright_at_lvgls_own_size(self):
        self.assertEqual(self.start(b'apple,j42d\0'), ['--rotate=0'])
        self.assertEqual(self.start(b'apple,j71b\0', 'x'), ['--rotate=0', '--dpi=320'])

    def test_the_command_hides_and_shows_through_the_file_the_keyboard_follows(self):
        (self.root / 'run').mkdir()
        hidden = self.root / 'run/orchard-keyboard.hidden'
        env = {'ORCHARD_KEYBOARD_ROOT': str(self.root)}
        for arguments, expected in ((['hide'], True), (['hide'], True), (['show'], False), ([], True), ([], False)):
            self.assertEqual(run(KEYBOARD, *arguments, env=env).returncode, 0)
            self.assertEqual(hidden.exists(), expected, arguments)
        self.assertEqual(run(KEYBOARD, 'sideways').returncode, 2)

    @unittest.skipIf(os.geteuid() == 0, 'run as root')
    def test_without_root_it_says_so(self):
        (self.root / 'run').mkdir(mode=0o555)
        result = run(KEYBOARD, 'hide', env={'ORCHARD_KEYBOARD_ROOT': str(self.root)})
        self.assertEqual(result.returncode, 1)
        self.assertIn('sudo orchard-keyboard hide', result.stderr)


class Units(unittest.TestCase):
    def test_the_unit_runs_the_command_and_steps_aside_for_a_desktop(self):
        unit = (DEFAULTS / 'usr/lib/systemd/system/orchard-keyboard.service').read_text()
        self.assertIn('ExecStart=/usr/bin/orchard-keyboard run\n', unit)
        self.assertIn('ConditionFileIsExecutable=/usr/lib/orchard/buffyboard\n', unit)
        self.assertIn('ConditionPathExists=!/etc/systemd/system/display-manager.service\n', unit)
        # Hidden, it keeps running: the tab at the bottom edge is the keyboard's.
        self.assertNotIn('orchard-keyboard.hidden', unit)
        self.assertIn('Restart=always\n', unit)
        self.assertNotIn('Conflicts=', unit)

    def test_the_generator_enables_it_on_every_board(self):
        script = (DEFAULTS / 'usr/lib/systemd/system-generators/orchard-keyboard-generator').read_text()
        self.assertNotIn('device-tree', script)
        with tempfile.TemporaryDirectory() as directory:
            script = script.replace('[ -x /usr/lib/orchard/buffyboard ] || exit 0', ':')
            subprocess.run(['sh', '-c', script, 'generator', directory], check=True, timeout=10)
            link = Path(directory) / 'multi-user.target.wants/orchard-keyboard.service'
            self.assertEqual(str(link.readlink()), '/usr/lib/systemd/system/orchard-keyboard.service')

    def test_the_openrc_script_runs_the_same_command_supervised(self):
        script = (DEFAULTS / 'usr/lib/orchard/openrc/orchard-keyboard').read_text()
        self.assertTrue(script.startswith('#!/sbin/openrc-run\n'))
        self.assertIn('command="/usr/bin/orchard-keyboard"\n', script)
        self.assertIn('command_args="run"\n', script)
        self.assertIn('supervisor=supervise-daemon\n', script)
        self.assertNotIn('orchard-keyboard.hidden', script)

    def test_the_commands_are_posix_sh_and_executable(self):
        for path in (KEYBOARD, PAIR, DEFAULTS / 'usr/lib/systemd/system-generators/orchard-keyboard-generator',
                     DEFAULTS / 'usr/lib/orchard/openrc/orchard-keyboard'):
            self.assertTrue(path.stat().st_mode & stat.S_IXUSR, path)
        for path in (KEYBOARD, PAIR):
            self.assertEqual(path.read_text().splitlines()[0], '#!/bin/sh')
            subprocess.run(['sh', '-n', str(path)], check=True, timeout=10)


class Recipe(unittest.TestCase):
    def test_every_source_is_pinned_and_hashed_with_the_tools(self):
        lock = json.loads((RECIPE / 'upstream.lock').read_text())
        build = (RECIPE / 'build-tools').read_text()
        for name in ('buffybox', 'lvgl', 'libinput', 'libevdev', 'mtdev', 'libudev-zero', 'inih'):
            self.assertRegex(lock[name]['sha256'], '^[0-9a-f]{64}$')
            self.assertIn(f"('{name}', ", build)
        contract = (ROOT / 'producers/contract.toml').read_text()
        self.assertIn('"boot/initramfs/recovery/buffyboard.patch"', contract)
        recipe = (RECIPE / 'build-tools-in-container').read_text()
        self.assertIn('buffyboard.patch', recipe)
        # Show and hide on the keyboard itself, no hardware button: a hide key at the end of every
        # layer's bottom row, the tab, and the file that orchard-keyboard writes too.
        patch = (RECIPE / 'buffyboard.patch').read_text()
        added = [line for line in patch.splitlines() if line.startswith('+') and 'LV_SYMBOL_KEYBOARD, "" \\' in line]
        self.assertEqual(len(added), 5)   # every layer of the US terminal layout
        self.assertIn('#define ORCHARD_HIDDEN_FILE "/run/orchard-keyboard.hidden"', patch)
        self.assertIn('orchard_tab_cb', patch)
        # Hotplug without a udev daemon: libudev-zero listens to the kernel's own events, once
        # buffyboard has its monitor join the group (upstream 3.6.0 never does), and a node that is
        # already open is never opened twice.
        self.assertIn('-DUDEV_MONITOR_NLGRP=0x1', recipe)
        self.assertIn('+    if (udev_monitor_enable_receiving(monitor) != 0)', patch)
        self.assertIn('+    if (orchard_is_attached(devnum))', patch)
        # A console that clears the whole screen gets the keyboard drawn again.
        self.assertIn('+static void orchard_redraw_if_wiped(void) {', patch)

    def test_the_licences_name_every_part(self):
        notice = (DEFAULTS / 'usr/lib/orchard/licenses/buffyboard/NOTICE').read_text()
        for part in ('buffyboard 3.6.0', 'LVGL 9.5.0', 'libinput 1.32.0', 'libevdev 1.14.0', 'mtdev 1.1.7',
                     'libudev-zero 1.0.5', 'inih r63', 'GPL-3.0-or-later'):
            self.assertIn(part, notice)
        for text in ('GPL-3.0', 'lvgl', 'libinput', 'libevdev', 'mtdev', 'libudev-zero', 'inih'):
            self.assertTrue((DEFAULTS / f'usr/lib/orchard/licenses/buffyboard/{text}.txt').is_file(), text)


class Pair(unittest.TestCase):
    """orchard-pair against a stand-in bluetoothctl that answers as BlueZ does."""

    def setUp(self):
        self.bin = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.bin)
        self.log = self.bin / 'calls'
        fake = self.bin / 'bluetoothctl'
        fake.write_text(f'''#!/bin/sh
echo "$*" >> {self.log}
state={self.bin}/paired
case "$1" in
  list) echo "Controller 00:11:22:33:44:55 ipad [default]" ;;
  devices) printf 'Device AA:BB:CC:DD:EE:01 Magic Mouse\\nDevice AA:BB:CC:DD:EE:02 K380 Keyboard\\nDevice AA:BB:CC:DD:EE:03 Headphones\\n' ;;
  info)
    case "$2" in *01) echo "	Icon: input-mouse" ;; *02) echo "	Icon: input-keyboard" ;; *03) echo "	Icon: audio-headset" ;; esac
    if [ -e "$state" ]; then echo "	Paired: yes"; else echo "	Paired: no"; fi ;;
  "") while read -r line; do
        echo "$line" >> {self.log}
        case "$line" in pair*) echo "[agent] Passkey: 123456"; : > "$state" ;; esac
      done ;;
esac
''')
        fake.chmod(0o755)

    def pair(self, *arguments, input=''):
        return run(PAIR, *arguments, input=input,
                   env={'PATH': f'{self.bin}:{os.environ["PATH"]}', 'ORCHARD_PAIR_SCAN_SECONDS': '1',
                        'ORCHARD_PAIR_WAIT_SECONDS': '3'})

    def test_it_lists_keyboards_first_shows_the_code_then_trusts_and_connects(self):
        result = self.pair(input='1\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        found = [line for line in lines if line.startswith('  1)') or line.startswith('  2)') or line.startswith('  3)')]
        self.assertEqual(found, ['  1) K380 Keyboard (keyboard, AA:BB:CC:DD:EE:02)',
                                 '  2) Magic Mouse (mouse, AA:BB:CC:DD:EE:01)'])
        self.assertIn('type  123456  then press Enter', result.stdout)
        calls = self.log.read_text()
        self.assertIn('pair AA:BB:CC:DD:EE:02', calls)
        self.assertIn('trust AA:BB:CC:DD:EE:02', calls)
        self.assertIn('connect AA:BB:CC:DD:EE:02', calls)
        self.assertIn('after every boot', result.stdout)

    def test_a_given_address_skips_the_scan(self):
        result = self.pair('AA:BB:CC:DD:EE:01')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('scan on', self.log.read_text())

    def test_bad_input_is_refused(self):
        self.assertEqual(self.pair('not-an-address').returncode, 1)
        self.assertEqual(self.pair(input='7\n').returncode, 1)

    def test_no_controller_says_so(self):
        (self.bin / 'bluetoothctl').write_text('#!/bin/sh\nexit 0\n')
        result = self.pair()
        self.assertEqual(result.returncode, 1)
        self.assertIn('no Bluetooth controller', result.stderr)


class Layer(unittest.TestCase):
    def test_the_layer_carries_the_keyboard_and_orchard_pair(self):
        # The buttons' layer fixture: a staged kernel bundle and a tools directory.
        from test_buttons import Layer as ButtonsLayer
        fixture = ButtonsLayer('test_tools_from_before_it_give_a_layer_without_it')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.assertNotIn('usr/lib/orchard/buffyboard', fixture.members())
        (fixture.tools / 'buffyboard').write_bytes(elf(183, 2))
        shutil.rmtree(fixture.work / 'out')
        members = fixture.members()
        self.assertEqual(members['usr/lib/orchard/buffyboard'].mode, 0o755)
        self.assertEqual(members['usr/bin/orchard-keyboard'].mode, 0o755)
        self.assertEqual(members['usr/bin/orchard-pair'].mode, 0o755)
        self.assertIn('usr/lib/systemd/system/orchard-keyboard.service', members)
        self.assertIn('usr/lib/orchard/licenses/buffyboard/NOTICE', members)
        (fixture.tools / 'buffyboard').write_bytes(elf(40, 1))
        shutil.rmtree(fixture.work / 'out')
        with self.assertRaisesRegex(ValueError, 'buffyboard is not of the arm64 platform'):
            fixture.members()


if __name__ == '__main__':
    unittest.main()

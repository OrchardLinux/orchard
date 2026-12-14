"""orchard-buttons (boot/initramfs/recovery/orchard-buttons.c, docs/buttons.md): what each button
does, the volume steps, the hand-off to a desktop, and how the platform layer carries it.

The program is compiled with this computer's compiler and run with --test: it reads commands on
standard input and prints its decisions, so the key handling and the volume steps are checked on
any computer.
"""
from pathlib import Path
import shutil
import struct
import subprocess
import tarfile
import tempfile
import unittest

from orchard.hardware import ROOT
from orchard.image import platform

SOURCE = ROOT / 'boot/initramfs/recovery/orchard-buttons.c'
DEFAULTS = ROOT / 'system/defaults/usr/lib'
POWER, HOME, HOMEPAGE, VOLUME_DOWN, VOLUME_UP = 116, 102, 172, 114, 115
PRESS, RELEASE, REPEAT = 1, 0, 2


def elf(machine, width):
    """The smallest ELF header platform_layer.elf_architecture reads: no program headers."""
    size = 64 if width == 2 else 52
    header = bytearray(size)
    header[:7] = b'\x7fELF' + bytes((width, 1, 1))
    struct.pack_into('<HH', header, 16, 2, machine)
    if width == 1:
        struct.pack_into('<I', header, 36, 0x05000400)   # EABI5, hard float
    return bytes(header)


@unittest.skipUnless(shutil.which('cc'), 'no C compiler')
class Decisions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory()
        cls.program = Path(cls.build.name) / 'orchard-buttons'
        subprocess.run(['cc', '-O1', '-Wall', '-Wextra', '-Werror', '-o', str(cls.program), str(SOURCE)],
                       check=True, timeout=120)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def run_test(self, *commands):
        result = subprocess.run([str(self.program), '--test'], input=''.join(c + '\n' for c in commands),
                                capture_output=True, text=True, timeout=10, check=True)
        return result.stdout.splitlines()

    def key(self, lit, code, value):
        return self.run_test(f'key {int(lit)} {code} {value}')[0]

    def test_power_locks_and_darkens_a_lit_screen_on_the_press(self):
        self.assertEqual(self.key(True, POWER, PRESS), 'sleep')
        self.assertEqual(self.key(True, POWER, RELEASE), 'none')
        # Held: the kernel's repeats do nothing more; nothing ever shuts down.
        self.assertEqual(self.key(True, POWER, REPEAT), 'none')

    def test_power_or_home_lights_a_dark_screen(self):
        self.assertEqual(self.key(False, POWER, PRESS), 'wake')
        self.assertEqual(self.key(False, HOMEPAGE, PRESS), 'wake')
        self.assertEqual(self.key(False, HOME, PRESS), 'wake')
        self.assertEqual(self.key(False, HOMEPAGE, RELEASE), 'none')

    def test_home_on_a_lit_screen_shows_or_hides_the_touch_keyboard(self):
        self.assertEqual(self.key(True, HOMEPAGE, PRESS), 'keyboard')
        self.assertEqual(self.key(True, HOMEPAGE, RELEASE), 'none')
        self.assertEqual(self.key(True, HOMEPAGE, REPEAT), 'none')
        # A keyboard's Home key moves the cursor; it never takes the touch keyboard away.
        self.assertEqual(self.key(True, HOME, PRESS), 'none')

    def test_both_volume_keys_together_show_or_hide_the_touch_keyboard_on_every_board(self):
        self.assertEqual(self.run_test(f'chord {VOLUME_UP} {PRESS} 1', f'chord {VOLUME_DOWN} {PRESS} 1',
                                       f'chord {VOLUME_UP} {PRESS} 0', f'chord {VOLUME_UP} {REPEAT} 1',
                                       f'chord {VOLUME_UP} {RELEASE} 1', f'chord {POWER} {PRESS} 1'),
                         ['keyboard', 'keyboard', 'no', 'no', 'no', 'no'])

    def test_volume_steps_on_the_press_and_every_repeat_lit_or_dark(self):
        for lit in (True, False):
            self.assertEqual(self.key(lit, VOLUME_UP, PRESS), 'volume-up')
            self.assertEqual(self.key(lit, VOLUME_UP, REPEAT), 'volume-up')
            self.assertEqual(self.key(lit, VOLUME_DOWN, PRESS), 'volume-down')
            self.assertEqual(self.key(lit, VOLUME_DOWN, RELEASE), 'none')

    def test_other_keys_do_nothing(self):
        self.assertEqual(self.key(True, 30, PRESS), 'none')   # KEY_A

    def test_steps_land_on_multiples_of_five(self):
        self.assertEqual(self.run_test('step 12 1', 'step 12 -1', 'step 100 1', 'step 0 -1', 'step 50 3'),
                         ['15', '10', '100', '0', '65'])

    def test_volume_stays_between_silence_and_the_profiles_level(self):
        # CS42L81 Speaker Playback Volume: 0.5 dB steps, the profile's 192 (-6 dB) is the top.
        self.assertEqual(self.run_test('volume 192 0 192 50 1'), ['192 100'])
        self.assertEqual(self.run_test('volume 192 0 192 50 -1'), ['187 95'])
        # The audible range is the 50 dB under the top; below it the next step is silence.
        self.assertEqual(self.run_test('volume 97 0 192 50 -1'), ['0 0'])
        self.assertEqual(self.run_test('volume 0 0 192 50 1'), ['97 5'])
        # Set louder than the profile by hand: the next step down is under its level.
        self.assertEqual(self.run_test('volume 255 0 192 50 -1'), ['187 95'])
        # Without decibel information: linear over the whole range.
        self.assertEqual(self.run_test('volume 0 0 48 0 1', 'volume 48 0 48 0 -1'), ['2 5', '46 95'])

    def test_a_desktop_holding_the_power_key_inhibitor_takes_the_buttons(self):
        self.assertEqual(self.run_test(
            r'inhibit # This is private data. Do not parse.\nWHAT=handle-power-key:handle-suspend-key\nMODE=block',
            r'inhibit WHAT=handle-power-key\nMODE=block-weak',
            r'inhibit WHAT=sleep:handle-power-key-x\nMODE=block',
            r'inhibit WHAT=handle-power-key\nMODE=delay',
            r'inhibit WHAT=sleep\nMODE=block'), ['yes', 'yes', 'no', 'no', 'no'])

    def test_speaker_table_lines(self):
        self.assertEqual(self.run_test(
            'table simple-card|iPad5 Speakers|simple-card|iPad5 Speakers|Speaker Playback Volume|192',
            'table simple-card|iPad Air Speakers|simple-card|iPad5 Speakers|Speaker Playback Volume|192',
            'table simple-card|iPad5 Speakers|# simple-card|iPad5 Speakers|Speaker Playback Volume|192',
            'table simple-card|iPad5 Speakers|simple-card|iPad5 Speakers|Speaker Playback Volume|x',
            'table simple-card|J71b Speakers|simple-card|J71b Speakers|Speaker Software Playback Volume|255|software',
            'table simple-card|J71b Speakers|simple-card|J71b Speakers|Speaker Software Playback Volume|255|soft',
            'table simple-card|J71b Speakers|simple-card|J71b Speakers|Speaker Software Playback Volume|255|software|x'),
            ['Speaker Playback Volume 192', 'no', 'no', 'no', 'Speaker Software Playback Volume 255 software', 'no', 'no'])

    def test_the_software_volume_is_made_as_the_card_configuration_makes_it(self):
        # orchard-buttons adds the softvol control where nothing has played yet; alsa-lib keeps
        # it as its own only if it is the one the card configuration describes.
        source = SOURCE.read_text()
        self.assertIn(f'#define SOFTVOL_MAX {platform.SOFTWARE_VOLUME_MAX}\n', source)
        self.assertIn('#define SOFTVOL_CHANNELS 2\n', source)
        self.assertIn('#define SOFTVOL_MIN_CDB (-5100)\n', source)
        self.assertIn('#define SOFTVOL_STEP_CDB 20\n', source)   # 51 dB over 255 steps
        for text in platform.software_volume_cards(SYSTEM).values():
            text = text.decode()
            self.assertIn(f'name "{platform.SOFTWARE_VOLUME}"', text)
            self.assertIn('count 2\n', text)
            self.assertIn('min_dB -51.0\n', text)
            self.assertIn('max_dB 0.0\n', text)
            self.assertIn(f'resolution {platform.SOFTWARE_VOLUME_MAX + 1}\n', text)


SYSTEM = ROOT / 'system'


def table_rows():
    table = platform.speaker_volume(SYSTEM).decode()
    return [line.split('\t') for line in table.splitlines() if not line.startswith('#')]


class SpeakerVolume(unittest.TestCase):
    def test_the_profiles_hardware_volumes(self):
        rows = table_rows()
        self.assertIn(['simple-card', 'iPad5 Speakers', 'Speaker Playback Volume', '192'], rows)
        self.assertIn(['simple-card', 'iPad Air Speakers', 'Speaker Playback Volume', '192'], rows)
        # The iPad 2's Master is its volume; its Speaker Playback Volume stays at full level.
        self.assertIn(['s5l-audio', 'iPad 2 speaker, headphones and microphones', 'Master Playback Volume', '48'], rows)
        names = {row[2] for row in rows}
        # Amplifier gains and the headphones' volume are no speaker volume.
        self.assertFalse({'Left Speaker Volume', 'Jack Mixer Volume', 'Capture Volume'} & names - {
            row[2] for row in rows if row[1] in ('iPad mini Speakers', 'iPad mini 1 speakers')})

    def test_speakers_without_hardware_volume_get_the_software_one(self):
        rows = table_rows()
        software = ['Speaker Software Playback Volume', '255', 'software']
        for driver, card in (('simple-card', 'J71b Speakers'), ('simple-card', 'J171 Speakers'),
                             ('simple-card', 'iPhone 7'), ('t8020-speakers', 'iPhone XR Speakers'),
                             ('t8020-speakers', 'iPhone 8 Plus'), ('J81_Speakers', 'J81 Speakers'),
                             ('Mini4_Speakers', 'Mini4 Speakers'), ('S8001_Speakers', 'S8001 Speakers'),
                             ('simple-card', 'J120 Speakers'), ('t8020-speakers', 'iPad 8 Speakers'),
                             ('t8020-speakers', 'iPad Pro Speakers')):
            self.assertIn([driver, card, *software], rows)
        # A card has either its hardware volume or the software one, never both.
        cards = {}
        for row in rows:
            cards.setdefault((row[0], row[1]), set()).add(len(row) == 5)
        self.assertTrue(all(len(kinds) == 1 for kinds in cards.values()))

    def test_cards_without_a_profile_have_the_kernels_controls(self):
        rows = table_rows()
        self.assertIn(['simple-card', 'iPhone Speaker', 'Speaker Volume', '204'], rows)
        self.assertIn(['iPad_mini_Speak', 'iPad mini Speakers', 'Left Speaker Volume', '204'], rows)
        self.assertIn(['iPad_mini_Speak', 'iPad mini Speakers', 'Right Speaker Volume', '204'], rows)
        self.assertIn(['s5l-audio', 'iPhone 5 speaker', 'Speaker Volume', '204'], rows)
        self.assertIn(['s5l-audio', 'iPad 3 speaker, headphones and microphones', 'Master Playback Volume', '62'], rows)

    def test_the_card_configuration_plays_the_speakers_through_the_software_volume(self):
        cards = platform.software_volume_cards(SYSTEM)
        self.assertEqual(sorted(cards), [f'usr/share/alsa/cards/{driver}.conf' for driver in
                                         ('J81_Speakers', 'Mini4_Speakers', 'S8001_Speakers',
                                          'simple-card', 't8020-speakers')])
        simple = cards['usr/share/alsa/cards/simple-card.conf'].decode()
        # The default device of a card picks its entry by the card's name ...
        self.assertIn('simple-card.pcm.!default {', simple)
        self.assertIn('"cards.simple-card.orchard_speakers."', simple)
        self.assertIn('@func card_name', simple)
        # ... and every other card of the driver keeps alsa-lib's plughw.
        self.assertIn('default {\n\t\t\ttype plug\n\t\t\tslave.pcm {\n\t\t\t\ttype hw\n\t\t\t\tcard $CARD\n', simple)
        entry = simple[simple.index('simple-card.orchard_speakers."J71b Speakers" {'):]
        entry = entry[:entry.index('\n}\n')]
        self.assertIn('type plug\n\tslave.pcm {\n\t\ttype softvol\n', entry)
        self.assertIn('device 0\n', entry)
        # The iPhone 7 plays its loudspeakers on PCM 1.
        entry = simple[simple.index('simple-card.orchard_speakers."iPhone 7" {'):]
        self.assertIn('device 1\n', entry[:entry.index('\n}\n')])
        # Cards with a hardware volume are not in it.
        self.assertNotIn('"iPad5 Speakers"', simple)
        self.assertNotIn('"iPhone Speaker"', simple)

    def test_a_card_is_described_once(self):
        with tempfile.TemporaryDirectory() as directory:
            system = Path(directory)
            shutil.copytree(SYSTEM / 'defaults/usr/share/alsa', system / 'defaults/usr/share/alsa')
            (system / 'speakers.toml').write_text('[[card]]\ndriver = "simple-card"\nname = "J71b Speakers"\npcm = 0\n')
            with self.assertRaisesRegex(ValueError, 'has a UCM profile'):
                platform.speakers(system)
            (system / 'speakers.toml').write_text('[[card]]\ndriver = "x"\nname = "y"\n')
            with self.assertRaisesRegex(ValueError, 'either volume or pcm'):
                platform.speakers(system)


class Layer(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        release = '6.18.0-orchard-apple-16k'
        self.bundle = self.work / 'kernel'
        modules = self.bundle / 'lib/modules' / release
        (modules / 'kernel/drivers/nvme/host').mkdir(parents=True)
        (modules / 'modules.dep').write_text('kernel/drivers/nvme/host/nvme.ko:\n')
        (modules / 'kernel/drivers/nvme/host/nvme.ko').write_bytes(b'nvme')
        (self.bundle / 'kernel.release').write_text(release + '\n')
        (self.bundle / 'Image.gz').write_bytes(b'kernel image')
        (self.bundle / 'dtbs').mkdir()
        for dtb in platform.boards('apple-16k').values():
            (self.bundle / 'dtbs' / (dtb + '.dtb')).write_bytes(dtb.encode())
        self.tools = self.work / 'tools'
        self.tools.mkdir()
        (self.tools / 'busybox').write_bytes(b'static busybox')

    def members(self, **options):
        output = self.work / 'out'
        output.mkdir(exist_ok=True)
        receipt = platform.build('apple-16k', output, bundle=self.bundle, busybox=self.tools / 'busybox', **options)
        with tarfile.open(output / receipt['file']) as archive:
            return {member.name: member for member in archive.getmembers()}

    def test_the_layer_carries_the_service_beside_busybox_on_every_board(self):
        (self.tools / 'orchard-buttons').write_bytes(elf(183, 2))
        members = self.members()
        self.assertEqual(members['usr/lib/orchard/orchard-buttons'].mode, 0o755)
        self.assertEqual(members['usr/lib/systemd/system-generators/orchard-buttons-generator'].mode, 0o755)
        self.assertEqual(members['usr/lib/orchard/openrc/orchard-buttons'].mode, 0o755)
        self.assertIn('usr/lib/systemd/system/orchard-buttons.service', members)
        self.assertIn('usr/lib/orchard/speaker-volume', members)
        self.assertEqual(members['usr/share/alsa/cards/simple-card.conf'].mode, 0o644)

    def test_a_tool_of_another_architecture_is_refused(self):
        (self.tools / 'orchard-buttons').write_bytes(elf(40, 1))
        with self.assertRaisesRegex(ValueError, 'orchard-buttons is not of the arm64 platform'):
            self.members()

    def test_tools_from_before_it_give_a_layer_without_it(self):
        self.assertNotIn('usr/lib/orchard/orchard-buttons', self.members())


class Units(unittest.TestCase):
    def test_the_unit_starts_the_layers_program_and_the_generator_enables_it_everywhere(self):
        unit = (DEFAULTS / 'systemd/system/orchard-buttons.service').read_text()
        self.assertIn('ExecStart=/usr/lib/orchard/orchard-buttons\n', unit)
        self.assertIn('ConditionFileIsExecutable=/usr/lib/orchard/orchard-buttons\n', unit)
        self.assertIn('Restart=always\n', unit)
        generator = (DEFAULTS / 'systemd/system-generators/orchard-buttons-generator').read_text()
        # On every board: nothing in the generator asks which one it is.
        self.assertNotIn('device-tree', generator)
        self.assertIn('multi-user.target.wants/orchard-buttons.service', generator)

    def test_the_generator_links_the_unit(self):
        with tempfile.TemporaryDirectory() as directory:
            script = (DEFAULTS / 'systemd/system-generators/orchard-buttons-generator').read_text()
            script = script.replace('[ -x /usr/lib/orchard/orchard-buttons ] || exit 0', ':')
            subprocess.run(['sh', '-c', script, 'generator', directory], check=True, timeout=10)
            link = Path(directory) / 'multi-user.target.wants/orchard-buttons.service'
            self.assertEqual(str(link.readlink()), '/usr/lib/systemd/system/orchard-buttons.service')

    def test_the_openrc_script_starts_the_same_program(self):
        script = (DEFAULTS / 'orchard/openrc/orchard-buttons').read_text()
        self.assertTrue(script.startswith('#!/sbin/openrc-run\n'))
        self.assertIn('command="/usr/lib/orchard/orchard-buttons"\n', script)


if __name__ == '__main__':
    unittest.main()

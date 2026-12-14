"""One distro release, two roots: the index pins a manifest per root architecture, the board picks one.

[release] is the 64-bit root, [releases.armv7] the 32-bit one; an index of one release (every
release published so far) resolves as before. No device is touched.
"""
import hashlib
from pathlib import Path
import sys
import tempfile
import tomllib
import unittest
from unittest import mock

from orchard import hardware
from orchard.hardware import ROOT
from orchard.image import publish
from orchard.manifests import sources

sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from validate_manifest import ManifestError, validate  # noqa: E402
from test_armv7_direct import armv7_manifest  # noqa: E402
from test_install_direct import manifest as arm64_manifest  # noqa: E402


def write(directory, name, document):
    (directory / name).write_text(publish.toml(document))
    data = (directory / name).read_bytes()
    return {'file': name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def built(directory, document):
    """A built release DIRECTORY of DOCUMENT, with every file it names, as a distribution's build leaves it."""
    directory.mkdir()
    for _, row in sources(document):
        data = (directory.name + '/' + row['file']).encode()
        (directory / row['file']).write_bytes(data)
        row.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
    release = write(directory, 'release.toml', document)
    write(directory, 'index.toml', {'schema': 2, 'kind': 'orchard.index', 'distro': document['distro'],
                                    'release': release})
    return directory


class Architecture(unittest.TestCase):
    def test_the_boards_chip_names_its_root(self):
        self.assertEqual(hardware.root_architecture(hardware.device('p105')), 'armv7')
        self.assertEqual(hardware.root_architecture(hardware.device('j71b')), 'aarch64')


class Publishing(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name).resolve()
        self.arm64 = built(self.work / 'arm64', arm64_manifest())
        armv7 = armv7_manifest()
        armv7['distro'] = 'omarchy-a'
        self.armv7 = built(self.work / 'armv7', armv7)

    def test_two_built_releases_become_one_with_distinct_names(self):
        output = self.work / 'hosted'
        index = tomllib.loads(publish.publish([self.armv7, self.arm64], 'v1', output, distro='omarchy-a').read_text())
        base = 'https://github.com/OrchardLinux/omarchy-a/releases/download/v1/'
        validate(index, schema=True)
        self.assertEqual(index['release']['url'], base + 'release.toml')
        self.assertEqual(index['releases']['armv7']['url'], base + 'release-armv7.toml')
        arm64 = tomllib.loads((output / 'release.toml').read_text())
        armv7 = tomllib.loads((output / 'release-armv7.toml').read_text())
        validate(arm64, schema=True), validate(armv7, schema=True)
        self.assertEqual(arm64['root']['url'], base + 'root.blocks.zst')
        self.assertEqual(armv7['root']['url'], base + 'root-armv7.blocks.zst')
        self.assertEqual(armv7['root']['map']['url'], base + 'root-armv7.map.json')
        self.assertEqual(armv7['cascadia']['p105']['url'], base + 'cascadia-p105.bin')
        self.assertEqual((output / 'root-armv7.blocks.zst').read_bytes(), (self.armv7 / 'root.blocks.zst').read_bytes())
        self.assertEqual(sorted(path.name for path in output.iterdir()), [
            'cascadia-p105.bin', 'index.toml', 'install-tools-armv7.tar.gz', 'install-tools.tar.gz', 'logo.bin',
            'm1n1.bin', 'platform-apple-16k.tar.gz', 'platform-apple-armv7.tar.gz', 'pongo.bin', 'release-armv7.toml',
            'release.toml', 'root-armv7.blocks.zst', 'root-armv7.map.json', 'root.blocks.zst', 'root.map.json'])
        for document in (arm64, armv7):
            self.assertFalse([where for where, row in sources(document) if 'file' in row])

    def test_one_built_release_publishes_as_before(self):
        index = tomllib.loads(publish.publish(self.armv7, 'v1', self.work / 'hosted', distro='omarchy-a').read_text())
        self.assertNotIn('releases', index)
        self.assertTrue(index['release']['url'].endswith('/release.toml'))
        self.assertTrue((self.work / 'hosted/root.blocks.zst').is_file())

    def test_a_release_points_at_the_repository_that_holds_it(self):
        # A repository need not be named after its distro.
        index = tomllib.loads(publish.publish(self.armv7, 'v1', self.work / 'hosted', distro='omarchy-a',
                                              repository='OrchardLinux/alpine').read_text())
        self.assertEqual(index['distro'], 'omarchy-a')
        self.assertEqual(index['release']['url'], 'https://github.com/OrchardLinux/alpine/releases/download/v1/release.toml')
        for bad in ('../x', 'OrchardLinux/..', 'OrchardLinux', 'a/b/c'):
            with self.subTest(repository=bad), self.assertRaisesRegex(ValueError, 'Invalid repository'):
                publish.publish(self.armv7, 'v1', self.work / 'other', distro='omarchy-a', repository=bad)

    def test_the_command_publishes_every_distribution(self):
        # OrchardLinux/debian publishes with --distro debian --repository OrchardLinux/debian.
        # minimal-linux: Minimal Alpine's former id, for rebuilding its old releases.
        for distro, repository in (('debian', 'OrchardLinux/debian'), ('fedora', 'OrchardLinux/fedora'),
                                   ('alpine', 'OrchardLinux/alpine'),
                                   ('minimal-linux', 'OrchardLinux/alpine'),
                                   ('omarchy-a', 'OrchardLinux/omarchy-a'),
                                   ('archlinuxarm', 'OrchardLinux/archlinuxarm')):
            with self.subTest(distro=distro):
                document = arm64_manifest()
                document['distro'] = distro
                release, output = built(self.work / distro, document), self.work / (distro + '-hosted')
                argv = ['publish', '--distro', distro, '--repository', repository, '--tag', 'v1',
                        '--release-dir', str(release), '--output', str(output)]
                with mock.patch.object(sys, 'argv', argv), mock.patch('builtins.print'):
                    publish.main()
                index = tomllib.loads((output / 'index.toml').read_text())
                self.assertEqual(index['distro'], distro)
                self.assertEqual(index['release']['url'],
                                 f'https://github.com/{repository}/releases/download/v1/release.toml')

    def test_one_root_per_architecture(self):
        with self.assertRaisesRegex(ValueError, 'Two aarch64 releases'):
            publish.publish([self.arm64, self.arm64], 'v1', self.work / 'hosted', distro='omarchy-a')


if __name__ == '__main__':
    unittest.main()

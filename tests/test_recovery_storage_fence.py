"""The recovery storage fence against synthetic P105 SFTL inventories."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from orchard.hardware import ROOT


SOURCE = ROOT / 'runtime/recovery/storage-fence'


class P105StorageFence(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for name in ('sys/class/block', 'sys/class/nvme', 'proc/self', 'run/orchard', 'dev',
                     'lib/modules/test'):
            (self.root / name).mkdir(parents=True)
        (self.root / 'proc/self/mountinfo').write_text('24 1 0:18 / /run rw - tmpfs tmpfs rw\n')
        (self.root / 'proc/mounts').write_text('tmpfs /run tmpfs rw 0 0\n')
        (self.root / 'lib/modules/test/modules.dep').write_text('')
        (self.root / 'lib/modules/test/modules.builtin').write_text('')
        source = SOURCE.read_text()
        for old, new in (
                ('/sys/class/block', str(self.root / 'sys/class/block')),
                ('/sys/class/nvme', str(self.root / 'sys/class/nvme')),
                ('/proc/self/mountinfo', str(self.root / 'proc/self/mountinfo')),
                ('/proc/mounts', str(self.root / 'proc/mounts')),
                ('/run/orchard', str(self.root / 'run/orchard')),
                ('/lib/modules', str(self.root / 'lib/modules')),
                ('/dev/', str(self.root / 'dev') + '/')):
            source = source.replace(old, new)
        (self.root / 'storage-fence').write_text(source)
        self.shell = r'''
uname() { echo test; }
modprobe() { :; }
sleep() { :; }
blockdev() {
    operation=$1 node=$2
    case "$operation" in
        --setro)
            echo "${node##*/}" >> run/setro-calls
            if [ -e run/add-late ] && [ ! -e sys/class/block/applesftl0p3 ]; then
                mkdir -p sys/class/block/applesftl0p3/holders
                echo 253:3 > sys/class/block/applesftl0p3/dev
                : > dev/applesftl0p3
                echo 0 > dev/applesftl0p3.ro
            fi
            [ -e "$node.ro" ] || return 1
            [ -e "$node.ignore" ] || echo 1 > "$node.ro"
            ;;
        --getro) cat "$node.ro" ;;
        *) return 1 ;;
    esac
}
'''

    def disk(self, name, number, readonly=0):
        block = self.root / 'sys/class/block' / name
        (block / 'holders').mkdir(parents=True)
        (block / 'dev').write_text(number + '\n')
        node = self.root / 'dev' / name
        node.touch()
        Path(str(node) + '.ro').write_text(str(readonly) + '\n')
        return node

    def run_fence(self):
        return subprocess.run(['sh', '-c', self.shell + '\n. ./storage-fence'], cwd=self.root,
                              capture_output=True, text=True, timeout=15)

    def test_late_partition_is_included_before_readiness(self):
        self.disk('applesftl0', '253:0')
        self.disk('applesftl0p1', '253:1')
        (self.root / 'run/add-late').touch()
        result = self.run_fence()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / 'run/orchard/storage-ready').read_text(), 'ready\n')
        for name in ('applesftl0', 'applesftl0p1', 'applesftl0p3'):
            self.assertEqual((self.root / f'dev/{name}.ro').read_text(), '1\n')
        calls = (self.root / 'run/setro-calls').read_text().splitlines()
        self.assertIn('applesftl0p3', calls)
        self.assertGreaterEqual(calls.count('applesftl0p3'), 4)

    def test_ioctl_success_without_readonly_effect_fails_closed(self):
        self.disk('applesftl0', '253:0')
        partition = self.disk('applesftl0p1', '253:1')
        Path(str(partition) + '.ignore').touch()
        result = self.run_fence()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / 'run/orchard/storage-ready').exists())
        self.assertIn('logical-provider', (self.root / 'run/orchard/storage-failed').read_text())

    def test_mount_alias_or_holder_fails_before_readiness(self):
        self.disk('applesftl0', '253:0')
        self.disk('applesftl0p1', '253:1')
        self.root.joinpath('proc/self/mountinfo').write_text(
            '28 1 253:1 / /ios ro - hfsplus /dev/disk/by-label/iOS ro\n')
        self.assertNotEqual(self.run_fence().returncode, 0)
        self.assertFalse((self.root / 'run/orchard/storage-ready').exists())
        self.root.joinpath('proc/self/mountinfo').write_text('24 1 0:18 / /run rw - tmpfs tmpfs rw\n')
        (self.root / 'run/orchard/storage-failed').unlink()
        (self.root / 'sys/class/block/applesftl0p1/holders/dm-0').touch()
        self.assertNotEqual(self.run_fence().returncode, 0)
        self.assertFalse((self.root / 'run/orchard/storage-ready').exists())

    def test_disk_without_registered_partitions_never_becomes_ready(self):
        self.disk('applesftl0', '253:0')
        result = self.run_fence()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / 'run/orchard/storage-ready').exists())
        self.assertTrue((self.root / 'run/orchard/storage-failed').is_file())


if __name__ == '__main__':
    unittest.main()

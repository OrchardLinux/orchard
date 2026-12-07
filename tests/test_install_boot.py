"""The install boot gates P105 transport on storage and receiver identity."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from orchard.hardware import ROOT


RUN = ROOT / 'boot/initramfs/install/run'
RECEIVER = ROOT / 'boot/initramfs/recovery/orchard-install-usb.c'


class InstallBootOrder(unittest.TestCase):
    def setUp(self):
        self.run = RUN.read_text()

    def test_p105_fence_finishes_before_configfs_or_any_gadget(self):
        gate = self.run.index("fence_storage || stop 'P105 storage did not become read-only'")
        for later in ('mount -t configfs', 'g=/sys/kernel/config/usb_gadget', 'orchard-install-usb',
                      'basename "$(ls -d /sys/class/udc/* | head -1)"', '/install/dropbear'):
            with self.subTest(later=later):
                self.assertLess(gate, self.run.index(later, gate))

    def test_p105_receiver_record_is_required_before_gadget_bind_and_ssh(self):
        identity = self.run.index('[ ! -r /run/orchard/identity.json ]')
        bind = self.run.index('> "$g/UDC"')
        self.assertLess(identity, bind)
        self.assertLess(identity, self.run.index('/install/dropbear'))
        source = RECEIVER.read_text()
        main = source[source.index('int main(int argc, char **argv)'):]
        self.assertLess(main.index('publish_identity()'), main.index('pthread_create'))
        self.assertLess(main.index('publish_identity()'), main.index('serve_usb()'))


class FenceFailure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        text = RUN.read_text()
        start = text.index('fence_storage() {')
        end = text.index('\nfence_storage ||', start)
        cls.function = text[start:end]

    def run_fence(self, program=None, ready=False):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            install, run = root / 'install', root / 'run'
            install.mkdir()
            run.mkdir()
            if program is not None:
                fence = install / 'storage-fence'
                fence.write_text('#!/bin/sh\n' + program)
                fence.chmod(0o755)
            if ready:
                (run / 'storage-ready').write_text('ready\n')
            function = self.function.replace('/install', str(install)).replace('/run/orchard', str(run))
            script = 'set -u\nboard=apple,p105ap\nmark() { echo "$1"; }\n' + function + '\nfence_storage\n'
            return subprocess.run(['sh', '-c', script], capture_output=True, text=True, timeout=10)

    def test_missing_or_failed_fence_is_fatal(self):
        missing = self.run_fence()
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn('storage fence missing', missing.stdout)
        failed = self.run_fence('exit 7\n')
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn('storage fence failed', failed.stdout)

    def test_success_requires_the_ready_record(self):
        absent = self.run_fence('exit 0\n')
        self.assertNotEqual(absent.returncode, 0)
        self.assertIn('did not publish readiness', absent.stdout)
        self.assertEqual(self.run_fence('exit 0\n', ready=True).returncode, 0)


if __name__ == '__main__':
    unittest.main()

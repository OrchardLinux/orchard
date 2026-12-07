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

    def test_transaction_key_is_checked_before_any_transport(self):
        key = self.run.index("prepare_authorized_key || stop 'Install recovery authorized key is invalid'")
        for later in ('mount -t configfs', 'g=/sys/kernel/config/usb_gadget',
                      'orchard-install-usb', '/install/dropbear'):
            with self.subTest(later=later):
                self.assertLess(key, self.run.index(later, key))


class AuthorizedKey(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        text = RUN.read_text()
        start = text.index('prepare_authorized_key() {')
        end = text.index('\nprepare_authorized_key ||', start)
        cls.function = text[start:end]

    def run_key(self, content=None, *, stat_result='600:0:1', symlink=False, board='apple,p105ap'):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            install, ssh = root / 'install', root / 'root/.ssh'
            install.mkdir()
            ssh.mkdir(parents=True)
            source = install / 'authorized_keys'
            if content is not None:
                if symlink:
                    target = root / 'key'
                    target.write_text(content)
                    source.symlink_to(target)
                else:
                    source.write_text(content)
            function = self.function.replace('/install', str(install)).replace('/root/.ssh', str(ssh))
            script = (f'FAKE_STAT={stat_result!r}\nboard={board!r}\nstat() {{ echo "$FAKE_STAT"; }}\n'
                      'mark() { :; }\n' + function + '\nprepare_authorized_key\n')
            result = subprocess.run(['sh', '-c', script], capture_output=True, text=True, timeout=10)
            copied = ssh / 'authorized_keys'
            return result, copied.read_text() if copied.exists() else None, copied.stat().st_mode & 0o777 if copied.exists() else None

    def test_one_protected_ed25519_key_is_installed(self):
        key = 'ssh-ed25519 ' + 'A' * 68 + '\n'
        result, copied, mode = self.run_key(key)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((copied, mode), (key, 0o600))

    def test_an_absent_key_keeps_ordinary_install_payloads_keyless(self):
        result, copied, _ = self.run_key()
        self.assertEqual(result.returncode, 0)
        self.assertIsNone(copied)

    def test_other_boards_keep_the_existing_authorized_keys_copy(self):
        keys = 'ssh-rsa legacy comment\nssh-ed25519 second comment\n'
        result, copied, _ = self.run_key(keys, stat_result='644:501:2', board='apple,j71b')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(copied, keys)

    def test_unprotected_linked_or_noncanonical_keys_are_refused(self):
        good = 'ssh-ed25519 ' + 'A' * 68 + '\n'
        cases = (
            ('mode', good, '644:0:1', False),
            ('owner', good, '600:501:1', False),
            ('links', good, '600:0:2', False),
            ('symlink', good, '600:0:1', True),
            ('algorithm', 'ssh-rsa ' + 'A' * 68 + '\n', '600:0:1', False),
            ('comment', good.rstrip() + ' host\n', '600:0:1', False),
            ('length', 'ssh-ed25519 ' + 'A' * 67 + '\n', '600:0:1', False),
            ('lines', good + good, '600:0:1', False),
        )
        for name, content, info, symlink in cases:
            with self.subTest(name=name):
                result, copied, _ = self.run_key(content, stat_result=info, symlink=symlink)
                self.assertNotEqual(result.returncode, 0)
                self.assertIsNone(copied)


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

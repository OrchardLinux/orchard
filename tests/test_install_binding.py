"""Run the installer hook against temporary UDC and FunctionFS files."""
import subprocess
import tempfile
import unittest
from pathlib import Path

RUN = (Path(__file__).resolve().parents[1] / 'boot/initramfs/install/run').read_text()
HOOK = RUN[RUN.index('receiver='):RUN.index('ip link set usb0 up')]
for path in ('/sys/class/udc', '/run/orchard', '/dev/usb-ffs', '/dev/kmsg', '/install/'):
    HOOK = HOOK.replace(path, '.' + path)

# Keep two real background children. A failure must reap them before displaying
# the error. On success they must still be serving when network setup starts.
HARNESS = r"""
g=$PWD/gadget
ffs=$PWD/dev/usb-ffs/install
ticks=0
mount() { touch "$4/ep2"; }
mark() { echo "mark $1"; }
ip() { echo "network $*"; }
check_children() {
    for child in "$receiver" "$disk_receiver"; do
        if [ -z "$child" ] && [ ! -e install/disk ]; then continue; fi
        if [ -z "$child" ]; then echo missing-child
        elif kill -0 "$child" 2>/dev/null; then echo running
        else echo stopped; fi
    done
}
paint_failure_qr() { echo "display $1"; check_children; }
sleep() {
    case "$1" in
        0.1) ticks=$((ticks + 1))
             if [ "$ticks" = "$delay" ]; then touch sys/class/udc/mock; fi ;;
        3600) echo "ticks $ticks"; exit 42 ;;
        *) exit 99 ;;
    esac
}
cleanup() {
    for child in "$receiver" "$disk_receiver"; do
        [ -n "$child" ] || continue
        kill "$child" 2>/dev/null
        wait "$child" 2>/dev/null
    done
    return 0
}
trap cleanup EXIT
delay=$1
"""


class InstallBinding(unittest.TestCase):
    def exercise(self, delay=0, sink=None, error=None, disk=True):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ('sys/class/udc', 'run/orchard', 'install', 'dev',
                         'gadget/functions', 'gadget/configs/c.1'):
                (root / name).mkdir(parents=True)
            if disk:
                (root / 'install/disk').touch()
            for name in ('orchard-install-usb', 'orchard-disk-usb'):
                program = root / 'install' / name
                program.write_text('#!/bin/sh\nexec sleep 10\n')
                program.chmod(0o755)
            if not delay:
                (root / 'sys/class/udc/mock').touch()
            udc = root / 'gadget/UDC'
            if sink:
                udc.symlink_to(sink)
            script = HARNESS + HOOK + '\ncheck_children\necho "ticks $ticks"\n'
            result = subprocess.run(['sh', '-c', script, 'hook', str(delay)], cwd=root,
                                    capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 42 if error else 0, result)
            out = result.stdout.splitlines()
            self.assertIn('mark receiver ready', out)
            self.assertEqual('mark disk program ready' in out, disk)
            if error:
                self.assertIn('display ' + error, result.stdout)
                self.assertIn('mark USB failure: ' + error, result.stdout)
                self.assertIn('orchard install: ' + error, result.stderr)
                self.assertEqual(out.count('stopped'), 2 if disk else 1)
                self.assertNotIn('mark gadget bound', out)
                self.assertNotIn('network ', result.stdout)
            else:
                self.assertEqual(udc.read_text(), 'mock\n')
                self.assertEqual(out.count('running'), 2 if disk else 1)
                self.assertEqual(out.count('mark gadget bound'), 1)
                self.assertIn('network address add 172.16.42.1/30 dev usb0', out)
            self.assertIn(f'ticks {min(delay, 100)}', out)

    def test_timeout_reports_failure_and_reaps_receivers(self):
        self.exercise(delay=101, error='No USB device controller after 10 seconds')

    def test_failed_write_without_disk_receiver(self):
        self.exercise(sink='/dev/full', error='Cannot bind USB gadget to mock', disk=False)

    def test_controller_at_deadline(self):
        self.exercise(delay=100)

    def test_failed_write(self):
        self.exercise(sink='/dev/full', error='Cannot bind USB gadget to mock')

    def test_wrong_readback(self):
        self.exercise(sink='/dev/null', error='USB binding mismatch: expected mock, got none')

    def test_success_keeps_receivers_and_starts_network(self):
        self.exercise()
        self.exercise(disk=False)

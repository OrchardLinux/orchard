"""The install boot's hook (boot/initramfs/install/run) at the end of an install."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = (ROOT / 'boot/initramfs/install/run').read_text()


class DiskInstallEnd(unittest.TestCase):

    def test_an_install_into_a_disk_file_starts_the_installed_system(self):
        # As every install: the root named in done, no restart (docs/live-root.md, part 1).
        self.assertEqual(RUN.count('reboot'), 1)
        done = RUN.index('root=$(cat /run/orchard/done)')
        disk = RUN.index("mark 'installed into the disk file, starting it'")
        self.assertLess(done, disk)
        # The disk's partitions are opened while /run still says where it is.
        self.assertLess(disk, RUN.index('umount /run'))

    def test_a_system_with_its_own_kernel_is_restarted_into(self):
        # A system that finished itself (the receiver's restart mark): this boot's kernel is not
        # its own, so nothing of it is started here.
        done = RUN.index('root=$(cat /run/orchard/done)')
        restart = RUN.index('if [ -e /run/orchard/restart ]; then')
        self.assertLess(done, restart)
        self.assertLess(restart, RUN.index('reboot -f'))
        self.assertLess(RUN.index('reboot -f'), RUN.index("mark 'installed into the disk file, starting it'"))

    def test_the_disk_program_outlives_this_boots_run(self):
        # Its log is the kernel's: /run is unmounted before the switch to the root.
        self.assertIn('/install/orchard-disk-usb > /dev/kmsg 2>&1 &', RUN)
        self.assertNotIn('disk-usb.log', RUN)


if __name__ == '__main__':
    unittest.main()

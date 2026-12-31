"""boot/root-image/build-inside.py keeps the root's file capabilities in the image it makes.

It runs where the image is made: Linux as root, with GNU tar, e2fsprogs and zstd (the
orchard-root-image container, or CI's native build), and is skipped elsewhere.
"""
import io
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
BUILD = PROJECT / 'boot/root-image/build-inside.py'
# newuidmap's capability as shadow's package sets it (cap_setuid=ep): vfs_cap_data, revision 2.
SETUID_CAPABILITY = struct.pack('<5I', 0x02000001, 1 << 7, 0, 0, 0)
TOOLS = ('tar', 'mke2fs', 'e2fsck', 'dumpe2fs', 'debugfs', 'zstd', 'du')


@unittest.skipUnless(sys.platform == 'linux' and os.geteuid() == 0 and all(map(shutil.which, TOOLS)),
                     'needs Linux as root with GNU tar, e2fsprogs and zstd')
class RootImageCapabilities(unittest.TestCase):
    def test_a_file_capability_reaches_the_image(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            (work / 'work').mkdir()
            (work / 'out').mkdir()
            # The root as release/public_root.py writes it: tarfile, the capability a pax record.
            raw = io.BytesIO()
            with tarfile.open(fileobj=raw, mode='w|') as tar:
                for name, caps in (('usr/bin/newuidmap', SETUID_CAPABILITY), ('usr/bin/true', None)):
                    member = tarfile.TarInfo(name)
                    member.size, member.mode = 3, 0o755
                    if caps:
                        member.pax_headers = {'SCHILY.xattr.security.capability':
                                              caps.decode('utf-8', 'surrogateescape')}
                    tar.addfile(member, io.BytesIO(b'elf'))
            source = work / 'rootfs.tar.zst'
            source.write_bytes(subprocess.run(['zstd', '-q', '-c'], input=raw.getvalue(), check=True,
                                              capture_output=True).stdout)
            subprocess.run([sys.executable, str(BUILD), str(source), str(work / 'out')], check=True,
                           env={**os.environ, 'ORCHARD_WORK': str(work / 'work')})
            # The image again, from the stream of its allocated blocks and their map.
            block_map = json.loads((work / 'out/root.map.json').read_text())
            blocks = subprocess.run(['zstd', '-dq', '-c', str(work / 'out/root.blocks.zst')], check=True,
                                    capture_output=True).stdout
            image = work / 'root.img'
            with image.open('wb') as output:
                output.truncate(block_map['blocks'] * block_map['block_size'])
                position = 0
                for start, count in block_map['ranges']:
                    output.seek(start * block_map['block_size'])
                    output.write(blocks[position:position + count * block_map['block_size']])
                    position += count * block_map['block_size']

            def debugfs(request):
                return subprocess.run(['debugfs', '-R', request, str(image)], check=True, capture_output=True,
                                      text=True).stdout

            dump = work / 'value'
            debugfs(f'ea_get -f {dump} /usr/bin/newuidmap security.capability')
            self.assertEqual(dump.read_bytes(), SETUID_CAPABILITY)
            self.assertNotIn('security.capability', debugfs('ea_list /usr/bin/true'))


if __name__ == '__main__':
    unittest.main()

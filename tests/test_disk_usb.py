"""The disk carrier (boot/initramfs/recovery/orchard-disk-usb.c) against docs/disk-protocol.md.

The program is compiled with this computer's compiler and run with --test DIR: the computer's side
is DIR/socket (one connection per USB session), the kernel's network block device is DIR/nbd, where
this test plays the kernel.
"""
import errno
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import unittest

from orchard.hardware import ROOT

SOURCE = ROOT / 'boot/initramfs/recovery/orchard-disk-usb.c'
REQUEST, REPLY = 0x25609513, 0x67446698
READ, WRITE, DISC, FLUSH, TRIM = 0, 1, 2, 3, 4
SIZE = 64 << 20
MAX_REQUEST = 32 << 20
DISK = bytes(range(16))
ATTACHED, OTHER_DISK, OTHER_SIZE, NOT_ATTACHED = 0, 1, 2, 3


def hello(size=SIZE, disk=DISK, version=1):
    return b'ORDK' + struct.pack('<IQ', version, size) + disk


def request(kind, handle, offset=0, length=0, flags=0):
    return struct.pack('>IHHQQI', REQUEST, flags, kind, handle, offset, length)


def reply(handle, error=0):
    return struct.pack('>IIQ', REPLY, error, handle)


def receive(sock, size, timeout=5):
    sock.settimeout(timeout)
    data = bytearray(size)
    view, got = memoryview(data), 0
    while got < size:
        n = sock.recv_into(view[got:])
        if not n:
            raise AssertionError(f'closed after {got} of {size} bytes')
        got += n
    return bytes(data)


@unittest.skipUnless(shutil.which('cc'), 'no C compiler')
class Carrier(unittest.TestCase):
    environment = {}

    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory()
        cls.program = Path(cls.build.name) / 'orchard-disk-usb'
        subprocess.run(['cc', '-O1', '-Wall', '-Wextra', '-Werror', '-pthread', '-o', str(cls.program), str(SOURCE)],
                       check=True, timeout=120)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        # A short path: Unix socket paths are limited to about 100 bytes.
        work = tempfile.TemporaryDirectory(dir='/tmp')
        self.addCleanup(work.cleanup)
        self.dir = Path(work.name)
        self.log = open(self.dir / 'log', 'wb')
        self.addCleanup(self.log.close)
        self.start()

    def start(self, **environment):
        # A stuck session is asked again after a second here, not 15.
        environment = dict(os.environ, ORCHARD_DISK_USB_STUCK='1', **self.environment, **environment)
        self.process = subprocess.Popen([str(self.program), '--test', str(self.dir)], stderr=self.log,
                                        env=environment)
        self.addCleanup(self.process.wait, 5)
        self.addCleanup(self.process.kill)
        self.wait_for(self.dir / 'socket')

    def restart(self, **environment):
        """The program again, from scratch, with ENVIRONMENT besides the class's."""
        self.process.kill()
        self.process.wait(5)
        (self.dir / 'socket').unlink()
        self.start(**environment)

    def wait_for(self, path):
        for _ in range(100):
            if path.exists():
                return
            time.sleep(0.05)
        raise AssertionError(f'{path} never appeared; log: {(self.dir / "log").read_text()}')

    def wait_for_log(self, text):
        for _ in range(100):
            if text in (self.dir / 'log').read_text():
                return
            time.sleep(0.05)
        raise AssertionError(f'{text!r} never logged; log: {(self.dir / "log").read_text()}')

    def computer(self, greeting=None):
        """A session: connects, says Hello, returns the socket and the device's Hello."""
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(sock.close)
        sock.connect(str(self.dir / 'socket'))
        sock.sendall(greeting or hello())
        return sock

    def answer(self, sock):
        data = receive(sock, 32)
        self.assertEqual(data[:4], b'ORDK')
        version, status = struct.unpack('<II', data[4:12])
        self.assertEqual(version, 1)
        self.assertEqual(data[12:16], bytes(4))
        return status, data[16:32]

    def attach(self):
        """The first session, with the kernel's side connected: (computer, kernel)."""
        computer = self.computer()
        self.wait_for(self.dir / 'nbd')
        kernel = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(kernel.close)
        kernel.connect(str(self.dir / 'nbd'))
        self.assertEqual(self.answer(computer), (ATTACHED, DISK))
        self.assertEqual((self.dir / 'run/disk').read_text(), 'test\n')
        return computer, kernel

    def test_requests_go_to_the_computer_and_answers_back(self):
        computer, kernel = self.attach()
        data = os.urandom(8192)
        kernel.sendall(request(WRITE, 7, 4096, len(data)) + data)
        self.assertEqual(receive(computer, 28 + len(data)), request(WRITE, 7, 4096, len(data)) + data)
        computer.sendall(reply(7))
        self.assertEqual(receive(kernel, 16), reply(7))
        kernel.sendall(request(READ, 8, 4096, len(data)))
        self.assertEqual(receive(computer, 28), request(READ, 8, 4096, len(data)))
        computer.sendall(reply(8) + data)
        self.assertEqual(receive(kernel, 16 + len(data)), reply(8) + data)
        # A failed read carries no data.
        kernel.sendall(request(READ, 9, 0, 4096))
        receive(computer, 28)
        computer.sendall(reply(9, 5))
        self.assertEqual(receive(kernel, 16), reply(9, 5))

    def test_oversized_trim_fails_only_that_request(self):
        computer, kernel = self.attach()
        limit = 32 << 20
        kernel.sendall(request(TRIM, 1, 0, limit + 4096))
        self.assertEqual(receive(kernel, 16), reply(1, errno.EINVAL))

        trim = request(TRIM, 2, 4096, limit)
        read = request(READ, 3, 0, 4096)
        kernel.sendall(trim + read)
        self.assertEqual(receive(computer, len(trim + read)), trim + read)
        answers = reply(2) + reply(3) + os.urandom(4096)
        computer.sendall(answers)
        self.assertEqual(receive(kernel, len(answers)), answers)

    def test_trim_error_does_not_interrupt_a_read_reply(self):
        computer, kernel = self.attach()
        data = os.urandom(2 << 20)
        kernel.sendall(request(READ, 1, 0, len(data)))
        self.assertEqual(receive(computer, 28), request(READ, 1, 0, len(data)))
        computer.sendall(reply(1) + data)
        self.assertEqual(receive(kernel, 16), reply(1))
        kernel.sendall(request(TRIM, 2, 0, SIZE))
        self.assertEqual(receive(kernel, len(data) + 16), data + reply(2, errno.EINVAL))

    def test_chunked_reply_followed_by_another_reply(self):
        computer, kernel = self.attach()
        data = bytes(range(256)) * 64
        requests = request(READ, 1, 0, len(data)) + request(FLUSH, 2)
        kernel.sendall(requests)
        self.assertEqual(receive(computer, len(requests)), requests)

        answers = reply(1) + data + reply(2)
        for start in range(0, len(answers), 8176):
            computer.sendall(answers[start:start + 8176])
        self.assertEqual(receive(kernel, len(answers)), answers)

    def test_a_read_larger_than_one_transfer(self):
        computer, kernel = self.attach()
        data = os.urandom(3 << 20)
        kernel.sendall(request(READ, 1, 0, len(data)))
        receive(computer, 28)
        computer.sendall(reply(1) + data)
        self.assertEqual(receive(kernel, 16 + len(data)), reply(1) + data)

    def test_large_messages_keep_their_session(self):
        computer, kernel = self.attach()
        data = os.urandom(512 << 10)
        kernel.sendall(request(WRITE, 1, 0, len(data)) + data)
        self.assertEqual(receive(computer, 28 + len(data)), request(WRITE, 1, 0, len(data)) + data)
        kernel.sendall(request(READ, 2, 0, len(data)))
        self.assertEqual(receive(computer, 28), request(READ, 2, 0, len(data)))
        computer.sendall(reply(1) + reply(2) + data)
        self.assertEqual(receive(kernel, 32 + len(data)), reply(1) + reply(2) + data)
        log = (self.dir / 'log').read_text()
        self.assertNotIn('gone', log)
        self.assertNotIn('session 2', log)

    def test_answers_larger_than_the_kernel_asks_for_in_every_session(self):
        computer, kernel = self.attach()
        for size in (4096, 3 << 20, 4096):
            data = os.urandom(size)
            kernel.sendall(request(READ, size, 0, size))
            receive(computer, 28)
            computer.sendall(reply(size) + data)
            self.assertEqual(receive(kernel, 16 + size), reply(size) + data)
        computer.close()
        again = self.computer()
        self.assertEqual(self.answer(again), (ATTACHED, DISK))
        data = os.urandom(3 << 20)
        kernel.sendall(request(READ, 1, 0, len(data)))
        receive(again, 28)
        again.sendall(reply(1) + data)
        self.assertEqual(receive(kernel, 16 + len(data)), reply(1) + data)

    def test_a_request_may_carry_up_to_the_protocol_limit(self):
        computer, kernel = self.attach()
        data = os.urandom(MAX_REQUEST)
        kernel.sendall(request(READ, 1, 0, MAX_REQUEST))
        self.assertEqual(receive(computer, 28), request(READ, 1, 0, MAX_REQUEST))
        computer.settimeout(30)
        computer.sendall(reply(1) + data)
        self.assertEqual(receive(kernel, 16 + MAX_REQUEST, timeout=30), reply(1) + data)
        kernel.sendall(request(READ, 2, 0, MAX_REQUEST + 1))
        self.wait_for_log('the kernel sent a malformed request')

    def test_an_answer_is_not_held_behind_a_request_going_out(self):
        computer, kernel = self.attach()
        kernel.sendall(request(READ, 1, 0, 4096))
        self.assertEqual(receive(computer, 28), request(READ, 1, 0, 4096))
        # More than the link takes while the computer isn't reading: its sender waits mid-request.
        data = os.urandom(2 << 20)
        kernel.sendall(request(WRITE, 2, 0, len(data)) + data)
        self.assertEqual(receive(computer, 28), request(WRITE, 2, 0, len(data)))
        answer = os.urandom(4096)
        computer.sendall(reply(1) + answer)
        self.assertEqual(receive(kernel, 16 + 4096, timeout=1), reply(1) + answer)
        self.assertEqual(receive(computer, len(data)), data)
        computer.sendall(reply(2))
        self.assertEqual(receive(kernel, 16), reply(2))

    def test_an_answer_while_its_request_is_still_going_out(self):
        computer, kernel = self.attach()
        data = os.urandom(2 << 20)
        kernel.sendall(request(WRITE, 3, 0, len(data)) + data)
        self.assertEqual(receive(computer, 28), request(WRITE, 3, 0, len(data)))
        computer.sendall(reply(3))
        self.assertEqual(receive(kernel, 16, timeout=1), reply(3))
        self.assertEqual(receive(computer, len(data)), data)
        kernel.sendall(request(READ, 4, 0, 4096))
        self.assertEqual(receive(computer, 28), request(READ, 4, 0, 4096))
        answer = os.urandom(4096)
        computer.sendall(reply(4) + answer)
        self.assertEqual(receive(kernel, 16 + 4096), reply(4) + answer)
        self.assertIsNone(self.process.poll())

    def test_what_follows_an_answer_with_no_room_is_not_taken_for_a_hello(self):
        self.restart(ORCHARD_DISK_USB_NO_ROOM_ONCE='1')
        computer, kernel = self.attach()
        size = 1 << 20
        kernel.sendall(request(READ, 1, 0, size))
        self.assertEqual(receive(computer, 28), request(READ, 1, 0, size))
        computer.sendall(reply(1))
        self.assertTrue(self.closed_by_the_device(computer), (self.dir / 'log').read_text())
        self.assertIn(f'no memory for a {size}-byte answer', (self.dir / 'log').read_text())
        # The rest of the answer, as the computer still sends it on USB: bytes that read as a Hello.
        computer.sendall(hello(version=2))
        computer.close()
        again = self.computer()
        self.assertEqual(self.answer(again), (ATTACHED, DISK))
        self.assertEqual(receive(again, 28), request(READ, 1, 0, size))
        data = os.urandom(size)
        again.sendall(reply(1) + data)
        self.assertEqual(receive(kernel, 16 + size), reply(1) + data)
        self.assertNotIn('not a disk Hello', (self.dir / 'log').read_text())

    def test_a_request_answered_before_its_sender_reaches_the_link(self):
        self.restart(ORCHARD_DISK_USB_LATE_SENDER_ONCE='1')
        computer, kernel = self.attach()
        computer.close()
        kernel.sendall(request(READ, 5, 0, 4096))
        self.wait_for_log('request 5 waits for its answer')
        # The new session sends it again and has its answer while its sender still waits.
        again = self.computer()
        self.assertEqual(self.answer(again), (ATTACHED, DISK))
        self.assertEqual(receive(again, 28), request(READ, 5, 0, 4096))
        data = os.urandom(4096)
        again.sendall(reply(5) + data)
        self.assertEqual(receive(kernel, 16 + 4096), reply(5) + data)
        # Its sender doesn't send it once more: the next thing out is the next request.
        kernel.sendall(request(FLUSH, 6))
        self.assertEqual(receive(again, 28), request(FLUSH, 6))
        again.sendall(reply(6))
        self.assertEqual(receive(kernel, 16), reply(6))
        self.assertIsNone(self.process.poll())

    def test_requests_owed_when_the_link_drops_are_sent_again(self):
        computer, kernel = self.attach()
        data = os.urandom(4096)
        kernel.sendall(request(WRITE, 1, 0, 4096) + data + request(READ, 2, 0, 4096))
        receive(computer, 28 + 4096 + 28)
        computer.close()
        # Asked while there is no computer: kept, sent once it is back.
        kernel.sendall(request(FLUSH, 3))
        time.sleep(0.2)
        again = self.computer()
        self.assertEqual(self.answer(again), (ATTACHED, DISK))
        expected = request(WRITE, 1, 0, 4096) + data + request(READ, 2, 0, 4096) + request(FLUSH, 3)
        self.assertEqual(receive(again, len(expected)), expected)
        again.sendall(reply(1) + reply(2) + data + reply(3))
        self.assertEqual(receive(kernel, 16 * 3 + 4096), reply(1) + reply(2) + data + reply(3))

    def test_an_answer_cut_off_is_asked_again(self):
        computer, kernel = self.attach()
        kernel.sendall(request(READ, 4, 0, 8192))
        receive(computer, 28)
        computer.sendall(reply(4) + b'x' * 100)
        time.sleep(0.1)
        computer.close()
        again = self.computer()
        self.answer(again)
        self.assertEqual(receive(again, 28), request(READ, 4, 0, 8192))
        data = os.urandom(8192)
        again.sendall(reply(4) + data)
        self.assertEqual(receive(kernel, 16 + 8192), reply(4) + data)

    def closed_by_the_device(self, sock, timeout=5):
        """True once the device ends the session: the computer's read sees the link end."""
        sock.settimeout(timeout)
        try:
            return sock.recv(1) == b''
        except (ConnectionResetError, socket.timeout):
            return False

    def test_a_lost_answer_makes_the_device_ask_for_a_new_session(self):
        computer, kernel = self.attach()
        kernel.sendall(request(READ, 6, 0, 4096))
        self.assertEqual(receive(computer, 28), request(READ, 6, 0, 4096))
        # The answer never arrives. The computer waits for more requests; without the device
        # ending the session, both would wait for ever.
        self.assertTrue(self.closed_by_the_device(computer), (self.dir / 'log').read_text())
        self.assertIn('asking it for a new session', (self.dir / 'log').read_text())
        computer.close()
        again = self.computer()
        self.assertEqual(self.answer(again), (ATTACHED, DISK))
        self.assertEqual(receive(again, 28), request(READ, 6, 0, 4096))
        data = os.urandom(4096)
        again.sendall(reply(6) + data)
        self.assertEqual(receive(kernel, 16 + 4096), reply(6) + data)

    def test_an_answer_for_nothing_owed_ends_the_session_for_the_computer_too(self):
        computer, kernel = self.attach()
        kernel.sendall(request(FLUSH, 1))
        receive(computer, 28)
        computer.sendall(reply(99))
        self.assertTrue(self.closed_by_the_device(computer, timeout=1))
        computer.close()
        again = self.computer()
        self.answer(again)
        self.assertEqual(receive(again, 28), request(FLUSH, 1))
        again.sendall(reply(1))
        self.assertEqual(receive(kernel, 16), reply(1))

    def test_a_quiet_disk_keeps_its_session(self):
        computer, kernel = self.attach()
        kernel.sendall(request(FLUSH, 1))
        receive(computer, 28)
        computer.sendall(reply(1))
        self.assertEqual(receive(kernel, 16), reply(1))
        # Nothing owed: no reason to end it, however long it is quiet.
        self.assertFalse(self.closed_by_the_device(computer, timeout=3))
        kernel.sendall(request(FLUSH, 2))
        self.assertEqual(receive(computer, 28), request(FLUSH, 2))

    def test_another_disk_or_size_is_refused(self):
        # One session at a time, as on USB, where a new one ends the last.
        self.attach()[0].close()
        other = self.computer(hello(disk=b'\xff' * 16))
        self.assertEqual(self.answer(other), (OTHER_DISK, DISK))
        other.close()
        bigger = self.computer(hello(size=SIZE * 2))
        self.assertEqual(self.answer(bigger), (OTHER_SIZE, DISK))

    def test_a_disk_of_partial_blocks_or_another_version_is_not_attached(self):
        odd = self.computer(hello(size=SIZE + 100))
        self.assertEqual(self.answer(odd)[0], NOT_ATTACHED)
        odd.close()
        newer = self.computer(hello(version=2))
        self.assertEqual(self.answer(newer)[0], NOT_ATTACHED)
        self.assertFalse((self.dir / 'run/disk').exists())

    def test_detaching_needs_no_answer_and_keeps_running(self):
        computer, kernel = self.attach()
        kernel.sendall(request(DISC, 5))
        self.assertEqual(receive(computer, 28), request(DISC, 5))
        time.sleep(0.2)
        self.assertIsNone(self.process.poll())


class ShortOfMemory(Carrier):
    """Every test again, with the link failing as FunctionFS does on fragmented memory (ENOMEM):
    for every transfer larger than two pages, and every other one besides. The carrier sends and
    takes messages in pieces that fit and tries a failed transfer again, in the same session."""
    environment = {'ORCHARD_DISK_USB_SHORT_OF_MEMORY': '1'}

    def test_large_messages_keep_their_session(self):
        super().test_large_messages_keep_their_session()
        self.assertIn('no memory for a USB transfer right now', (self.dir / 'log').read_text())


if __name__ == '__main__':
    unittest.main()

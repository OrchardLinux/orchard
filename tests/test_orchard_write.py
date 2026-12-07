# SPDX-License-Identifier: MIT
"""Compile and execute the installer's block-image writer."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "boot/initramfs/recovery/orchard-write.c"
BLOCK = 4096

ZSTD_HEADER = r"""
#ifndef TEST_ZSTD_H
#define TEST_ZSTD_H
#include <stddef.h>
typedef struct ZSTD_DStream_s ZSTD_DStream;
typedef struct { const void *src; size_t size; size_t pos; } ZSTD_inBuffer;
typedef struct { void *dst; size_t size; size_t pos; } ZSTD_outBuffer;
size_t ZSTD_DStreamInSize(void);
ZSTD_DStream *ZSTD_createDStream(void);
size_t ZSTD_initDStream(ZSTD_DStream *stream);
size_t ZSTD_decompressStream(ZSTD_DStream *stream, ZSTD_outBuffer *out, ZSTD_inBuffer *in);
unsigned ZSTD_isError(size_t code);
const char *ZSTD_getErrorName(size_t code);
#endif
"""

ZSTD_STUB = r"""
#include <stdlib.h>
#include <string.h>
#include "zstd.h"
struct ZSTD_DStream_s { int unused; };
size_t ZSTD_DStreamInSize(void) { return 128 * 1024; }
ZSTD_DStream *ZSTD_createDStream(void) { return calloc(1, sizeof(ZSTD_DStream)); }
size_t ZSTD_initDStream(ZSTD_DStream *stream) { (void)stream; return 0; }
size_t ZSTD_decompressStream(ZSTD_DStream *stream, ZSTD_outBuffer *out, ZSTD_inBuffer *in)
{
    (void)stream;
    size_t input = in->size - in->pos;
    size_t output = out->size - out->pos;
    size_t take = input < output ? input : output;
    memcpy((unsigned char *)out->dst + out->pos, (const unsigned char *)in->src + in->pos, take);
    in->pos += take;
    out->pos += take;
    return 0;
}
unsigned ZSTD_isError(size_t code) { (void)code; return 0; }
const char *ZSTD_getErrorName(size_t code) { (void)code; return "test stub"; }
"""

FAULTS = r"""
#define _GNU_SOURCE
#include <errno.h>
#include <pthread.h>
#include <stdlib.h>
#include <sys/types.h>
#include <unistd.h>

static unsigned long pwrite_calls;
static unsigned long pread_calls;
static unsigned long fsync_calls;

static int fail(const char *name, unsigned long call)
{
    const char *raw = getenv(name);
    if (!raw || !*raw)
        return 0;
    char *end = NULL;
    unsigned long selected = strtoul(raw, &end, 10);
    return end && !*end && selected == call;
}

ssize_t orchard_test_pwrite(int fd, const void *data, size_t size, off_t offset)
{
    if (fail("ORCHARD_WRITE_TEST_FAIL_PWRITE_AT", ++pwrite_calls)) {
        errno = EIO;
        return -1;
    }
    return pwrite(fd, data, size, offset);
}

ssize_t orchard_test_pread(int fd, void *data, size_t size, off_t offset)
{
    if (fail("ORCHARD_WRITE_TEST_FAIL_PREAD_AT", ++pread_calls)) {
        errno = EIO;
        return -1;
    }
    return pread(fd, data, size, offset);
}

int orchard_test_fsync(int fd)
{
    if (fail("ORCHARD_WRITE_TEST_FAIL_FSYNC_AT", ++fsync_calls)) {
        errno = EIO;
        return -1;
    }
    return fsync(fd);
}

int orchard_test_pthread_create(pthread_t *thread, const pthread_attr_t *attributes,
                                void *(*start)(void *), void *argument)
{
    if (fail("ORCHARD_WRITE_TEST_FAIL_PTHREAD_CREATE", 1))
        return EAGAIN;
    return pthread_create(thread, attributes, start, argument);
}
"""


class OrchardWrite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.build.cleanup)
        directory = Path(cls.build.name)
        (directory / "zstd.h").write_text(ZSTD_HEADER)
        (directory / "zstd-stub.c").write_text(ZSTD_STUB)
        (directory / "faults.c").write_text(FAULTS)
        faults = directory / "faults.o"
        cls.writer = directory / "orchard-write"
        subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-c",
                        directory / "faults.c", "-o", faults], check=True)
        subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-pthread",
                        "-I", directory, "-Dpwrite=orchard_test_pwrite", "-Dpread=orchard_test_pread",
                        "-Dfsync=orchard_test_fsync", "-Dpthread_create=orchard_test_pthread_create",
                        SOURCE, directory / "zstd-stub.c", faults, "-o", cls.writer], check=True)

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name)

    def run_writer(self, payload, initial=None, resume=True, env=None, expected_sha=None,
                   declared_bytes=None, map_text=None, target_bytes=None):
        target = self.directory / "target"
        target.write_bytes(bytes(len(payload) if target_bytes is None else target_bytes)
                           if initial is None else initial)
        map_path = self.directory / "root.map"
        self.assertEqual(len(payload) % BLOCK, 0)
        map_path.write_text(map_text if map_text is not None else f"0 {len(payload) // BLOCK}\n")
        sha = expected_sha or hashlib.sha256(payload).hexdigest()
        command = [self.writer]
        if resume:
            command.append("--resume")
        command.extend([target, map_path,
                        str(len(payload) if declared_bytes is None else declared_bytes), sha])
        result = subprocess.run(command, input=payload, capture_output=True,
                                env={**os.environ, **(env or {})}, timeout=20)
        return result, target

    def test_blank_target_writes_every_mapped_byte(self):
        payload = b"A" * BLOCK + b"B" * BLOCK + b"C" * BLOCK
        result, target = self.run_writer(payload)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        report = json.loads(result.stdout)
        self.assertEqual(report["bytes"], len(payload))
        self.assertTrue({"compared_bytes", "skipped_bytes", "written_bytes", "read_ops",
                         "write_ops", "flushes", "total_s", "read_s", "write_s",
                         "flush_s"}.issubset(report))
        self.assertEqual((report["compared_bytes"], report["skipped_bytes"], report["written_bytes"]),
                         (len(payload), 0, len(payload)))
        self.assertGreaterEqual(report["read_ops"], 1)
        self.assertGreaterEqual(report["write_ops"], 1)
        self.assertEqual(report["flushes"], 1)
        self.assertEqual(target.read_bytes(), payload)

    def test_partial_match_skips_blocks_and_bounds_changed_runs(self):
        payload = b"A" * BLOCK + b"B" * BLOCK + b"C" * BLOCK + b"D" * BLOCK
        initial = b"A" * BLOCK + bytes(BLOCK) + b"C" * BLOCK + bytes(BLOCK)
        result, target = self.run_writer(payload, initial)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        report = json.loads(result.stdout)
        self.assertEqual((report["compared_bytes"], report["skipped_bytes"], report["written_bytes"]),
                         (len(payload), 2 * BLOCK, 2 * BLOCK))
        self.assertEqual(report["write_ops"], 2)
        self.assertEqual(target.read_bytes(), payload)

    def test_a_map_boundary_inside_one_decoder_piece_keeps_stream_order(self):
        payload = b"A" * (3 * BLOCK) + b"B" * (5 * BLOCK)
        result, target = self.run_writer(payload, map_text="2 3\n10 5\n", target_bytes=15 * BLOCK)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        expected = bytes(2 * BLOCK) + payload[:3 * BLOCK] + bytes(5 * BLOCK) + payload[3 * BLOCK:]
        self.assertEqual(target.read_bytes(), expected)

    def test_a_decoder_piece_boundary_inside_one_map_range_keeps_stream_order(self):
        payload = bytes((block % 251 for block in range((4 << 20) + 2 * BLOCK)))
        blocks = len(payload) // BLOCK
        result, target = self.run_writer(payload, map_text=f"1 {blocks}\n", target_bytes=len(payload) + BLOCK)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertEqual(target.read_bytes(), bytes(BLOCK) + payload)

    def test_changed_runs_are_limited_to_64_kib(self):
        payload = b"x" * (17 * BLOCK)
        result, target = self.run_writer(payload)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        report = json.loads(result.stdout)
        self.assertEqual(report["written_bytes"], len(payload))
        self.assertEqual(report["write_ops"], 2)
        self.assertEqual(target.read_bytes(), payload)

    def test_identical_retry_performs_no_writes(self):
        payload = b"complete".ljust(3 * BLOCK, b"!")
        result, target = self.run_writer(payload, payload)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        report = json.loads(result.stdout)
        self.assertEqual((report["compared_bytes"], report["skipped_bytes"], report["written_bytes"],
                          report["write_ops"]), (len(payload), len(payload), 0, 0))
        self.assertEqual(target.read_bytes(), payload)

    def test_original_mode_still_writes_without_comparing(self):
        payload = b"fresh".ljust(2 * BLOCK, b".")
        result, target = self.run_writer(payload, resume=False)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        report = json.loads(result.stdout)
        self.assertEqual((report["compared_bytes"], report["skipped_bytes"], report["written_bytes"]),
                         (0, 0, len(payload)))
        self.assertEqual(target.read_bytes(), payload)

    def test_write_failure_is_reported(self):
        payload = b"write".ljust(BLOCK, b".")
        result, _ = self.run_writer(payload, env={"ORCHARD_WRITE_TEST_FAIL_PWRITE_AT": "1"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"write failed", result.stderr)

    def test_comparison_read_failure_is_reported(self):
        payload = b"read".ljust(BLOCK, b".")
        result, _ = self.run_writer(payload, env={"ORCHARD_WRITE_TEST_FAIL_PREAD_AT": "1"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"comparison read failed", result.stderr)

    def test_decoder_thread_creation_failure_is_reported(self):
        payload = b"thread".ljust(BLOCK, b".")
        result, _ = self.run_writer(payload, env={"ORCHARD_WRITE_TEST_FAIL_PTHREAD_CREATE": "1"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"starting decoder thread failed", result.stderr)

    def test_checkpoint_failure_stops_before_success(self):
        payload = b"x" * (16 << 20)
        result, _ = self.run_writer(payload, env={"ORCHARD_WRITE_TEST_FAIL_FSYNC_AT": "1"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"checkpoint flush failed", result.stderr)
        self.assertEqual(result.stdout, b"")

    def test_checkpoint_and_final_flushes_are_reported(self):
        payload = b"x" * (16 << 20)
        result, _ = self.run_writer(payload)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertEqual(json.loads(result.stdout)["flushes"], 2)

    def test_stream_length_remains_mandatory(self):
        payload = b"length".ljust(BLOCK, b".")
        result, _ = self.run_writer(payload, declared_bytes=len(payload) + 1)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"stream differs", result.stderr)

    def test_stream_hash_remains_mandatory(self):
        payload = b"hash".ljust(BLOCK, b".")
        result, _ = self.run_writer(payload, expected_sha="0" * 64)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"stream differs", result.stderr)

    def test_bytes_is_a_strict_unsigned_decimal_integer(self):
        payload = b"bytes".ljust(BLOCK, b".")
        for value in ("", "-1", "+1", "1x", "18446744073709551616"):
            with self.subTest(value=value):
                result, _ = self.run_writer(payload, declared_bytes=value)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"BYTES is not an unsigned decimal integer", result.stderr)

    def test_map_numbers_and_trailing_text_are_strict(self):
        payload = b"map".ljust(BLOCK, b".")
        cases = ("0x 1\n", "0\n", "0 1 extra\n", "0 1\ntrailing", "18446744073709551616 1\n")
        for text in cases:
            with self.subTest(text=text):
                result, _ = self.run_writer(payload, map_text=text)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"map contains malformed numbers", result.stderr)

    def test_overflowing_map_ranges_are_rejected(self):
        payload = b"range".ljust(BLOCK, b".")
        cases = ("18446744073709551615 2\n", f"{(1 << 64) // BLOCK} 1\n")
        for text in cases:
            with self.subTest(text=text):
                result, _ = self.run_writer(payload, map_text=text)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"map range overflows", result.stderr)

    def test_a_map_range_outside_the_target_is_rejected(self):
        payload = b"target".ljust(BLOCK, b".")
        result, _ = self.run_writer(payload, map_text="1 1\n", target_bytes=BLOCK)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"map range is outside the target", result.stderr)


if __name__ == "__main__":
    unittest.main()

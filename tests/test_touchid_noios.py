"""Offline tests for the no-iOS Touch ID runtime stack (runtime/touchid-noios)."""
import hashlib
import importlib.machinery
import importlib.util
import io
import os
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
RT = ROOT / "runtime" / "touchid-noios"
CC = shutil.which("gcc") or shutil.which("cc")

GUID_EFI = bytes([0x28, 0x73, 0x2a, 0xc1, 0x1f, 0xf8, 0xd2, 0x11,
                  0xba, 0x4b, 0x00, 0xa0, 0xc9, 0x3e, 0xc9, 0x3b])
GUID_XBOOTLDR = bytes([0xff, 0xc2, 0x13, 0xbc, 0xe6, 0x59, 0x62, 0x42,
                       0xa3, 0x52, 0xb2, 0x75, 0xfd, 0x6f, 0x71, 0x72])
GUID_LINUX_FS = bytes([0xaf, 0x3d, 0xc6, 0x0f, 0x83, 0x84, 0x72, 0x47,
                       0x8e, 0x79, 0x3d, 0x69, 0xd8, 0x47, 0x7d, 0xe4])
GUID_LINUX_ARM64 = bytes([0x45, 0xb0, 0x21, 0xb9, 0xf0, 0x1d, 0xc3, 0x41,
                          0xaf, 0x44, 0x4c, 0x6f, 0x28, 0x0d, 0x3f, 0xae])
GUID_LINUX_SWAP = bytes([0x6d, 0xfd, 0x57, 0x06, 0xab, 0xa4, 0xc4, 0x43,
                         0x84, 0xe5, 0x09, 0x33, 0xc8, 0x4b, 0x4f, 0x4f])
GUID_LINUX_HOME = bytes([0xe1, 0xc7, 0x3a, 0x93, 0xb4, 0x2e, 0x13, 0x4f,
                         0xb8, 0x44, 0x0e, 0x14, 0xe2, 0xae, 0xf9, 0x15])
GUID_LINUX_VAR = bytes([0x16, 0xb0, 0x21, 0x4d, 0x34, 0xb5, 0xc2, 0x45,
                        0xa9, 0xfb, 0x5c, 0x16, 0xe0, 0x91, 0xfd, 0x2d])
GUID_LINUX_LVM = bytes([0x79, 0xd3, 0xd6, 0xe6, 0x07, 0xf5, 0xc2, 0x44,
                        0xa2, 0x3c, 0x23, 0x8f, 0x2a, 0x3d, 0xf9, 0x28])
GUID_LINUX_LUKS = bytes([0xcb, 0x7c, 0x7d, 0xca, 0xed, 0x63, 0x53, 0x4c,
                         0x86, 0x1c, 0x17, 0x42, 0x53, 0x60, 0x59, 0xcc])
GUID_APFS = bytes([0xef, 0x57, 0x34, 0x7c, 0x00, 0x00, 0xaa, 0x11,
                   0xaa, 0x11, 0x00, 0x30, 0x65, 0x43, 0xec, 0xac])
GUID_HFS = bytes([0x00, 0x53, 0x46, 0x48, 0x00, 0x00, 0xaa, 0x11,
                  0xaa, 0x11, 0x00, 0x30, 0x65, 0x43, 0xec, 0xac])
GUID_UNKNOWN = bytes([0x11] * 16)

ALL_ALLOWED_GUIDS = [
    GUID_EFI,
    GUID_XBOOTLDR,
    GUID_LINUX_FS,
    GUID_LINUX_ARM64,
    GUID_LINUX_SWAP,
    GUID_LINUX_HOME,
    GUID_LINUX_VAR,
    GUID_LINUX_LVM,
    GUID_LINUX_LUKS,
]


def load_script_module(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def make_gpt_image(
    path: Path,
    parts,
    sector=4096,
    total_sectors=64,
    corrupt_backup=False,
    part_payloads=None,
    mbr_mode="protective",
    pri_ent_lba=None,
    bak_ent_lba=None,
    first_usable_override=None,
    last_usable_override=None,
):
    img = bytearray(sector * total_sectors)
    if mbr_mode == "protective":
        struct.pack_into("<B3sB3sII", img, 446, 0x00, b"\x00\x02\x00", 0xEE,
                         b"\xff\xff\xff", 1, min(total_sectors - 1, 0xFFFFFFFF))
        img[510] = 0x55
        img[511] = 0xAA
    elif mbr_mode == "protective-max":
        struct.pack_into("<B3sB3sII", img, 446, 0x00, b"\x00\x02\x00", 0xEE,
                         b"\xff\xff\xff", 1, 0xFFFFFFFF)
        img[510] = 0x55
        img[511] = 0xAA
    elif mbr_mode == "no-sig":
        struct.pack_into("<B3sB3sII", img, 446, 0x00, b"\x00\x02\x00", 0xEE,
                         b"\xff\xff\xff", 1, min(total_sectors - 1, 0xFFFFFFFF))
    elif mbr_mode == "non-protective":
        struct.pack_into("<B3sB3sII", img, 446, 0x80, b"\x00\x02\x00", 0x83,
                         b"\xff\xff\xff", 1, min(total_sectors - 1, 0xFFFFFFFF))
        img[510] = 0x55
        img[511] = 0xAA
    elif mbr_mode == "hybrid":
        struct.pack_into("<B3sB3sII", img, 446, 0x00, b"\x00\x02\x00", 0xEE,
                         b"\xff\xff\xff", 1, 10)
        struct.pack_into("<B3sB3sII", img, 446 + 16, 0x00, b"\x00\x02\x00", 0x83,
                         b"\xff\xff\xff", 11, 10)
        img[510] = 0x55
        img[511] = 0xAA

    num_entries = 128
    ent_size = 128
    entries = bytearray(num_entries * ent_size)
    for idx, (guid, first_lba, last_lba) in enumerate(parts):
        off = idx * ent_size
        entries[off:off + 16] = guid
        entries[off + 16:off + 32] = bytes([(idx + 1) & 0xff] * 16)
        struct.pack_into("<QQQ", entries, off + 32, first_lba, last_lba, 0)

    ent_crc = zlib.crc32(entries) & 0xFFFFFFFF
    ent_sectors = (len(entries) + sector - 1) // sector
    disk_guid = bytes([0x42] * 16)

    p_lba = 2 if pri_ent_lba is None else pri_ent_lba
    b_lba = (total_sectors - 1 - ent_sectors) if bak_ent_lba is None else bak_ent_lba
    f_use = (2 + ent_sectors) if first_usable_override is None else first_usable_override
    l_use = (total_sectors - 2 - ent_sectors) if last_usable_override is None else last_usable_override

    def build_hdr(cur_lba, bak_lba, ent_lba):
        hdr = bytearray(92)
        hdr[0:8] = b"EFI PART"
        struct.pack_into("<IIII", hdr, 8, 0x00010000, 92, 0, 0)
        struct.pack_into("<QQQQ", hdr, 24, cur_lba, bak_lba, f_use, l_use)
        hdr[56:72] = disk_guid
        struct.pack_into("<QIII", hdr, 72, ent_lba, num_entries, ent_size, ent_crc)
        crc = zlib.crc32(hdr) & 0xFFFFFFFF
        struct.pack_into("<I", hdr, 16, crc)
        return hdr

    img[sector:sector + 92] = build_hdr(1, total_sectors - 1, p_lba)
    img[p_lba * sector:p_lba * sector + len(entries)] = entries

    bak_hdr = build_hdr(total_sectors - 1, 1, b_lba)
    if corrupt_backup:
        bak_hdr[16] ^= 0xFF
    img[(total_sectors - 1) * sector:(total_sectors - 1) * sector + 92] = bak_hdr
    img[b_lba * sector:b_lba * sector + len(entries)] = entries

    if part_payloads:
        for lba, offset, data in part_payloads:
            pos = lba * sector + offset
            img[pos:pos + len(data)] = data

    path.write_bytes(img)


def der_len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def der_tlv(tag: int, body: bytes) -> bytes:
    return bytes([tag]) + der_len(len(body)) + body


def der_uint_bytes(v: int) -> bytes:
    if v == 0:
        return b"\x00"
    b = v.to_bytes((v.bit_length() + 7) // 8, "big")
    if b[0] & 0x80:
        b = b"\x00" + b
    return b


def der_int(v: int) -> bytes:
    return der_tlv(0x02, der_uint_bytes(v))


def make_art_der(
    main_c: int,
    c0=100,
    c1=200,
    c2=300,
    c3=400,
    im4m_hash=None,
    extra_octets=b"",
    subcounters=None,
    raw_main_bytes=None,
) -> bytes:
    if im4m_hash is None:
        im4m_hash = hashlib.sha1(b"test-im4m").digest()
    if subcounters is None:
        subcounters = [(0xc0, der_uint_bytes(c0)), (0xc1, der_uint_bytes(c1)),
                       (0xc2, der_uint_bytes(c2)), (0xc3, der_uint_bytes(c3))]
    set_body = b"".join(der_tlv(tag, val) for tag, val in subcounters)
    main_tlv = der_tlv(0x02, raw_main_bytes) if raw_main_bytes is not None else der_int(main_c)
    inner = (
        main_tlv +
        der_tlv(0x04, im4m_hash) +
        der_tlv(0x04, extra_octets) +
        der_tlv(0x04, b"") +
        der_tlv(0x31, set_body)
    )
    return der_tlv(0x30, der_int(0) + der_tlv(0x30, inner) + der_tlv(0x04, b"\xaa" * 32))


def make_art_exact_len(main_c: int, target_len: int, **kwargs) -> bytes:
    base = make_art_der(main_c, extra_octets=b"", **kwargs)
    # Iteratively size extra_octets until exact DER length matches target_len.
    pad = max(0, target_len - len(base))
    for _ in range(8):
        tok = make_art_der(main_c, extra_octets=b"P" * pad, **kwargs)
        diff = target_len - len(tok)
        if diff == 0:
            return tok
        pad += diff
    raise AssertionError(f"could not construct ART of exact length {target_len}")


def nvram_escape(data: bytes) -> bytes:
    out = bytearray()
    i = 0
    while i < len(data):
        if data[i] in (0x00, 0xff):
            b = data[i]
            run = 0
            while i < len(data) and data[i] == b and run < 0x7f:
                run += 1
                i += 1
            out.append(0xff)
            out.append((0x80 if b == 0xff else 0x00) | run)
        else:
            out.append(data[i])
            i += 1
    return bytes(out)


class TouchIDNoIOSScripts(unittest.TestCase):
    def test_python_scripts_compile_without_pycache(self):
        pycache = RT / "__pycache__"
        had_pycache = pycache.exists()
        for name in ("orchard-touchid-boot", "orchard-touchid-save", "sksmsg.py"):
            src = (RT / name).read_text(encoding="utf-8")
            compile(src, str(RT / name), "exec")
        if not had_pycache:
            self.assertFalse(pycache.exists(), "compile() must not create __pycache__")

    def test_sksmsg_self_test(self):
        mod = load_script_module("orchard_sksmsg_mod", RT / "sksmsg.py")
        mod.self_test()

    def test_systemd_units_and_udev_rule(self):
        keeper = (RT / "orchard-art-keeper.service").read_text(encoding="utf-8")
        self.assertIn("Type=notify", keeper)
        self.assertIn("Conflicts=shutdown.target", keeper)
        self.assertIn("Before=shutdown.target fprintd.service", keeper)
        self.assertIn("RequiresMountsFor=/var/lib/orchard-sep", keeper)
        self.assertIn("TimeoutStopSec=35", keeper)
        self.assertIn('Environment="ART_ALLOW=c1 c3"', keeper)
        self.assertIn("art-keeper serve /var/lib/orchard-sep/art-store 0", keeper)
        self.assertFalse(keeper.endswith("\n\n"), "no trailing blank line")

        boot = (RT / "orchard-touchid-boot.service").read_text(encoding="utf-8")
        self.assertIn("Before=fprintd.service", boot)
        self.assertIn("RequiresMountsFor=/var/lib/orchard-sep", boot)
        self.assertNotIn("display-manager.service", boot)

        save_unit = (RT / "orchard-touchid-save.service").read_text(encoding="utf-8")
        self.assertIn("ExecStart=/usr/lib/orchard-touchid/orchard-touchid-save", save_unit)
        self.assertIn("Restart=on-failure", save_unit)
        self.assertIn("RestartSec=3", save_unit)
        self.assertIn("RestartPreventExitStatus=2", save_unit)
        self.assertIn("StartLimitIntervalSec=0", save_unit)
        self.assertNotIn("RemainAfterExit=yes", save_unit)

        udev = (RT / "90-orchard-touchid-save.rules").read_text(encoding="utf-8")
        self.assertIn('ENV{SEP_BIO_CATACOMB_DIRTY}=="1"', udev)
        self.assertIn('RUN+="/usr/bin/systemctl --no-block start orchard-touchid-save.service"', udev)

    def test_biometrics_container_atomic_write_and_tamper(self):
        save_mod = load_script_module("orchard_touchid_save_mod", RT / "orchard-touchid-save")
        boot_mod = load_script_module("orchard_touchid_boot_mod", RT / "orchard-touchid-boot")

        self.assertEqual(save_mod.BLOB_MAX, 65536)
        self.assertEqual(save_mod.IDS_SIZE, 440)

        ids = struct.pack("<II", 1, 0) + bytes(432)
        blob = b"LTFC" + b"\x01\x02\x03\x04" * 20
        packed = save_mod.pack_biometrics(ids, blob)
        u_ids, u_blob = boot_mod.unpack_biometrics(packed)
        self.assertEqual(u_ids, ids)
        self.assertEqual(u_blob, blob)

        # Single-bit tamper must fail SHA-256 verification
        tampered = bytearray(packed)
        tampered[-1] ^= 0x01
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            boot_mod.unpack_biometrics(bytes(tampered))

        # Private directory + atomic write permissions
        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td) / "state"
            pdir.mkdir(mode=0o700)
            os.chmod(pdir, 0o700)
            dst = pdir / "biometrics.bin"
            save_mod.atomic_write_private(dst, packed)
            self.assertEqual(dst.read_bytes(), packed)
            self.assertEqual(dst.stat().st_mode & 0o777, 0o600)

            # Insecure 0755 directory must be refused
            os.chmod(pdir, 0o755)
            with self.assertRaisesRegex(RuntimeError, "insecure permissions"):
                save_mod.atomic_write_private(dst, packed)

            # Unrestored/blocked store (capacity=0) MUST NOT clear biometrics.bin!
            os.chmod(pdir, 0o700)
            save_mod.atomic_write_private(pdir / "catacomb.bin", blob)
            save_mod.atomic_write_private(pdir / "identities.bin", ids)
            orig_open = save_mod.open_sep_bio_retry
            orig_ioctl = save_mod.fcntl.ioctl
            try:
                dummy_r0, dummy_w0 = os.pipe()
                os.close(dummy_w0)
                save_mod.open_sep_bio_retry = lambda dev, deadline: dummy_r0

                def unrestored_ioctl(fd, req, buf, mut=False):
                    if req == save_mod.SEP_BIO_GET_INFO:
                        buf[:16] = struct.pack("<IIII", 1, 1, 0, 0)  # capacity=0 (restoring/blocked)
                        return 0
                    raise AssertionError("should stop before IDENTITIES_GET when capacity=0")

                save_mod.fcntl.ioctl = unrestored_ioctl
                dfd = save_mod.open_private_dir(pdir)
                try:
                    with self.assertRaisesRegex(RuntimeError, "not live"):
                        save_mod.persist_from_device(dfd)
                finally:
                    os.close(dfd)
                self.assertTrue((pdir / "biometrics.bin").is_file())
                self.assertTrue((pdir / "catacomb.bin").is_file())

                # Live store (sensor_present=1, capacity=3) with count=0 durably unlinks files
                dummy_r, dummy_w = os.pipe()
                os.close(dummy_w)
                save_mod.open_sep_bio_retry = lambda dev, deadline: dummy_r

                def live_empty_ioctl(fd, req, buf, mut=False):
                    if req == save_mod.SEP_BIO_GET_INFO:
                        buf[:16] = struct.pack("<IIII", 1, 1, 0, 3)
                        return 0
                    if req == save_mod.SEP_BIO_A9_IDENTITIES_GET:
                        buf[:4] = struct.pack("<I", 0)
                        return 0
                    raise AssertionError(f"unexpected ioctl {req:#x}")

                save_mod.fcntl.ioctl = live_empty_ioctl
                dfd = save_mod.open_private_dir(pdir)
                try:
                    cnt, ln = save_mod.persist_from_device(dfd)
                finally:
                    os.close(dfd)
                self.assertEqual((cnt, ln), (0, 0))
                self.assertFalse((pdir / "biometrics.bin").exists())
                self.assertFalse((pdir / "catacomb.bin").exists())
                self.assertFalse((pdir / "identities.bin").exists())
            finally:
                save_mod.open_sep_bio_retry = orig_open
                save_mod.fcntl.ioctl = orig_ioctl

    def test_extract_nvram_art_and_exact_hash_field(self):
        boot_mod = load_script_module("orchard_touchid_boot_mod2", RT / "orchard-touchid-boot")
        im4m = b"test-im4m-bytes"
        im4m_hash = hashlib.sha1(im4m).digest()
        good_art = make_art_der(40000, im4m_hash=im4m_hash)

        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            nv = tdp / "nvram"

            # Valid escaped entry
            nv.write_bytes(b"foo=bar\x00com.apple.System.sep.art=" + nvram_escape(good_art) + b"\x00")
            self.assertEqual(boot_mod.extract_nvram_art(nv, im4m), good_art)

            # Missing key
            nv.write_bytes(b"foo=bar\x00")
            with self.assertRaises(SystemExit):
                boot_mod.extract_nvram_art(nv, im4m)

            # Duplicate key
            entry = b"com.apple.System.sep.art=" + nvram_escape(good_art) + b"\x00"
            nv.write_bytes(entry + entry)
            with self.assertRaises(SystemExit):
                boot_mod.extract_nvram_art(nv, im4m)

            # Unterminated entry (no NUL) -> clean SystemExit, not raw ValueError
            nv.write_bytes(b"com.apple.System.sep.art=" + nvram_escape(good_art))
            with self.assertRaises(SystemExit):
                boot_mod.extract_nvram_art(nv, im4m)

            # Non-DER starting with 0x30
            nv.write_bytes(b"com.apple.System.sep.art=\x30\x05notdr\x00")
            with self.assertRaises(SystemExit):
                boot_mod.extract_nvram_art(nv, im4m)

            # Spoofed hash in extra OCTET STRING while actual ticket hash differs -> refused!
            wrong_hash = hashlib.sha1(b"other-im4m").digest()
            spoofed_art = make_art_der(40000, im4m_hash=wrong_hash,
                                       extra_octets=b"\x04\x14" + im4m_hash)
            nv.write_bytes(b"com.apple.System.sep.art=" + nvram_escape(spoofed_art) + b"\x00")
            with self.assertRaises(SystemExit):
                boot_mod.extract_nvram_art(nv, im4m)

    def test_restore_or_allow_fresh_fail_closed(self):
        save_mod = load_script_module("orchard_touchid_save_mod2", RT / "orchard-touchid-save")
        boot_mod = load_script_module("orchard_touchid_boot_mod3", RT / "orchard-touchid-boot")

        ids = struct.pack("<II", 1, 0) + bytes(432)
        blob = b"LTFC" + b"\x11\x22\x33\x44" * 20
        packed = save_mod.pack_biometrics(ids, blob)

        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            state_dir = tdp / "state"
            mesa_dir = tdp / "mesa"
            state_dir.mkdir(mode=0o700)
            os.chmod(state_dir, 0o700)
            mesa_dir.mkdir()
            fresh_file = mesa_dir / "enroll-fresh-allow"

            # 1. Pristine install -> writes enroll-fresh-allow and returns False
            dfd = boot_mod.open_private_dir(state_dir)
            try:
                restored = boot_mod.restore_or_allow_fresh(
                    dfd, mesa_dir, wait_quiet=lambda: None,
                    open_bio=lambda _: (_ for _ in ()).throw(AssertionError("should not open bio")),
                )
            finally:
                os.close(dfd)
            self.assertFalse(restored)
            self.assertEqual(fresh_file.read_text(), "1\n")
            fresh_file.unlink()

            # 2. Valid biometrics.bin -> calls ioctls, returns True, does NOT touch enroll-fresh-allow
            save_mod.atomic_write_private(state_dir / "biometrics.bin", packed)
            calls = []
            dummy_r, dummy_w = os.pipe()
            os.close(dummy_w)

            def fake_ioctl(fd, req, arg):
                calls.append((req, len(arg)))
                return 0

            dfd = boot_mod.open_private_dir(state_dir)
            try:
                restored = boot_mod.restore_or_allow_fresh(
                    dfd, mesa_dir, wait_quiet=lambda: None,
                    open_bio=lambda _: dummy_r, ioctl_fn=fake_ioctl,
                )
            finally:
                os.close(dfd)
            self.assertTrue(restored)
            self.assertEqual(len(calls), 3)
            self.assertFalse(fresh_file.exists())

            # 3. Failed ioctl during 0x55 -> MUST fail closed and NEVER write enroll-fresh-allow
            dummy_r2, dummy_w2 = os.pipe()
            os.close(dummy_w2)

            def failing_ioctl(fd, req, arg):
                raise OSError(5, "EIO")

            dfd = boot_mod.open_private_dir(state_dir)
            try:
                with self.assertRaises(SystemExit):
                    boot_mod.restore_or_allow_fresh(
                        dfd, mesa_dir, wait_quiet=lambda: None,
                        open_bio=lambda _: dummy_r2, ioctl_fn=failing_ioctl,
                    )
            finally:
                os.close(dfd)
            self.assertFalse(fresh_file.exists())
            self.assertTrue((state_dir / "biometrics.bin").is_file())

            # 4. Corrupt biometrics.bin -> fails closed, no enroll-fresh-allow
            bad = bytearray(packed)
            bad[-1] ^= 0xFF
            save_mod.atomic_write_private(state_dir / "biometrics.bin", bytes(bad))
            dfd = boot_mod.open_private_dir(state_dir)
            try:
                with self.assertRaises(SystemExit):
                    boot_mod.restore_or_allow_fresh(dfd, mesa_dir, wait_quiet=lambda: None)
            finally:
                os.close(dfd)
            self.assertFalse(fresh_file.exists())
            (state_dir / "biometrics.bin").unlink()

            # 5. Incomplete legacy pair (catacomb.bin without identities.bin) -> fails closed
            save_mod.atomic_write_private(state_dir / "catacomb.bin", blob)
            dfd = boot_mod.open_private_dir(state_dir)
            try:
                with self.assertRaises(SystemExit):
                    boot_mod.restore_or_allow_fresh(dfd, mesa_dir, wait_quiet=lambda: None)
            finally:
                os.close(dfd)
            self.assertFalse(fresh_file.exists())

    def test_sks_exchange_rejects_err_bad_digest_and_unsigned(self):
        boot_mod = load_script_module("orchard_touchid_boot_mod4", RT / "orchard-touchid-boot")
        S = boot_mod.S

        def make_reply(sel, body, st=0, flags=0, corrupt_digest=False, empty_img=False):
            if empty_img:
                w = struct.unpack("<Q", struct.pack("<BBBbHH", S.EP_SKS, sel | 0x80, 1, st, 0, 0))[0]
                return struct.pack("<QiI", w, 0, 0)
            h = bytearray(S.HDR)
            struct.pack_into("<IQI", h, 0x10, 2, 1, flags)
            h[:16] = S.digest(h, body)
            if corrupt_digest:
                h[0] ^= 0xFF
            img = S.u32(S.HDR) + bytes(h) + body
            w = struct.unpack("<Q", struct.pack("<BBBbHH", S.EP_SKS, sel | 0x80, 1, st, 0, len(img)))[0]
            return struct.pack("<QiI", w, 0, len(img)) + img

        with tempfile.TemporaryDirectory() as td:
            sep = Path(td)
            rawx = sep / "rawx"
            sel, body = S.set_env()

            # Kernel rawx errno != 0 -> clean SystemExit (not ValueError)
            orig_write = boot_mod.write_bytes
            try:
                boot_mod.write_bytes = lambda p, d: None
                rawx.write_bytes(struct.pack("<QiI", 0, -110, 0))
                with self.assertRaises(SystemExit):
                    boot_mod.sks_exchange(sep, "set_env", sel, body, 2, 0, wait_quiet=lambda: None)

                # Bad digest -> rejected
                rawx.write_bytes(make_reply(sel, S.u32(0), corrupt_digest=True))
                with self.assertRaises(SystemExit):
                    boot_mod.sks_exchange(sep, "set_env", sel, body, 2, 0, wait_quiet=lambda: None)

                # Unsigned reply (flags=1 -> digest_ok=None) -> rejected
                rawx.write_bytes(make_reply(sel, S.u32(0), flags=1))
                with self.assertRaises(SystemExit):
                    boot_mod.sks_exchange(sep, "set_env", sel, body, 2, 0, wait_quiet=lambda: None)

                # Status-0 empty image -> rejected
                rawx.write_bytes(make_reply(sel, b"", st=0, empty_img=True))
                with self.assertRaises(SystemExit):
                    boot_mod.sks_exchange(sep, "set_env", sel, body, 2, 0, wait_quiet=lambda: None)

                # Valid signed reply -> accepted
                rawx.write_bytes(make_reply(sel, S.u32(0), st=0))
                st, info, fields = boot_mod.sks_exchange(sep, "set_env", sel, body, 2, 0, wait_quiet=lambda: None)
                self.assertEqual(st, 0)
                self.assertTrue(info["digest_ok"])
                self.assertEqual(fields["version"], 0)

                # copy_keybag reply must NEVER log the secret keybag bytes
                secret_bag = b"DATA-SUPER-SECRET-KEYBAG-BYTES-0123456789"
                copy_sel, copy_body = S.copy_keybag(1)
                rawx.write_bytes(make_reply(copy_sel, S.u32(0) + S.blob(secret_bag), st=0))
                buf_out = io.StringIO()
                buf_err = io.StringIO()
                with redirect_stdout(buf_out), redirect_stderr(buf_err):
                    st, info, fields = boot_mod.sks_exchange(
                        sep, "copy_keybag", copy_sel, copy_body, 2, 0, wait_quiet=lambda: None
                    )
                self.assertEqual(fields["keybag"], secret_bag)
                self.assertNotIn("SUPER-SECRET", buf_out.getvalue())
                self.assertNotIn("SUPER-SECRET", buf_err.getvalue())
                self.assertIn(f"keybag_len={len(secret_bag)}", buf_out.getvalue())
            finally:
                boot_mod.write_bytes = orig_write

            # --init-keybag must fail non-zero when SEP/Mesa drivers are absent (without mounting debugfs)
            orig_sep, orig_mesa, orig_sensor = boot_mod.SEP, boot_mod.MESA, boot_mod.SENSOR
            orig_run = boot_mod.subprocess.run
            try:
                boot_mod.SEP = sep / "no-sep"
                boot_mod.MESA = sep / "no-mesa"
                boot_mod.SENSOR = sep / "no-sensor"
                boot_mod.subprocess.run = lambda *a, **kw: (_ for _ in ()).throw(AssertionError("must not mount"))
                # Create sep/no-sep parent stub only so mount branch isn't reached via is_mount, or stub SEP.exists
                boot_mod.SEP.mkdir()
                with self.assertRaises(SystemExit) as ctx:
                    boot_mod.main(["--init-keybag"])
                self.assertNotEqual(ctx.exception.code, 0)
            finally:
                boot_mod.SEP, boot_mod.MESA, boot_mod.SENSOR = orig_sep, orig_mesa, orig_sensor
                boot_mod.subprocess.run = orig_run


@unittest.skipUnless(sys.platform == "linux" and CC, "Linux and C compiler required")
class TouchIDNoIOSBinaries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.tmp = Path(cls._tmp.name)
        cls.guard = cls.tmp / "noios-guard"
        cls.keeper = cls.tmp / "art-keeper"
        for src, out in (("noios-guard.c", cls.guard), ("art-keeper.c", cls.keeper)):
            subprocess.check_call([
                CC, "-Wall", "-Wextra", "-Werror", "-O1", "-std=gnu11",
                "-o", str(out), str(RT / src),
            ])

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _write_save_state(self, sep: Path, der: bytes, req: int, *,
                          pending=1, stored=1, overflow=0, valid=1,
                          replied=0, aborted=0):
        (sep / "arts-save").write_bytes(der.ljust(16384, b"\x00"))
        (sep / "arts-save-reject").write_text("")
        (sep / "arts-save-status").write_text(
            f"pending={pending} stored={stored} overflow={overflow} last_valid={valid} "
            f"last_exported=0 last_raw_len=16384 last_der_len={len(der)} "
            f"requests={req} faults=0 reply_attempted=0 reply_sent={replied} "
            f"aborted={aborted} reply_ret=0\n"
        )

    def test_makefile_install_and_uninstall(self):
        stage = self.tmp / "install-stage"
        build_copy = self.tmp / "rt-copy"
        shutil.copytree(RT, build_copy)
        subprocess.check_call(["make", "-C", str(build_copy), "install", f"DESTDIR={stage}"])
        expected = [
            stage / "usr/lib/orchard-touchid/noios-guard",
            stage / "usr/lib/orchard-touchid/art-keeper",
            stage / "usr/lib/orchard-touchid/orchard-touchid-boot",
            stage / "usr/lib/orchard-touchid/orchard-touchid-save",
            stage / "usr/lib/orchard-touchid/sksmsg.py",
            stage / "usr/lib/systemd/system/orchard-art-keeper.service",
            stage / "usr/lib/systemd/system/orchard-touchid-boot.service",
            stage / "usr/lib/systemd/system/orchard-touchid-save.service",
            stage / "usr/lib/udev/rules.d/90-orchard-touchid-save.rules",
        ]
        for p in expected:
            self.assertTrue(p.is_file(), f"missing installed file {p}")
        subprocess.check_call(["make", "-C", str(build_copy), "uninstall", f"DESTDIR={stage}"])
        for p in expected:
            self.assertFalse(p.exists(), f"uninstall left {p}")

    def test_noios_guard_allowlist_and_layout(self):
        # Regular file without --allow-file must be refused
        good = self.tmp / "linux-only.img"
        make_gpt_image(good, [(GUID_EFI, 10, 14), (GUID_LINUX_FS, 15, 30)])
        res = subprocess.run([str(self.guard), str(good)], capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("regular file", res.stderr)

        # Symlink must be refused even with --allow-file
        sym = self.tmp / "linux-only-link.img"
        sym.symlink_to(good)
        res = subprocess.run([str(self.guard), "--allow-file", str(sym)], capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)

        # Every allowlisted GUID (including corrected Linux LVM 0xF507) -> ALLOW
        all_parts = [(g, 10 + i * 2, 11 + i * 2) for i, g in enumerate(ALL_ALLOWED_GUIDS)]
        all_img = self.tmp / "all-allowed.img"
        make_gpt_image(all_img, all_parts)
        res = subprocess.run([str(self.guard), "--allow-file", str(all_img)],
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("ALLOW", res.stdout)

        # 512-byte sector GPT -> ALLOW
        gpt512 = self.tmp / "gpt512.img"
        make_gpt_image(gpt512, [(GUID_LINUX_FS, 40, 80)], sector=512, total_sectors=128)
        res = subprocess.run([str(self.guard), "--allow-file", "--sector-size", "512", str(gpt512)],
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

        # Protective MBR with 0xFFFFFFFF size on a small (<2^32 LBA) disk -> ALLOW
        mbr_max = self.tmp / "mbr-max.img"
        make_gpt_image(mbr_max, [(GUID_LINUX_FS, 15, 30)], mbr_mode="protective-max")
        res = subprocess.run([str(self.guard), "--allow-file", str(mbr_max)],
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

        # Free space containing stale NXSB must STILL be allowed (no free-space scan)
        stale_free = self.tmp / "stale-free.img"
        make_gpt_image(stale_free, [(GUID_LINUX_FS, 15, 30)], part_payloads=[(40, 32, b"NXSB")])
        res = subprocess.run([str(self.guard), "--allow-file", str(stale_free)],
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

        # Fail-closed rejections
        cases = [
            ("apfs.img", dict(parts=[(GUID_APFS, 10, 30)])),
            ("hfs.img", dict(parts=[(GUID_HFS, 10, 30)])),
            ("unknown.img", dict(parts=[(GUID_UNKNOWN, 10, 30)])),
            ("empty.img", dict(parts=[])),
            ("corrupt-bak.img", dict(parts=[(GUID_LINUX_FS, 10, 30)], corrupt_backup=True)),
            ("nxsb-in-part.img", dict(parts=[(GUID_LINUX_FS, 10, 30)], part_payloads=[(10, 32, b"NXSB")])),
            ("hfs-in-part.img", dict(parts=[(GUID_LINUX_FS, 10, 30)], part_payloads=[(10, 1024, b"H+")])),
            ("overlap.img", dict(parts=[(GUID_EFI, 10, 20), (GUID_LINUX_FS, 20, 30)])),
            ("mbr-no-sig.img", dict(parts=[(GUID_LINUX_FS, 10, 30)], mbr_mode="no-sig")),
            ("mbr-non-prot.img", dict(parts=[(GUID_LINUX_FS, 10, 30)], mbr_mode="non-protective")),
            ("mbr-hybrid.img", dict(parts=[(GUID_LINUX_FS, 10, 30)], mbr_mode="hybrid")),
            ("shared-array.img", dict(parts=[(GUID_LINUX_FS, 10, 30)], pri_ent_lba=2, bak_ent_lba=2)),
            ("pri-arr-in-usable.img", dict(parts=[(GUID_LINUX_FS, 10, 30)], pri_ent_lba=6, first_usable_override=6)),
            ("bak-arr-in-usable.img", dict(parts=[(GUID_LINUX_FS, 10, 30)], bak_ent_lba=50, last_usable_override=55)),
        ]
        for name, kwargs in cases:
            with self.subTest(case=name):
                p = self.tmp / name
                make_gpt_image(p, **kwargs)
                res = subprocess.run([str(self.guard), "--allow-file", str(p)],
                                     capture_output=True, text=True)
                self.assertNotEqual(res.returncode, 0, f"{name} should be refused")

    def test_art_keeper_continuous_multi_save_rejects_c0_and_hash(self):
        # Directly reproduces Council B1: ONE `art-keeper serve <store> 2` process
        # handling SAVE #1 (valid) followed by same-length bad SAVE #2 (c0 move or hash change).
        for scenario in ("c0_change", "hash_change"):
            with self.subTest(scenario=scenario):
                base = self.tmp / f"multi-{scenario}"
                base.mkdir()
                store = base / "store"
                sep = base / "sep"
                sep.mkdir()
                init_der = base / "init.der"
                h1 = hashlib.sha1(b"im4m-a").digest()
                h2 = hashlib.sha1(b"im4m-b").digest()
                init_der.write_bytes(make_art_der(40000, c0=500, c1=100, c2=200, c3=300, im4m_hash=h1))
                subprocess.check_call([str(self.keeper), "bootstrap", "--allow-volatile",
                                       "--expect-hash", h1.hex(), str(store), str(init_der)])

                # Idle status initially; also verify systemd NOTIFY_SOCKET READY=1
                (sep / "arts-save-status").write_text(
                    "pending=0 stored=0 overflow=0 last_valid=0 last_exported=0 "
                    "last_raw_len=0 last_der_len=0 requests=0 faults=0 "
                    "reply_attempted=0 reply_sent=0 aborted=0 reply_ret=0\n"
                )
                (sep / "arts-save-reject").write_text("")

                sock_path = base / "notify.sock"
                srv = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
                srv.bind(str(sock_path))
                srv.settimeout(5.0)
                try:
                    env = {
                        "ART_SEP": str(sep),
                        "ART_ALLOW": "c1 c3",
                        "NOTIFY_SOCKET": str(sock_path),
                        "PATH": "/usr/bin:/bin",
                    }
                    proc = subprocess.Popen(
                        [str(self.keeper), "serve", "--allow-volatile", str(store), "2"],
                        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    )
                    ready_msg, _ = srv.recvfrom(64)
                    self.assertEqual(ready_msg, b"READY=1")

                    # `current` must succeed even while `serve` holds .lock
                    cur_live = subprocess.run(
                        [str(self.keeper), "current", "--allow-volatile",
                         "--expect-hash", h1.hex(), str(store)],
                        capture_output=True, text=True, check=True,
                    )
                    self.assertEqual(Path(cur_live.stdout.strip()).name, "art-40000.der")

                    # Feed valid SAVE #1 (40000 -> 40001, c1 moves)
                    der1 = make_art_der(40001, c0=500, c1=40001, c2=200, c3=300, im4m_hash=h1)
                    self._write_save_state(sep, der1, req=1)
                    deadline = time.monotonic() + 5.0
                    while time.monotonic() < deadline:
                        if (sep / "arts-save-reject").read_text().strip() == "saved 1":
                            break
                        time.sleep(0.02)
                    self.assertEqual((sep / "arts-save-reject").read_text().strip(), "saved 1")
                    self.assertEqual((store / "state").read_text().strip(), "acked 40001 1")

                    # Feed same-length BAD SAVE #2 to the SAME running process
                    if scenario == "c0_change":
                        der2 = make_art_der(40002, c0=501, c1=40001, c2=200, c3=300, im4m_hash=h1)
                    else:
                        der2 = make_art_der(40002, c0=500, c1=40002, c2=200, c3=300, im4m_hash=h2)
                    self.assertEqual(len(der2), len(der1))
                    self._write_save_state(sep, der2, req=2)

                    out, err = proc.communicate(timeout=10)
                    self.assertNotEqual(proc.returncode, 0, f"bad SAVE #2 was accepted: stdout={out}")
                    if scenario == "c0_change":
                        self.assertIn("subcounter 0xc0 may not move", err)
                    else:
                        self.assertIn("ticket hash changed", err)
                    self.assertEqual((sep / "arts-save-reject").read_text().strip(), "")
                    self.assertFalse((store / "art-40002.der").exists())
                finally:
                    srv.close()

    def test_art_keeper_4096_boundary_canonical_der_and_tag0(self):
        base = self.tmp / "bounds"
        base.mkdir()
        store = base / "store"
        sep = base / "sep"
        sep.mkdir()

        # Exact 4096-byte token must bootstrap, current, and serve cleanly
        tok4096 = make_art_exact_len(40000, 4096, c0=10, c1=40000, c2=30, c3=40)
        self.assertEqual(len(tok4096), 4096)
        init4096 = base / "init4096.der"
        init4096.write_bytes(tok4096)
        subprocess.check_call([str(self.keeper), "bootstrap", "--allow-volatile", str(store), str(init4096)])
        cur = subprocess.run([str(self.keeper), "current", "--allow-volatile", str(store)],
                             capture_output=True, text=True, check=True)
        self.assertEqual(Path(cur.stdout.strip()).name, "art-40000.der")

        tok4096_next = make_art_exact_len(40001, 4096, c0=10, c1=40001, c2=30, c3=40)
        self.assertEqual(len(tok4096_next), 4096)
        self._write_save_state(sep, tok4096_next, req=1)
        env = {"ART_SEP": str(sep), "ART_ALLOW": "c1 c3", "PATH": "/usr/bin:/bin"}
        res = subprocess.run([str(self.keeper), "serve", "--allow-volatile", str(store), "1"],
                             env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(res.returncode, 0, res.stderr)
        cur2 = subprocess.run([str(self.keeper), "current", "--allow-volatile", str(store)],
                              capture_output=True, text=True, check=True)
        self.assertEqual(Path(cur2.stdout.strip()).name, "art-40001.der")

        # 4097-byte token must be refused by bootstrap and serve
        tok4097 = make_art_exact_len(40002, 4097, c0=10, c1=40002, c2=30, c3=40)
        self.assertEqual(len(tok4097), 4097)
        bad_init = base / "init4097.der"
        bad_init.write_bytes(tok4097)
        res = subprocess.run([str(self.keeper), "bootstrap", "--allow-volatile", str(base / "s4097"), str(bad_init)],
                             capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)

        self._write_save_state(sep, tok4097, req=2)
        res = subprocess.run([str(self.keeper), "serve", "--allow-volatile", str(store), "1"],
                             env=env, capture_output=True, text=True, timeout=10)
        self.assertNotEqual(res.returncode, 0)

        # Non-minimal DER integer (00 01) in main counter or unchanged subcounter must be refused
        nonmin_main = base / "nonmin-main.der"
        nonmin_main.write_bytes(make_art_der(1, raw_main_bytes=b"\x00\x01"))
        res = subprocess.run([str(self.keeper), "bootstrap", "--allow-volatile", str(base / "s-nm1"), str(nonmin_main)],
                             capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)

        nonmin_sub = base / "nonmin-sub.der"
        nonmin_sub.write_bytes(make_art_der(1, subcounters=[(0xc0, b"\x00\x01")]))
        res = subprocess.run([str(self.keeper), "bootstrap", "--allow-volatile", str(base / "s-nm2"), str(nonmin_sub)],
                             capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)

        # Refused tag 0x00 must NOT return success sentinel 0!
        store0 = base / "store-tag0"
        sep0 = base / "sep-tag0"
        sep0.mkdir()
        init0 = base / "init-tag0.der"
        init0.write_bytes(make_art_der(10, subcounters=[(0x00, der_uint_bytes(1)), (0xc1, der_uint_bytes(2))]))
        subprocess.check_call([str(self.keeper), "bootstrap", "--allow-volatile", str(store0), str(init0)])
        bad_tag0 = make_art_der(11, subcounters=[(0x00, der_uint_bytes(2)), (0xc1, der_uint_bytes(2))])
        self._write_save_state(sep0, bad_tag0, req=1)
        res = subprocess.run([str(self.keeper), "serve", "--allow-volatile", str(store0), "1"],
                             env={"ART_SEP": str(sep0), "ART_ALLOW": "c1", "PATH": "/usr/bin:/bin"},
                             capture_output=True, text=True, timeout=10)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("subcounter 0x00", res.stderr)

        # Volatile tmpfs rejection (without --allow-volatile)
        if Path("/dev/shm").is_dir() and os.access("/dev/shm", os.W_OK):
            with tempfile.TemporaryDirectory(dir="/dev/shm") as shm_td:
                shm_store = Path(shm_td) / "store"
                res = subprocess.run([str(self.keeper), "bootstrap", str(shm_store), str(init0)],
                                     capture_output=True, text=True)
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("volatile", res.stderr)

    def test_art_keeper_recovery_rollback_guard_and_sigterm_drain(self):
        base = self.tmp / "recovery"
        base.mkdir()
        store = base / "store"
        sep = base / "sep"
        sep.mkdir()

        d40000 = make_art_der(40000, c0=500, c1=100, c2=200, c3=300)
        d40001 = make_art_der(40001, c0=500, c1=40001, c2=200, c3=300)
        f40000 = base / "d40000.der"
        f40000.write_bytes(d40000)

        # Bootstrap initial store
        subprocess.check_call([str(self.keeper), "bootstrap", "--allow-volatile", str(store), str(f40000)])

        # Re-bootstrapping an initialized store must be refused
        res = subprocess.run([str(self.keeper), "bootstrap", "--allow-volatile", str(store), str(f40000)],
                             capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)

        # Orphan art-40001.der (left by power loss before 'answering' state write) with different
        # bytes must be cleaned on serve startup so a reissued 40001 SAVE succeeds (Opus M-A).
        orphan_40001 = make_art_der(40001, c0=500, c1=100, c2=200, c3=40001)
        (store / "art-40001.der").write_bytes(orphan_40001)
        os.chmod(store / "art-40001.der", 0o600)

        # Advance to 40001 (different bytes from orphan: c1 moved instead of c3)
        self._write_save_state(sep, d40001, req=1)
        env = {"ART_SEP": str(sep), "ART_ALLOW": "c1 c3", "PATH": "/usr/bin:/bin"}
        subprocess.check_call([str(self.keeper), "serve", "--allow-volatile", str(store), "1"], env=env)
        self.assertEqual((store / "art-40001.der").read_bytes(), d40001)

        # Even if state is missing while art-40001.der exists, bootstrap(40000) must refuse rollback!
        (store / "state").unlink()
        res = subprocess.run([str(self.keeper), "bootstrap", "--allow-volatile", str(store), str(f40000)],
                             capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("refusing to roll back", res.stderr)

        # Interrupted first bootstrap (only art-40000.der, identical bytes, no state) succeeds
        store_interrupted = base / "store-interrupted"
        store_interrupted.mkdir(mode=0o700)
        os.chmod(store_interrupted, 0o700)
        (store_interrupted / "art-40000.der").write_bytes(d40000)
        os.chmod(store_interrupted / "art-40000.der", 0o600)
        subprocess.check_call([str(self.keeper), "bootstrap", "--allow-volatile",
                               str(store_interrupted), str(f40000)])

        # Crash recovery from 'answering': same pending SAVE 40001 must reconcile cleanly
        (store / "state").write_text("answering 40001 1\n")
        os.chmod(store / "state", 0o600)
        # Also drop a stale temp file to verify cleanup on startup
        stale_tmp = store / ".state.tmp.99999.1"
        stale_tmp.write_text("stale")
        self._write_save_state(sep, d40001, req=1)
        res = subprocess.run([str(self.keeper), "serve", "--allow-volatile", str(store), "1"],
                             env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("SAVED-RECOVERED", res.stdout)
        self.assertEqual((sep / "arts-save-reject").read_text().strip(), "saved 1")
        self.assertEqual((store / "state").read_text().strip(), "acked 40001 1")
        self.assertFalse(stale_tmp.exists())

        # overflow=1 and aborted=1 must fail closed without acking
        for flag in ("overflow", "aborted"):
            self._write_save_state(sep, d40001, req=2, **{flag: 1})
            res = subprocess.run([str(self.keeper), "serve", "--allow-volatile", str(store), "1"],
                                 env=env, capture_output=True, text=True, timeout=10)
            self.assertNotEqual(res.returncode, 0)
            self.assertEqual((sep / "arts-save-reject").read_text().strip(), "")

        # SIGTERM drain: send SIGTERM while idle -> exits 0 cleanly
        (sep / "arts-save-status").write_text(
            "pending=0 stored=0 overflow=0 last_valid=0 last_exported=0 "
            "last_raw_len=0 last_der_len=0 requests=1 faults=0 "
            "reply_attempted=0 reply_sent=1 aborted=0 reply_ret=0\n"
        )
        proc = subprocess.Popen(
            [str(self.keeper), "serve", "--allow-volatile", str(store), "0"],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        line = proc.stdout.readline()
        self.assertIn("READY", line)
        proc.send_signal(signal.SIGTERM)
        out, err = proc.communicate(timeout=5)
        self.assertEqual(proc.returncode, 0, err)


if __name__ == "__main__":
    unittest.main()

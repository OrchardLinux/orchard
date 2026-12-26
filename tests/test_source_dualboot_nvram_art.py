"""Kernel-source ASan/UBSan tests for T7000 dual-boot scoped NVRAM ART.

Named `test_source_*.py` so OrchardLinux/linux PR CI discovers and runs these
tests automatically when `ORCHARD_KERNEL_SOURCE` points at a kernel tree.
"""
import os
import shutil
import tempfile
import unittest

try:
    import test_dualboot_nvram_art as dualboot_art
except ImportError:
    from tests import test_dualboot_nvram_art as dualboot_art


class DualBootKernelSourceTests(unittest.TestCase):
    def _require_kernel_tree(self):
        if not dualboot_art.LINUX_TREE:
            self.skipTest(
                "kernel source not configured "
                "(set ORCHARD_KERNEL_SOURCE or LINUX_TREE)"
            )
        if not os.path.isfile(dualboot_art.ASP_C):
            self.fail(
                f"kernel tree configured ({dualboot_art.LINUX_TREE}) "
                f"but {dualboot_art.ASP_C} is missing"
            )
        if not os.path.isfile(dualboot_art.ASP_HDR):
            self.skipTest(
                f"kernel tree ({dualboot_art.LINUX_TREE}) predates "
                "drivers/block/asp-nvram-art.h"
            )
        if not shutil.which("gcc"):
            self.skipTest("gcc not available on PATH")

    def test_01_kernel_nvram_core(self):
        self._require_kernel_tree()
        with tempfile.TemporaryDirectory(prefix="dualboot_art_test_") as tmpdir:
            dualboot_art._run_kernel_nvram_core(tmpdir)

    def test_02_sep_arts_core_fault_state(self):
        self._require_kernel_tree()
        with tempfile.TemporaryDirectory(prefix="dualboot_art_test_") as tmpdir:
            dualboot_art._run_sep_arts_core_fault_state(tmpdir)

    def test_03_asp_cmd_allowed(self):
        self._require_kernel_tree()
        with tempfile.TemporaryDirectory(prefix="dualboot_art_test_") as tmpdir:
            dualboot_art._run_asp_cmd_allowed(tmpdir)


if __name__ == "__main__":
    unittest.main()

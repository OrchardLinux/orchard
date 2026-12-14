"""distributions.toml: the systems the Orchard app offers, published with
every build."""
import re
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


ARCHITECTURES = {"aarch64", "armv7"}


def check_architectures(test, d):
    """Both architectures, or the ones listed and a reason for each other: never silent."""
    if "architectures" not in d:
        test.assertNotIn("unavailable", d)
        return
    has = d["architectures"]
    test.assertTrue(has)
    test.assertEqual(len(has), len(set(has)))
    test.assertTrue(set(has) <= ARCHITECTURES)
    test.assertEqual(set(d.get("unavailable", {})), ARCHITECTURES - set(has))
    for line in d.get("unavailable", {}).values():
        test.assertTrue(line.strip())


class DistributionsTest(unittest.TestCase):
    def setUp(self):
        self.data = tomllib.loads((ROOT / "distributions.toml").read_text())

    def test_every_system_is_complete_and_listed_once(self):
        self.assertEqual(self.data["schema"], 1)
        # Current and former ids alike name one system only.
        ids = [i for d in self.data["distribution"] for i in [d["id"], *d.get("formerly", [])]]
        self.assertEqual(len(ids), len(set(ids)))
        for d in self.data["distribution"]:
            with self.subTest(d["id"]):
                self.assertRegex(d["id"], r"^[a-z0-9-]+$")
                self.assertTrue(d["name"].strip())
                self.assertRegex(d["repository"], r"^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$")
                # At least one channel, or it couldn't be installed; the
                # first is the default. Each names the orchard it gets.
                names = [c["name"] for c in d["channels"]]
                self.assertTrue(names)
                self.assertEqual(len(names), len(set(names)))
                self.assertTrue(set(names) <= {"stable", "dev", "edge"})
                for c in d["channels"]:
                    self.assertTrue(set(c) <= {"name", "orchard"})
                    self.assertIn(c.get("orchard", "dev"), {"dev", "latest"})
                if "tags" in d:
                    # A tag prefix of the repository's releases; releases
                    # only, so no edge or dev channel.
                    self.assertRegex(d["tags"], r"^[A-Za-z0-9._-]+$")
                    self.assertEqual(set(names), {"stable"})
                for former in d.get("formerly", []):
                    self.assertRegex(former, r"^[a-z0-9-]+$")
                self.assertTrue(set(d) <= {"id", "formerly", "name", "repository", "channels", "tags", "architectures",
                                           "unavailable", "wordmark"})
                check_architectures(self, d)
                if "wordmark" in d:
                    self.assertTrue(d["wordmark"].strip().startswith("<svg"))

    def test_minimal_alpine_keeps_its_former_id(self):
        alpine = next(d for d in self.data["distribution"] if d["id"] == "alpine")
        self.assertEqual(alpine["formerly"], ["minimal-linux"])

    def test_a_system_for_one_architecture_says_why_not_the_other(self):
        fedora = {"architectures": ["aarch64"],
                  "unavailable": {"armv7": "Fedora has no 32-bit ARM version (Fedora 37 ended it)."}}
        check_architectures(self, fedora)
        check_architectures(self, {})
        for bad in ({"architectures": ["aarch64"]},
                    {"architectures": ["aarch64"], "unavailable": {"armv7": " "}},
                    {"architectures": ["aarch64", "aarch64"], "unavailable": {"armv7": "x"}},
                    {"architectures": ["x86_64"], "unavailable": {"armv7": "x", "aarch64": "x"}},
                    {"architectures": [], "unavailable": {"armv7": "x", "aarch64": "x"}},
                    {"architectures": ["aarch64"], "unavailable": {"armv7": "x", "aarch64": "x"}},
                    {"unavailable": {"armv7": "x"}}):
            with self.subTest(bad), self.assertRaises(AssertionError):
                check_architectures(self, bad)

    def test_the_flagship_comes_first(self):
        self.assertEqual(self.data["distribution"][0]["id"], "omarchy-a")

    def test_every_build_publishes_it_with_its_checksum(self):
        build = (ROOT / ".github/workflows/build.yml").read_text()
        self.assertIn("cp distributions.toml out/publication/", build)
        sums = next(l for l in build.splitlines() if "> SHA256SUMS" in l and "platforms.toml" in l)
        self.assertIn("./distributions.toml", sums)


if __name__ == "__main__":
    unittest.main()

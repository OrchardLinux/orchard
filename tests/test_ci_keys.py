"""Published component keys carry exact source provenance."""
import importlib.util
from pathlib import Path
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location('ci_keys_provenance', ROOT / 'ci/keys.py')
keys_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(keys_module)


class ComponentKeys(unittest.TestCase):
    def test_m1n1_revision_is_published_with_its_shared_key(self):
        revision = keys_module.m1n1_revision(ROOT)
        document = keys_module.keys(ROOT, ['apple-armv7'])
        self.assertEqual(document['shared']['m1n1']['revision'], revision)
        self.assertRegex(revision, r'^[0-9a-f]{40}$')

    def test_m1n1_revision_rejects_unpinned_or_ambiguous_locks(self):
        cases = {
            'missing': 'url=https://github.com/OrchardLinux/m1n1.git\n',
            'uppercase': 'commit=E47E023449878D4D27D049AE074644F1C807B63D\n',
            'short': 'commit=e47e0234\n',
            'duplicate': 'commit=e47e023449878d4d27d049ae074644f1c807b63d\n'
                         'commit=e47e023449878d4d27d049ae074644f1c807b63d\n',
        }
        for name, text in cases.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / 'boot/m1n1').mkdir(parents=True)
                (root / 'boot/m1n1/upstream.lock').write_text(text)
                with self.assertRaises(ValueError):
                    keys_module.m1n1_revision(root)


if __name__ == '__main__':
    unittest.main()

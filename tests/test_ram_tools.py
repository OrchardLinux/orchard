"""The RAM tools list: where each static tool goes in a RAM payload, published beside the tools."""
import contextlib
import importlib.util
import io
import re
import sys
import tempfile
from pathlib import Path
import unittest
import unittest.mock

ROOT = Path(__file__).resolve().parents[1]
RECIPE = ROOT / 'boot/initramfs/recovery'
spec = importlib.util.spec_from_file_location('check_recovery_tools', RECIPE / 'check-tools.py')
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)


def built_by_recipe():
    """The tool names build-tools-in-container puts into bin/."""
    script = (RECIPE / 'build-tools-in-container').read_text()
    names = set(re.findall(r'\$build/bin/([\w.-]+)"', script))
    for line in script.splitlines():
        if re.match(r'\s*cp ', line) and line.rstrip().endswith('"$build/bin/"'):
            names.update(Path(word).name for word in line.split()[1:-1])
    return names - {'ram-tools.toml'}


class RamTools(unittest.TestCase):
    def test_the_list_names_only_tools_the_recipe_builds(self):
        built = built_by_recipe()
        self.assertTrue({'busybox', 'dropbear', 'sfdisk', 'orchard-warm-restart'} <= built, built)
        listed = checker.ram_tools((RECIPE / 'ram-tools.toml').read_text(), built)
        self.assertEqual(listed['dropbear'], ('usr/sbin/dropbear', 0o755))
        self.assertEqual(listed['dropbearkey'], ('usr/bin/dropbearkey', 0o755))
        self.assertEqual(listed['orchard-warm-restart'], ('usr/sbin/orchard-warm-restart', 0o755))
        # BusyBox has a place of its own; the installer's tools stay out of RAM payloads.
        self.assertFalse({'busybox', 'orchard-write', 'orchard-install-usb'} & set(listed))

    def test_the_build_checks_and_publishes_the_list(self):
        script = (RECIPE / 'build-tools-in-container').read_text()
        self.assertIn('--ram-tools "$recipe/ram-tools.toml"', script)
        self.assertIn('cp "$recipe/ram-tools.toml" "$build/bin/ram-tools.toml"', script)
        contract = (ROOT / 'producers/contract.toml').read_text()
        self.assertIn('"boot/initramfs/recovery/ram-tools.toml"', contract)

    def test_bad_lists_are_refused(self):
        built = {'a', 'b'}
        for text, message in (
                ('schema = 2\n[tools.a]\npath = "usr/sbin/a"\nmode = 0o755\n', 'schema'),
                ('schema = 1\n', 'no \\[tools'),
                ('schema = 1\n[tools.c]\npath = "usr/sbin/c"\nmode = 0o755\n', 'not built'),
                ('schema = 1\n[tools.a]\npath = "usr/sbin/a"\n', 'path and mode'),
                ('schema = 1\n[tools.a]\npath = "../a"\nmode = 0o755\n', 'plain relative'),
                ('schema = 1\n[tools.a]\npath = "/usr/a"\nmode = 0o755\n', 'plain relative'),
                ('schema = 1\n[tools.a]\npath = "a"\nmode = 0o755\n', 'plain relative'),
                ('schema = 1\n[tools.a]\npath = "usr/a"\nmode = 0o644\n', 'executable mode'),
                ('schema = 1\n[tools.a]\npath = "usr/a"\nmode = 0o4755\n', 'executable mode'),
                ('schema = 1\n[tools.a]\npath = "usr/a"\nmode = 0o755\n'
                 '[tools.b]\npath = "usr/a"\nmode = 0o755\n', 'named twice')):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, message):
                checker.ram_tools(text, built)

    def test_the_command_refuses_a_list_naming_a_tool_not_given(self):
        # The ELF check is the other tests'; here only the list is checked.
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            listing = directory / 'ram-tools.toml'
            listing.write_text('schema = 1\n[tools.missing]\npath = "usr/sbin/missing"\nmode = 0o755\n')
            tool = directory / 'busybox'
            tool.write_bytes(b'')
            with unittest.mock.patch.object(checker, 'check'), \
                    unittest.mock.patch.object(sys, 'argv', ['check-tools.py', '--arch', 'arm64',
                                                             '--ram-tools', str(listing), str(tool)]), \
                    contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exited:
                checker.main()
            self.assertEqual(exited.exception.code, 1)


class ExampleTools(unittest.TestCase):
    """Every RAM example names the static tools it carries, from the RAM tools list."""

    def test_every_example_names_tools_the_list_has(self):
        import tomllib
        catalog = set(tomllib.loads((RECIPE / 'ram-tools.toml').read_text())['tools'])
        examples = sorted(path.parent for path in (ROOT / 'examples').glob('*/init'))
        self.assertTrue(examples)
        for example in examples:
            with self.subTest(example=example.name):
                project = example / 'orchard.toml'
                self.assertTrue(project.is_file(), f'{example.name} has no orchard.toml')
                payload = tomllib.loads(project.read_text()).get('payload', {})
                tools = payload.get('tools')
                self.assertIsInstance(tools, list, f'{example.name}: [payload] tools = [...] names its tools')
                self.assertEqual(len(tools), len(set(tools)), tools)
                self.assertFalse(set(tools) - catalog, f'not in ram-tools.toml: {set(tools) - catalog}')
                # The USB session helper (on by default) starts Dropbear.
                if payload.get('transport', True):
                    self.assertTrue({'dropbear', 'dropbearkey'} <= set(tools), tools)


if __name__ == '__main__':
    unittest.main()

"""Guard against rebuilding the same artifacts in a single workflow."""
from pathlib import Path
import re
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


def job(document, name):
    match = re.search(r'^  ' + re.escape(name) + r':\n(.*?)(?=^  [\w-]+:\n|\Z)', document, re.M | re.S)
    if match is None:
        raise AssertionError('Missing job: ' + name)
    return match.group(1)


class CIEfficiency(unittest.TestCase):
    def test_recipes_build_from_the_checkout_without_a_package(self):
        workflow = (ROOT / '.github/workflows/build.yml').read_text()
        # No wheel: the tests run the checkout, and recipes need only python3.
        self.assertNotIn('python -m build', workflow)
        self.assertNotIn('.whl', workflow)
        self.assertIn("pip install -e '.[validate]'", job(workflow, 'test'))
        for name in ('native-smoke', 'kernel', 'tools'):
            self.assertNotIn('pip install', job(workflow, name))
            self.assertNotIn('venv', job(workflow, name))
        self.assertIn('name: orchard-kernel', job(workflow, 'kernel'))
        self.assertIn('name: orchard-tools', job(workflow, 'tools'))
        self.assertNotIn('kernel/build j71b', job(workflow, 'tools'))
        self.assertNotIn('build-pongo.py', job(workflow, 'assets'))

    def test_every_platform_kernel_is_built_once_and_bundled(self):
        platforms = sorted(path.stem for path in (ROOT / 'platforms').glob('*.toml'))  # every architecture, apple-armv7 too
        self.assertIn('apple-armv7', platforms)
        workflow = (ROOT / '.github/workflows/build.yml').read_text()
        matrix = re.search(r'platform: \[([^\]]*)\]', job(workflow, 'kernel')).group(1)
        self.assertEqual([name.strip() for name in matrix.split(',')], platforms)
        self.assertIn('for platform in ' + ' '.join(platforms) + '; do', job(workflow, 'assets'))
        self.assertIn('component-keys.json ' + ' '.join(platforms) + '\n', job(workflow, 'assets'))

    def test_compilers_start_beside_the_tests_and_only_assembly_waits_for_them(self):
        workflow = (ROOT / '.github/workflows/build.yml').read_text()
        for name in ('kernel', 'tools', 'pongo-check', 'pongo', 'native-smoke'):
            needs = re.search(r'^    needs: (.*)$', job(workflow, name), re.M)
            self.assertNotIn('test', needs.group(1) if needs else '', name)
        self.assertIn('needs: [changed, test, native-smoke, kernel, tools, pongo]', job(workflow, 'assets'))
        # Every publishing job goes through the assembly.
        for name in ('release', 'dev'):
            self.assertIn('assets', re.search(r'^    needs: (.*)$', job(workflow, name), re.M).group(1))

    def test_kernel_job_reuses_the_dev_build_or_compiles_with_the_kept_compiler_cache(self):
        body = job((ROOT / '.github/workflows/build.yml').read_text(), 'kernel')
        self.assertIn('python3 ci/reuse_kernel.py "$PLATFORM" --output out', body)
        # Everything after the question compiles only when the dev build had no answer
        # (toolchain, saved or read-only compiler cache, build, archive).
        self.assertEqual(body.count("if: steps.reuse.outputs.reused == ''"), 5)
        self.assertIn('path: out/cache/ccache/kernel', body)
        self.assertIn('key: kernel-ccache-v1-${{ matrix.platform }}-${{ steps.reuse.outputs.key }}', body)
        self.assertIn('restore-keys: kernel-ccache-v1-${{ matrix.platform }}-\n', body)
        self.assertIn('ORCHARD_CACHE_DIR="$PWD/out/cache"', body)
        self.assertLess(body.index('bash kernel/install-toolchain'), body.index('uses: actions/cache@v4'))

    def test_pull_requests_compile_the_kernels_they_change_and_publish_nothing(self):
        workflow = (ROOT / '.github/workflows/build.yml').read_text()
        platforms = re.search(r'platform: \[([^\]]*)\]', job(workflow, 'kernel')).group(1).replace(',', '')
        changed = job(workflow, 'changed')
        self.assertIn('fetch-depth: 2', changed)
        self.assertIn('python3 ci/changed_kernels.py "$RUNNER_TEMP/base" ' + platforms + ' |', changed)
        self.assertIn("printf 'kernels=[]\\nkernel_exclude=[]\\n'", changed)
        body = job(workflow, 'kernel')
        self.assertIn("|| needs.changed.outputs.kernels != '[]'\n", body)
        self.assertIn('exclude: ${{ fromJSON(needs.changed.outputs.kernel_exclude) }}', body)
        # A pull request reads the compiler cache but never saves one.
        self.assertIn("if: steps.reuse.outputs.reused == '' && github.event_name != 'pull_request'\n"
                      "        with:\n          path: out/cache/ccache/kernel", body)
        self.assertIn("uses: actions/cache/restore@v4\n"
                      "        if: steps.reuse.outputs.reused == '' && github.event_name == 'pull_request'", body)
        # Nor does it archive or upload a kernel; assets (and so publishing) needs tools and pongo,
        # which a pull request never runs.
        self.assertIn("Archive components and corresponding kernel source\n"
                      "        if: steps.reuse.outputs.reused == '' && github.event_name != 'pull_request'", body)
        self.assertIn("uses: actions/upload-artifact@v4\n        if: github.event_name != 'pull_request'", body)
        for name in ('tools', 'pongo-check', 'pongo'):
            self.assertNotIn('pull_request', job(workflow, name))
            self.assertNotIn('kernels', job(workflow, name))

    def test_apple_build_has_exact_input_cache_and_one_compiler_invocation(self):
        body = job((ROOT / '.github/workflows/build.yml').read_text(), 'pongo')
        self.assertEqual(body.count('python boot/quiet/build-pongo.py'), 1)
        self.assertIn("if: steps.pongo-cache.outputs.cache-hit != 'true'", body)
        self.assertIn('steps.toolchain.outputs.fingerprint', body)
        self.assertIn("hashFiles('boot/quiet/build-pongo.py', 'boot/quiet/pongo.patch')", body)
        self.assertIn('xcrun --sdk iphoneos --show-sdk-build-version', body)

    def test_pongos_kernel_patcher_is_built_with_it_and_published_beside_it(self):
        workflow = (ROOT / '.github/workflows/build.yml').read_text()
        body = job(workflow, 'pongo')
        # The same invocation builds it, and a reused Pongo brings its patcher, checked the same way.
        self.assertIn('--output out/quiet/pongo.bin --kpf-output out/quiet/pongo-kpf.bin', body)
        self.assertEqual(body.count('out/quiet-pongo.tar.gz pongo.bin pongo-kpf.bin'), 2)
        self.assertIn('for file in pongo.bin pongo-kpf.bin pongo-source.tar.gz; do', body)
        # A release asset of its own (SHA256SUMS lists ./*.bin), and in platforms.toml's loaders.
        assets = job(workflow, 'assets')
        self.assertIn('out/components/quiet/pongo.bin out/components/quiet/pongo-kpf.bin out/publication/', assets)
        self.assertIn('sha256sum ./*.tar.gz ./*.bin ', assets)

    def test_pongo_needs_a_mac_only_when_its_recipe_changed(self):
        workflow = (ROOT / '.github/workflows/build.yml').read_text()
        check = job(workflow, 'pongo-check')
        self.assertIn('runs-on: ubuntu-24.04', check)
        self.assertIn('boot/quiet/build-pongo.py boot/quiet/pongo.patch', check)
        body = job(workflow, 'pongo')
        self.assertIn('runs-on: ${{ needs.pongo-check.outputs.runner }}', body)
        self.assertIn('sha256sum -c', body)
        self.assertIn("&& needs.pongo-check.outputs.tag == ''", body)

    def test_a_new_version_on_main_releases_itself_whole(self):
        workflow = (ROOT / '.github/workflows/build.yml').read_text()
        changed = job(workflow, 'changed')
        # A version without its tag releases on main; a pull request only checks its notes.
        self.assertIn('repos/$GH_REPO/git/ref/tags/$tag', changed)
        self.assertIn('ci/release-notes "$tag" >/dev/null', changed)
        self.assertIn('if [[ "$EVENT" == push && "$REF" == refs/heads/main ]]', changed)
        for name in ('kernel', 'tools', 'pongo-check', 'pongo'):
            self.assertIn("if: needs.changed.outputs.release != '' ||", job(workflow, name))
        # Every job of the run must succeed; a skipped or cancelled one fails the release.
        release = job(workflow, 'release')
        self.assertIn("if: always() && needs.changed.outputs.release != ''", release)
        self.assertIn('needs: [changed, test, native-smoke, kernel, tools, pongo, assets]', release)
        self.assertIn('select(.value.result != "success")', release)
        self.assertIn('--verify-tag --latest', release)
        self.assertNotIn('--draft', release)
        self.assertIn('ci/release-notes "$TAG"', release)
        # The release starts no other repository's build and needs no
        # cross-repository token.
        self.assertNotIn('gh workflow run', release)
        self.assertNotIn('/dispatches', release)
        self.assertNotIn('DISPATCH_TOKEN', release)
        # A push to main is never cancelled by the next one: it may be releasing.
        self.assertIn("cancel-in-progress: ${{ github.event_name == 'pull_request' }}", workflow)
        # Arm64 Mac runners drop jobs queued for 15 minutes.
        self.assertNotRegex(workflow, r'macos-[0-9]+(?!-intel)\b')

    def test_shared_toolchain_package_lists_can_be_queried_without_installing(self):
        recipes = [('kernel/install-toolchain', 'kmod'),
                   ('boot/m1n1/install-toolchain', 'clang-19'),
                   ('boot/initramfs/recovery/install-toolchain', 'musl-tools')]
        for relative, required in recipes:
            packages = subprocess.check_output(['bash', str(ROOT / relative), '--packages'], text=True).splitlines()
            self.assertIn(required, packages)
            self.assertEqual(len(packages), len(set(packages)))
        installer = (ROOT / 'ci/install-toolchains').read_text()
        self.assertEqual(installer.count('apt-get update'), 1)
        self.assertEqual(installer.count('apt-get install'), 1)
        self.assertEqual(installer.count('--rust-only'), 1)


if __name__ == '__main__':
    unittest.main()

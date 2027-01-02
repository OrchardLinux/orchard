"""Dev builds and releases build linux and m1n1 from their mains, the same commits in every job."""
import importlib.util
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('follow_mains', ROOT / 'ci/follow_mains.py')
follow = importlib.util.module_from_spec(spec)
spec.loader.exec_module(follow)

A, B, C = 'a' * 40, 'b' * 40, 'c' * 40


def job(document, name):
    return re.search(r'^  ' + re.escape(name) + r':\n(.*?)(?=^  [\w-]+:\n|\Z)', document, re.M | re.S).group(1)


class FollowMains(unittest.TestCase):
    def test_every_lock_it_rewrites_exists(self):
        for lock, url, _ in follow.SOURCES.values():
            text = (ROOT / lock).read_text()
            self.assertIn('commit=', text)
            self.assertIn(f'url={url}', text)

    def test_resolve_asks_each_branch(self):
        asked = []

        def run(command, **_):
            asked.append((command[-2], command[-1]))
            commit = {'main': A}[command[-1].removeprefix('refs/heads/')]
            if 'm1n1' in command[-2]:
                commit = C
            return subprocess.CompletedProcess(command, 0, f'{commit}\t{command[-1]}\n', '')

        self.assertEqual(follow.resolve(run), {'linux': A, 'm1n1': C})
        # One kernel branch: every platform builds linux main.
        self.assertEqual({branch for url, branch in asked if 'linux' in url}, {'refs/heads/main'})

    def test_resolve_refuses_a_missing_branch(self):
        def run(command, **_):
            return subprocess.CompletedProcess(command, 2, '', 'not found')
        with self.assertRaises(SystemExit):
            follow.resolve(run)

    def test_a_server_that_does_not_answer_is_asked_again(self):
        answers, waits = [], []

        def run(command, **options):
            answer = answers.pop(0)
            if answer is None:
                raise subprocess.TimeoutExpired(command, options['timeout'])
            return subprocess.CompletedProcess(command, answer, f'{A}\t{command[-1]}\n' if answer == 0 else '', 'broken')

        answers[:] = [None, 128, 0]
        self.assertEqual(follow.head('url', 'main', run, waits.append), A)
        self.assertEqual(len(waits), 2)
        for failures, problem in (([None] * 3, 'no answer'), ([128] * 3, 'broken')):
            answers[:] = failures + [0]
            with self.assertRaisesRegex(SystemExit, problem):
                follow.head('url', 'main', run, waits.append)
            self.assertEqual(answers, [0])      # bounded
        answers[:] = [2, 0]                     # a branch that isn't there stays away
        with self.assertRaisesRegex(SystemExit, 'no branch'):
            follow.head('url', 'main', run, waits.append)
        self.assertEqual(answers, [0])

    def test_a_failure_before_a_pipe_fails_its_step(self):
        for path in sorted((ROOT / '.github/workflows').glob('*.yml')):
            text = path.read_text()
            if re.search(r'[^|]\|\s+(?:[a-z]|$)', re.sub(r': \|-?$', ':', text, flags=re.M), re.M):
                with self.subTest(path.name):
                    self.assertRegex(text, r'(?m)^defaults:\n  run:\n    shell: bash$')

    def test_write_points_every_lock_at_its_commit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for lock, _, _ in follow.SOURCES.values():
                (root / lock).parent.mkdir(parents=True, exist_ok=True)
                (root / lock).write_text((ROOT / lock).read_text())
            follow.write(follow.parse([f'linux={A}', f'm1n1={C}']), root)
            self.assertIn(f'commit={A}\n', (root / 'kernel/upstream.lock').read_text())
            self.assertIn(f'commit={C}\n', (root / 'boot/m1n1/upstream.lock').read_text())

    def test_parse_refuses_partial_or_malformed_input(self):
        for pairs in ([f'linux={A}'], [f'linux={A}', 'm1n1=main'],
                      [f'linux={A}', f'm1n1={C}', f'mesa={A}'], [f'linux={A}', f'linux-armv7={B}', f'm1n1={C}']):
            with self.assertRaises(SystemExit):
                follow.parse(pairs)

    def test_workflow_resolves_once_and_every_building_job_uses_it(self):
        workflow = (ROOT / '.github/workflows/build.yml').read_text()
        self.assertIn('python3 ci/follow_mains.py resolve', job(workflow, 'changed'))
        for name in ('kernel', 'tools', 'assets'):
            body = job(workflow, name)
            self.assertIn('MAINS: ${{ needs.changed.outputs.mains }}', body, name)
            self.assertIn('ci/follow_mains.py write $MAINS', body, name)
        # The kernel's source key, and so the reuse of an unchanged kernel, follows the mains.
        kernel = job(workflow, 'kernel')
        self.assertLess(kernel.index('follow_mains.py write'), kernel.index('ci/reuse_kernel.py'))

    def test_every_change_on_main_publishes_a_dev_build(self):
        workflow = (ROOT / '.github/workflows/build.yml').read_text()
        self.assertIn('repository_dispatch:\n    types: [component-updated]', workflow)
        self.assertNotIn('schedule:', workflow)
        self.assertIn('"$EVENT" == push || "$EVENT" == repository_dispatch', job(workflow, 'changed'))
        dev = job(workflow, 'dev')
        self.assertIn('name="dev-$(date -u +%Y%m%d.%H%M)"', dev)
        self.assertIn('assets/dev.json', dev)
        self.assertIn("--prerelease", dev)
        self.assertIn(".[5:]", dev)
        self.assertIn("repos/OrchardLinux/packages/dispatches -f event_type=source-updated", dev)

    def test_a_pointer_moves_in_place_and_never_holds_back_the_packages(self):
        # orchard#404: deleting and recreating the nightly tag failed with
        # "Reference already exists", and the package repository was not told.
        dev = job((ROOT / '.github/workflows/build.yml').read_text(), 'dev')
        pointers = dev[dev.index('- name: Point dev at it'):dev.index('- name: Tell the package repository')]
        self.assertIn('-X PATCH "repos/$GH_REPO/git/refs/tags/$pointer"', pointers)
        self.assertNotIn('-X DELETE', pointers)
        self.assertNotIn('gh release delete', pointers)
        for step in ('- name: Tell the package repository', '- name: Keep only the newest 5 dev builds'):
            body = dev[dev.index(step):]
            self.assertIn("if: always() && steps.publish.outcome == 'success'", body[:body.index('run:')], step)

    def test_a_release_follows_the_mains_like_a_dev_build(self):
        # Nobody moves a lock by hand for a release: the run that releases
        # resolves and writes the mains as every dev build does, whatever the event.
        workflow = (ROOT / '.github/workflows/build.yml').read_text()
        changed = job(workflow, 'changed')
        mains = changed[changed.index('- id: mains'):]
        mains = mains[:mains.index('\n  native-smoke:') if '\n  native-smoke:' in mains else len(mains)]
        self.assertNotIn('if:', mains.split('run:')[0])
        for name in ('kernel', 'tools', 'assets'):
            body = job(workflow, name)
            step = body[body.index('- name: Build from the mains of linux and m1n1'):]
            step = step[:step.index('follow_mains.py write')]
            for word in ('release', 'tag', 'dev'):
                self.assertNotIn(word, step.lower().replace('build from the mains', ''), name)

    def test_a_release_records_the_commits_it_built(self):
        workflow = (ROOT / '.github/workflows/build.yml').read_text()
        release = job(workflow, 'release')
        self.assertIn('MAINS: ${{ needs.changed.outputs.mains }}', release)
        self.assertIn('assets/release.json', release)
        self.assertLess(release.index('assets/release.json'), release.index('gh release create'))
        self.assertIn('Built from orchard', release)
        # The record is the dev build's (dev.json), under the release's name.
        dev = job(workflow, 'dev')
        for record in (release, dev):
            self.assertIn('"sources": {%s"orchard": "%s"}', record)
        promote = (ROOT / '.github/workflows/promote.yml').read_text()
        self.assertIn("'.name = $tag | .build = $build' assets/dev.json > assets/release.json", promote)
        self.assertLess(promote.index('assets/release.json'), promote.index('gh release create'))

    def test_no_document_tells_a_release_to_move_a_lock_by_hand(self):
        for document in ('AGENTS.md', 'kernel/README.md', 'boot/m1n1/README.md', 'docs/releases.md', 'docs/ci.md'):
            text = (ROOT / document).read_text()
            self.assertNotIn('moves the lock', text, document)
            self.assertNotIn('a release follow', text, document)


if __name__ == '__main__':
    unittest.main()


class Promote(unittest.TestCase):
    def test_tagging_releases_a_dev_builds_files_without_building(self):
        workflow = (ROOT / '.github/workflows/promote.yml').read_text()
        self.assertIn('workflow_dispatch:', workflow)
        self.assertIn('group: orchard-release', workflow)
        self.assertIn('gh release download "$DEV" --dir assets', workflow)
        self.assertIn('sha256sum --check --strict SHA256SUMS', workflow)
        self.assertIn('gh attestation verify assets/SHA256SUMS', workflow)
        self.assertIn('-f sha="$COMMIT"', workflow)
        self.assertIn('--verify-tag --latest', workflow)
        for build in ('cargo', 'kernel/build', 'producers/'):
            self.assertNotIn(build, workflow)
        self.assertFalse((ROOT / '.github/workflows/publish.yml').exists())


class SourceArchiveTest(unittest.TestCase):
    def test_the_source_archive_carries_the_followed_locks(self):
        # A build from the published source must find the kernel and m1n1 this
        # build made: its archive is the tree with follow_mains' locks, not HEAD.
        # It is still the commit's archive (its id inside, for git
        # get-tar-commit-id), with the changed files appended.
        build = (Path(__file__).resolve().parents[1] / ".github/workflows/build.yml").read_text()
        self.assertIn("git archive --format=tar -o out/orchard-source.tar HEAD", build)
        self.assertIn("git diff --name-only HEAD | tar -rf out/orchard-source.tar -T -", build)
        self.assertNotIn("git write-tree", build)

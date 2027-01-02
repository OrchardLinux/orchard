#!/usr/bin/env python3
"""Build from the mains: point the lock files at the newest commits of linux and m1n1.

  ci/follow_mains.py resolve          print the heads, one NAME=COMMIT per line
  ci/follow_mains.py write NAME=COMMIT...
                                      rewrite the lock files of the checkout to them

A dev build, and a release alike, is every component as it is on main,
orchard's and its sources' alike: the kernel from linux main, every platform's,
and m1n1 from m1n1 main, not the commits the lock files name. The `changed` job
resolves the heads once and every job of the run writes those same commits
into its checkout before it builds or computes a source key, so one run
builds one consistent state. The lock files in git stay as they are; the
run's dev.json (a release's release.json) records what was built.
"""
import argparse
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]

# NAME: (lock file, repository, branch)
SOURCES = {
    'linux': ('kernel/upstream.lock', 'https://github.com/OrchardLinux/linux.git', 'main'),
    'm1n1': ('boot/m1n1/upstream.lock', 'https://github.com/OrchardLinux/m1n1.git', 'main'),
}
COMMIT = re.compile(r'[0-9a-f]{40}')


TRIES = 3


def head(url, branch, run=subprocess.run, sleep=time.sleep):
    """The commit BRANCH of URL points at. A server that doesn't answer is asked again."""
    for attempt in range(1, TRIES + 1):
        try:
            result = run(['git', 'ls-remote', '--exit-code', url, f'refs/heads/{branch}'],
                         capture_output=True, text=True, timeout=25)
        except subprocess.TimeoutExpired:
            problem = 'no answer within 25 seconds'
        else:
            if result.returncode == 0:
                break
            if result.returncode == 2:      # --exit-code: the server answered, without the branch
                raise SystemExit(f'{url} has no branch {branch}')
            problem = result.stderr.strip()
        print(f'{url}, try {attempt} of {TRIES}: {problem}', file=sys.stderr)
        if attempt == TRIES:
            raise SystemExit(f'{url} {branch} could not be read: {problem}')
        sleep(5)
    commit = result.stdout.split()[0]
    if not COMMIT.fullmatch(commit):
        raise SystemExit(f'{url} {branch}: unexpected answer {result.stdout.strip()!r}')
    return commit


def resolve(run=subprocess.run, sleep=time.sleep):
    return {name: head(url, branch, run, sleep) for name, (_, url, branch) in SOURCES.items()}


def parse(pairs):
    commits = {}
    for pair in pairs:
        name, _, commit = pair.partition('=')
        if name not in SOURCES:
            raise SystemExit(f'Unknown source {name!r}; known: {", ".join(SOURCES)}')
        if not COMMIT.fullmatch(commit):
            raise SystemExit(f'{name}: not a full commit: {commit!r}')
        commits[name] = commit
    if commits.keys() != SOURCES.keys():
        raise SystemExit(f'Give every source: {", ".join(SOURCES)}')
    return commits


def write(commits, root=ROOT):
    for name, commit in commits.items():
        lock, url, _ = SOURCES[name]
        path = root / lock
        lines = path.read_text().splitlines()
        if not any(line.startswith('commit=') for line in lines):
            raise SystemExit(f'{lock} names no commit')
        path.write_text(''.join(f'commit={commit}\n' if line.startswith('commit=') else
                                f'url={url}\n' if line.startswith('url=') else line + '\n' for line in lines))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('resolve')
    writer = sub.add_parser('write')
    writer.add_argument('commits', nargs='+', metavar='NAME=COMMIT')
    args = parser.parse_args(argv)
    if args.command == 'resolve':
        for name, commit in resolve().items():
            print(f'{name}={commit}')
    else:
        write(parse(args.commits))
        for name, commit in parse(args.commits).items():
            print(f'{SOURCES[name][0]}: {commit}', file=sys.stderr)


if __name__ == '__main__':
    main()

#!/usr/bin/env python3
"""Offline checks for Orchard indexes and resolved manifests; not an installer.

The JSON schemas are checked where jsonschema is installed (development and
release CI, which validate every manifest and descriptor they publish).
orchard's core, which installs and launches, runs on the standard library
alone: it checks what it relies on (kind, normalized paths, URLs, hashes as it
verifies files) and nothing more.
"""
import argparse
import json
from pathlib import Path
import sys
import tomllib
from .http import validate_url
from .integrity import digest

from .hardware import ROOT

SCHEMA_DIR = ROOT / 'schemas/v1'
SCHEMAS = {
    'orchard.index': ROOT / 'schemas/v2/index.schema.json',
    'orchard.install': ROOT / 'schemas/v2/install.schema.json',
    'orchard.boot': SCHEMA_DIR / 'boot.schema.json',
    'hardware.device': SCHEMA_DIR / 'device.schema.json',
}


def firmware_schema():
    """The firmware recipe schema shipped with the installed hardware data."""
    return json.loads((SCHEMA_DIR / 'firmware.schema.json').read_text())


class ManifestError(ValueError):
    pass


def sources(document):
    if document['kind'] == 'orchard.index':
        yield 'release', document['release']
        for architecture, receipt in document.get('releases', {}).items():
            yield f'releases.{architecture}', receipt
    elif document['kind'] in ('orchard.install', 'orchard.boot'):
        for name in ('root', 'boot', 'pongo', 'logo', 'm1n1', 'install_tools', 'board_data'):
            if name in document:
                yield name, document[name]
        if 'map' in document.get('root', {}):
            yield 'root.map', document['root']['map']
        for platform, row in document.get('platforms', {}).items():
            for name in ('boot', 'layer'):
                if name in row:     # a release that installs from a block image has no recovery
                    yield f'platforms.{platform}.{name}', row[name]


def check_source(source, where):
    if 'file' in source:
        value = source['file']
        if ('\\' in value or ':' in value or
                any(ord(c) < 32 or ord(c) == 127 for c in value) or
                any(part in ('', '.', '..') for part in value.split('/'))):
            raise ManifestError(f'{where}: expected normalized relative bundle path')
    else:
        try:
            validate_url(source['url'])
        except ValueError as error:
            raise ManifestError(f'{where}: {error}') from error


def check_space(install):
    """[install]'s minimum_bytes and recommended_bytes: whole bytes, and the recommendation no
    less than the minimum (docs/distribution-contract.md, Space a system needs)."""
    sizes = {}
    for key in ('minimum_bytes', 'recommended_bytes'):
        if key in install:
            value = install[key]
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ManifestError(f'install.{key}: expected a positive number of bytes')
            sizes[key] = value
    if sizes.get('recommended_bytes', sizes.get('minimum_bytes', 0)) < sizes.get('minimum_bytes', 0):
        raise ManifestError('install.recommended_bytes: less than install.minimum_bytes')


def schema_validator():
    """jsonschema's Draft 2020-12 validator, or None where jsonschema is not installed (orchard's core)."""
    try:
        from jsonschema import Draft202012Validator
    except ImportError:
        return None
    return Draft202012Validator


def validate(document, *, schema=None):
    """DOCUMENT, checked; against its JSON schema if SCHEMA is true, or by default where both
    jsonschema and the schema are installed."""
    if not isinstance(document, dict):
        raise ManifestError('Expected a TOML table')
    kind = document.get('kind')
    if not isinstance(kind, str) or kind not in SCHEMAS:
        raise ManifestError('Unknown manifest kind: ' + repr(kind))
    wanted = schema or (schema is None and SCHEMAS[kind].is_file())
    validator = schema_validator() if wanted else None
    if schema and validator is None:
        raise ManifestError('Schema validation needs jsonschema (pip install jsonschema)')
    if validator is not None:
        definition = json.loads(SCHEMAS[kind].read_text())
        validator.check_schema(definition)
        errors = sorted(validator(definition).iter_errors(document),
                        key=lambda error: str(list(error.absolute_path)))
        if errors:
            error = errors[0]
            location = '.'.join(map(str, error.absolute_path)) or '<manifest>'
            raise ManifestError(f'{location}: {error.message}')
    for where, source in sources(document):
        check_source(source, where)
    if kind == 'orchard.install':
        check_space(document.get('install', {}))
        check_format(document)
    if kind == 'hardware.device':
        check_source({'file': document['firmware']['recipe']}, 'firmware.recipe')
    return document


def newer_keys(document):
    """What DOCUMENT says that only a release of schema 3 may say: installers that read schema 2
    alone know none of it, and would install such a release as any other."""
    install = document.get('install', {})
    said = []
    if 'boards' in document:
        said.append('boards')
    if install.get('base') == 'none':
        said.append('install.base = "none"')
    if install.get('account') is False:
        said.append('install.account = false')
    if 'access' in install:
        said.append('install.access')
    return said


def check_format(document):
    """A release for some boards only, with its own kernel, without an account or with its own way
    in says schema 3. An installer from before them reads schema 2 only and ends there, where it
    would otherwise write the root to any board and finish it as a Linux distribution's."""
    said = newer_keys(document)
    if said and document.get('schema') != 3:
        raise ManifestError(f'schema: a release with {", ".join(said)} says schema = 3')


def load(path):
    with Path(path).open('rb') as stream:
        return validate(tomllib.load(stream))


def local_file(relative, bundle):
    """Resolve a contained regular local file, refusing symlink components."""
    check_source({'file': relative}, 'file')
    bundle = Path(bundle).absolute()
    if any(parent.is_symlink() for parent in (bundle, *bundle.parents)):
        raise ManifestError('Linked bundle directory refused')
    path = bundle
    for part in relative.split('/'):
        path = path / part
        if path.is_symlink():
            raise ManifestError('Linked asset path refused')
    if not path.is_file():
        raise ManifestError(f'{path}: missing regular file')
    return path


def verify_file(receipt, bundle):
    """Read-only local receipt verification; no downloads or execution."""
    check_source(receipt, 'source')
    if 'file' not in receipt:
        raise ManifestError('URL not downloaded: this validator is local-only')
    path = local_file(receipt['file'], bundle)
    if path.stat().st_size != receipt['bytes']:
        raise ManifestError(f'{path}: missing file or byte count differs')
    if digest(path) != receipt['sha256']:
        raise ManifestError(f'{path}: SHA-256 differs')
    return path


def release_for(index, architecture):
    """The receipt of the installation manifest INDEX pins for a root of ARCHITECTURE (aarch64, armv7).

    [releases] names a release per further root architecture; [release] is the 64-bit one, or
    in an index without [releases] the one release, whatever its architecture.
    """
    return index.get('releases', {}).get(architecture, index['release'])


def release_receipts(index):
    """Every installation manifest INDEX pins: [release], then [releases] in order."""
    return [index['release'], *index.get('releases', {}).values()]


def resolve_local(index, bundle, receipt=None):
    """The index's pinned installation manifest (RECEIPT, default [release]), checked to belong to its distro."""
    validate(index)
    if index['kind'] != 'orchard.index':
        raise ManifestError('Expected distro index')
    path = verify_file(receipt or index['release'], bundle)
    manifest = load(path)
    if manifest['kind'] != 'orchard.install' or manifest['distro'] != index['distro']:
        raise ManifestError('Resolved manifest does not match the index distro')
    return path, manifest


def platform_for(manifest, board):
    """The platform of MANIFEST that covers BOARD."""
    matches = [name for name, row in manifest['platforms'].items() if board in row['boards']]
    if len(matches) != 1:
        covered = ', '.join(sorted(b for row in manifest['platforms'].values() for b in row['boards']))
        raise ManifestError(f'This release does not cover {board} yet; a newer release or dev build may' + (f' (it covers {covered})' if covered else '')
                            if not matches else f'{board} is listed under several platforms')
    return matches[0]


def verify_local_receipts(document, bundle):
    validate(document)
    if document['kind'] == 'orchard.index':
        for receipt in release_receipts(document):
            path, manifest = resolve_local(document, bundle, receipt)
            verify_local_receipts(manifest, path.parent)
    elif document['kind'] == 'hardware.device':
        path = local_file(document['firmware']['recipe'], bundle)
        recipe = json.loads(path.read_text())
        if not isinstance(recipe, dict) or recipe.get('device') not in document['device']['apple_products']:
            raise ManifestError('Firmware recipe belongs to a different device')
    else:
        for _, receipt in sources(document):
            verify_file(receipt, bundle)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifests', nargs='+', type=Path)
    parser.add_argument('--verify-local', action='store_true', help='also verify local referenced files')
    args = parser.parse_args()
    failed = False
    for path in args.manifests:
        try:
            with Path(path).open('rb') as stream:
                document = validate(tomllib.load(stream), schema=True)
            if args.verify_local:
                verify_local_receipts(document, path.parent)
            level = 'schema + local receipts' if args.verify_local else 'schema'
            print(f'OK ({level}): {path}')
        except (OSError, ValueError) as error:
            print(f'FAIL: {path}: {error}', file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())

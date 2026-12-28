# GitHub builds

`.github/workflows/build.yml` tests the checkout on Python 3.11 and 3.14 and runs a native ARM64 compile/execute smoke test for pull requests and `main`. Tags matching `v*`, manual dispatches and every dev build additionally build, beside the tests instead of after them:

- Linux ARM64: per platform (one job each) the kernel, modules and every DTB; static recovery tools and quiet m1n1.
- macOS: quiet Pongo with the pinned newlib revision, and its kernel patcher from the same source.
- Assembly: one `PLATFORM-components.tar.gz` per platform, `j71b-components.tar.gz` (for the released 0.1.10 tools), the loaders `m1n1.bin` and `pongo.bin`, Pongo's kernel patcher `pongo-kpf.bin`, source archives and `SHA256SUMS`.

The standard GitHub job image is Debian Bookworm, matching the local toolchain base. There is no nested Podman invocation. Native jobs set `ORCHARD_BUILD_NATIVE=1` and `ORCHARD_BUILD_ENV_ID`, run the same `install-toolchain` files used by the Containerfiles, and execute the same compiler recipes. Shared `ORCHARD_*` recipe variables select native filesystem paths in CI and mounted paths locally. Native execution is not a security sandbox: it does not enforce read-only inputs or isolate networking. Native mode is only for trusted, disposable Linux ARM64 workers. Local builds continue to use Podman by default.

GitHub must offer the `ubuntu-24.04-arm` runner for the repository. Kernel builds with debug information need substantial disk space and can take hours; the workflow timeout is six hours. The workflow records compiler package versions in the component bundle. Signed package repositories can change between builds, as with local builds; this is not a claim of byte-for-byte reproducibility.

## Build efficiency and runner costs

There is no package to build: the tests install the checkout, and the recipe jobs run the recipes from the checkout with Debian's `python3`. No job rebuilds another job's output. Kernel and tools/loader are separate jobs, so **rerun failed jobs**, not the entire workflow, when an unchanged run can be recovered. Final assembly consumes their artifacts without recompiling. The combined tools installer takes the union of the local recipes' package lists and runs one APT transaction.

Pongo/newlib compile once on macOS. An exact-input cache includes its source pins/build script, patch, runner OS/architecture, Xcode, SDK and compiler fingerprint; unchanged Apple inputs reuse the binary **and corresponding source archive**. Compiler jobs only run for tags, manual dispatch and dev builds; documentation-only pushes do not start CI.

A kernel job first asks the newest dev build (`ci/reuse_kernel.py`, through the `dev` pointer). When the platform's source key (`component-keys.json`: upstream pin, config, toolchain recipes, its boards' own modules) is the dev build's and the build scripts the key leaves out (`kernel/build`, `build-modules`, `stage-modules.py`, `series.py`, `kernel/modules/`, `buildenv.py`) are the files of the dev build's `orchard-source.tar.gz`, the job takes that build's kernel, toolchain lock and kernel source archive, each checked against the dev build's `SHA256SUMS`, and installs no compiler. A device-tree change on one platform so compiles one kernel, not three. The dispatch input `rebuild_kernels` compiles all of them regardless.

A kernel that is compiled keeps its compiler cache (ccache, which the local build uses too) between runs: one GitHub cache per platform and source key, `kernel-ccache-v1-PLATFORM-KEY`, and a new key starts from the newest older cache of its platform. ccache keys every object by the compiler binary, its arguments and the preprocessed source, so a stale cache can only miss; after the build the job drops the objects this build did not use, which keeps a cache one build large. Caches saved on `main` (dev builds) serve every branch; one saved by a dispatch on another branch serves only that branch. To start from nothing, raise `v1` in the cache key.

The tests gate what is published, not the compile: `assets` needs the tests, the smoke test and every compile job, and the release and the dev build need `assets`. Bundles and platform layers are gzip level 6: level 9 took eight times as long for 0.3 % smaller files.

## Dev builds

Every push to `main`, and every change of linux `main` or m1n1 `main` (their `notify-orchard.yml` sends `component-updated`), publishes a dev build: a pre-release `dev-YYYYMMDD.HHMM` (UTC) of every component as it is on those mains, not the commits the lock files name. `ci/follow_mains.py` resolves the heads once in the `changed` job and every building job writes the same commits into its checkout; `dev.json` records them with orchard's commit. A build that fails publishes nothing, so the newest dev build is always a complete one. Everything on main shares one concurrency group: a running build is never cut off, and of the runs waiting behind it only the newest starts. Nothing unchanged is rebuilt: a kernel whose source key (now including the linux commit) and build scripts are the last dev build's is taken from it, as is Pongo. Only the newest 5 dev builds are kept: only the newest is read, and an older working state is a tagged release. A dev build's notes list the CHANGELOG.md entries under Unreleased that are new since the previous dev build, the one `dev` pointed at (`ci/dev-notes`: an entry the previous build's changelog had anywhere is not new, so one that was rewrapped, moved or released meanwhile is left out), say so in one line when there are none, name a release the same push made, and name linux or m1n1 when their main moved. The `dev` release points at the newest dev build (`latest.json`); `nightly` is the same pointer for what still reads that name (the Orchard app and command line released before tools read `dev`), until two weeks after that tools release. Both pointers are moved in place, never deleted and made again, and the package repository is told about a published dev build even when moving a pointer failed.

A release follows the mains the same way: the run that builds it (a push to `main` that releases, or a hand-pushed tag) resolves and writes the heads like a dev build, and a tagged dev build (`promote.yml`) carries the files that dev build made. No lock moves by hand for a release. Its `release.json`, in `dev.json`'s format under the release's name, and its notes name the linux and m1n1 commits it carries. A push to `main` that releases is also that push's dev build: both publish the files of one run, built from one resolve. A hand-pushed tag resolves the heads when it builds. A kernel commit that changes a defconfig fails every build until orchard's config copy follows (`kernel/README.md`).

Standard GitHub-hosted Linux ARM64 and macOS runners are free for public repositories. Included private-repository minutes are not a limit on these public standard-runner builds; larger runners are always billed. Artifact/cache storage is separate, so intermediate artifacts expire after two days and the Pongo cache is limited to its small, exact-input outputs. See [GitHub Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions).

Record measured job/step durations from the run API, including cache hits, rather than treating workflow wall time as the sum of concurrent runner minutes. Keep the first hosted-run validation and timings in `docs/ci-validation.md` once the build has been exercised.

## Release behavior

Manual dispatch uploads two-day workflow artifacts only. **Tagging a dev build** (`promote.yml`, by hand: `version`, and optionally `build`) publishes the newest dev build, or the one named, as `v<version>` without building: it downloads the dev build's files, checks them against its SHA256SUMS and the build attestation, tags the orchard commit `dev.json` names and publishes the release as the latest, with that commit's Unreleased section as notes. It takes about as long as the files take to copy. **A version also releases itself:** when a push to `main` carries a `pyproject.toml` version that has no `v<version>` tag yet (`changed` checks it), that run builds every component as a tag build does, and the `release` job tags the commit and publishes `v<version>` as the latest release, with CHANGELOG.md's `## [<version>]` section as its notes and the files `assets` built and attested: no second build, no draft, no manual step. A pull request that sets a new version fails without that CHANGELOG section. The release needs every job of the run to succeed; a failed, cancelled or skipped one fails it and publishes nothing, and the next push to `main` (or a rerun) tries again. Pushes to `main` never cancel each other, so a newer one cannot cut a release off. A `v*` tag pushed by hand still works: it must match `pyproject.toml`, and its build publishes the same way (replacing a draft from an earlier build; a release already published is left alone).

The release job starts no other repository's build, and needs no token beyond the run's own. No distribution needs a release for an orchard release: a distribution release is its root alone, and the Orchard app takes kernels, loaders and install tools from the orchard its channel follows. The package repository's scheduled *Follow sources* run moves the `linux-orchard-*` packages to the release within about 20 minutes, and installed tablets get the new kernel with their next update (packages README, "How packages follow").

To check after a release: OrchardLinux/packages has a *Follow sources* run that committed "linux-orchard-…: the source's new release", followed by a green *Build and publish*.

From the merge to a published release takes about 7 minutes when the kernels and Pongo are the newest dev build's (the tools job, about 4.5 minutes, is the longest); a changed kernel compiles from its compiler cache first, and a changed Pongo recipe needs a `macos-15-intel` runner. Builds do not access devices or qualify storage/boot behavior.

Release in this order, each step once the one before is published:

1. **Sources the packages follow.** The package repository publishes a package
   only when its source tags a release (OrchardLinux/packages README, "Releases
   only"). For every changed source that should ship (Mesa, Omactivity, Folio,
   ...), tag a version release (`v1.2.3`, digits only) and let *Follow sources*
   move the pin; send `source-updated` to skip its wait.
2. **orchard.** One pull request sets `pyproject.toml`'s version and renames
   CHANGELOG.md's Unreleased section to `## [X.Y.Z] - date` (it can be the
   change itself). Merging it releases `vX.Y.Z` (above). The package
   repository's scheduled run then moves the `linux-orchard-*` packages to it.
3. **A distribution**, when its root changed: its own pull request (changelog
   section, version) releases it ([Omarchy A](https://github.com/OrchardLinux/omarchy-a/blob/main/docs/releasing.md)).
   The package repository's *Follow sources* moves its package to the new
   release, and installed tablets update to it.

Cross-repository inputs must be published public releases, not drafts. The default repository token cannot read another repository's drafts. No broad personal access token is required for public dependencies.

## Artifact attestations

Public tag and manual builds attest every final asset, including the checksum manifest, with GitHub build provenance. The hardware bundle is retained as `orchard-build.sigstore.jsonl` alongside workflow artifacts and draft/attached release assets.

Attestation and bundle-copy steps require repository visibility to be explicitly public. Private (or unknown-visibility) builds skip both steps; no signing token is requested and no attestation is sent to Sigstore. This follows the same public/private policy as Resize APFS. Signing permissions are scoped to the final assembly job, not tests or release-upload jobs. A public signing failure prevents the release upload.

The bundle is created **after** signing the checksum manifest, so it is deliberately not listed inside that manifest. Verify an asset against this repository's attestation API with:

```sh
gh attestation verify j71b-components.tar.gz --repo OrchardLinux/orchard
```

Use the expected repository identity, not just a matching hash. Attestation identifies the workflow/commit and bytes; it does not establish reproducibility or physical-device qualification. See [GitHub's attestation documentation](https://docs.github.com/en/actions/how-tos/secure-your-work/use-artifact-attestations).

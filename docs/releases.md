# Releases

Every distribution release carries its `install.sh`, which installs the
Orchard app (OrchardLinux/tools) with that system chosen.

The systems the app offers are listed in [`distributions.toml`](../distributions.toml):
each one's name, repository, channels (`stable`: its latest release; `dev`: the
build its `dev` release names; the first is the default) and wordmark. A
repository that holds several systems gives each its tag prefix (`tags`, e.g.
`debian-v`): its `stable` is then the newest published release whose tag
starts with it, and it has no `dev` channel. A system that runs on only one
of the two architectures says so (`architectures = ["aarch64"]`) and gives
the other its reason, one short line (`unavailable = { armv7 = "…" }`);
the app and `orchard install` list it on such a device muted as "64-bit
only", give the reason when it is asked for, and never install it there. Each
channel names the orchard its devices get and keep following: `dev`, orchard's
newest dev build (the default), or `latest`, orchard's newest release. Every build of orchard
publishes the list, so adding a system or a channel there reaches every
installed app with the next dev build, without a new app.

This repository's releases (a `v*` tag, see [GitHub builds](ci.md)) publish the
component bundles, the loaders `m1n1.bin` and `pongo.bin`, Pongo's kernel
patcher `pongo-kpf.bin`, source archives,
`SHA256SUMS`, the attestation bundle and the device catalog as of that release
(`catalog.json` and the `catalog-<hash>.tar.gz` it names, the same format as
`catalog-v1`). The website shows the latest release's catalog; `catalog-v1` is
main's, read by the `orchard` command ([Device catalog](platforms-and-builds.md#device-catalog)). They publish no program: the `orchard`
command is OrchardLinux/tools' and builds from these recipes and data.

**Tagging a dev build** is the quick way: `gh workflow run promote.yml -f
version=0.3.26` makes the newest dev build release v0.3.26 in minutes (`-f
build=dev-YYYYMMDD.HHMM` names another dev build, while it is still kept).
Nothing is built: the release carries that dev build's files as they are,
checked against its SHA256SUMS and build attestation, tagged at the orchard
commit it was built from, with that commit's Unreleased changelog section as
its notes.

Every release, like every dev build, carries the kernel and m1n1 of the
mains of OrchardLinux/linux (`main`, `armv7`) and OrchardLinux/m1n1 as they
were when it was built; nobody moves a lock for a release. Its
`release.json` (the format of a dev build's `dev.json`) and its notes name
those commits. A tagged dev build carries exactly what that dev build ran;
a version that releases itself is built by the same run as that push's dev
build, from the same commits.

A version also releases itself: a pull request sets `pyproject.toml`'s version and
renames CHANGELOG.md's `## Unreleased` to `## [X.Y.Z] - date` (it can be the
change itself). When it is merged, the build of `main` sees that `vX.Y.Z` has
no tag, builds every component, tags the commit and publishes the release as
the latest, with that CHANGELOG section as its notes. It starts no other
repository's build, and no distribution needs a release for it: a
distribution release is its root alone, and the Orchard app takes kernels,
loaders and install tools from the orchard its channel follows. The package
repository's scheduled run moves its kernel packages to the release, which
installed tablets take with their next update. A hand-pushed `v*` tag still
releases the same way. Details and timing:
[GitHub builds](ci.md#release-behavior).

# Contributing

Thanks for helping. This repository is shared by every device Orchard supports,
so a change here can affect devices you don't have. The rules below exist so
that a reviewer can tell, for every line, why it is there and what it touches.

## Everything benefits every device

**Every change benefits every device it can.** A driver, device tree node,
firmware recipe or desktop change is on by default for every board that has
the hardware: describe it in the shared chip or model `.dtsi` with
`status = "okay"`, not in one board's `.dts`. A per-board file holds only what
really differs on that board, such as its wiring.

**Every opt-in or opt-out needs a very good reason, written next to it:** the
hardware is absent, or there is evidence that it breaks that board.
**"Untested" is never a reason.** Neither is "I only have one device". The
catalog marks the other boards `untested`, and their owners find out.

This is about the shared, standard part, not about size: a new feature may
start in one driver, through the standard interface, so other drivers can add
it later. It never means every driver in one pull request.

## What belongs here

This repository holds device descriptions, kernel configuration, firmware
recipes, the boot and recovery initramfs, and the producers that turn them
into kernels, loaders and release files (`producers/`, `src/orchard`). The
`orchard` command on the host (building, booting, installing, firmware
conversion) is [OrchardLinux/tools](https://github.com/OrchardLinux/tools);
a device change that needs host support is one PR here and one there. Desktops and distribution profiles
belong in [omarchy-a](https://github.com/OrchardLinux/omarchy-a); work that
also needs a distro change is one PR per repository, and each says which one
it needs and in which order they merge. Kernel and m1n1 work are pull
requests in [OrchardLinux/linux](https://github.com/OrchardLinux/linux) and
[OrchardLinux/m1n1](https://github.com/OrchardLinux/m1n1), never patch files
here.

## What ships on the device

What runs on a device in production (the initramfs, services, helpers in
`runtime/` and firmware handling) is POSIX sh or C. Python stays on the host
(the producers, `src/orchard`, tests): it is fine for prototyping a device
feature, but a pull request that adds a Python script or service to what the
device runs is reworked before it lands. Desktop rules are in omarchy-a's
CONTRIBUTING.md.

## One topic per pull request

Keep separate topics in separate PRs, each with a description of the problem
it solves:

- **A device:** its descriptor, firmware recipe, device tree, the driver
  changes it needs, the config options it needs and its documentation.
- **A boot or runtime path,** such as a new root filesystem source.
- **Shared build tooling:** `kernel/build`, `boot/m1n1/build`, `producers/`.
  These change every device's build.
- **CI.**

A device PR can depend on a tooling PR; say so and link it. Within a PR, split
commits by logical part. They don't need to be smaller than that.

If users, device owners or contributors would notice the change (a device, a
hardware feature, install or launch behaviour, a compatibility break), add a
line under Unreleased in [CHANGELOG.md](CHANGELOG.md). It becomes the release
notes. If you don't, we add it when the PR lands.

## How pull requests land

We usually rework a pull request to fit the kernel structure and orchard's
layout before merging it: drivers in the kernel rather than in userspace,
patches in upstream style, device data in the device layer. The rework goes
onto your PR branch, your commits keep your authorship, and the PR is merged
on GitHub, so it shows as your contribution. If you'd rather we didn't touch
your branch, say so in the PR and we'll review it with you instead.

**Read the merge comment carefully.** A merge is often partial: we merge
what fits now and record the rest. The comment on the PR says what was
changed on your branch, what was left out and why, and which follow-up work
is open. Nothing is thrown away. Your original commits stay in the history
through the merge, and code that isn't in the tree yet is tagged
`contrib/<login>-<topic>`. The device's `devices/<board>/README.md` (or its
bring-up doc in `docs/bring-up/`) lists that code under "Unmerged code" and
the follow-ups under "Open work", so you can pick them up from there.

## When something is missing: draft

When a review finds something missing (a fix, a test result, evidence, an
answer), we say exactly what in the pull request and set it to **draft**.
Add what's missing, then mark it **Ready for review** again (the button at
the bottom of the pull request): that puts it back in our next review. A pull
request that is not a draft is always waiting on us, never on you.

After three days without activity on a draft, we look at it again and decide
whether it is ready as it stands. A draft whose request goes unanswered for a
week is closed; reopen it any time once you've added what was asked.

## Sign-off

Every commit to the repositories whose work can go upstream,
[OrchardLinux/linux](https://github.com/OrchardLinux/linux),
[OrchardLinux/mesa](https://github.com/OrchardLinux/mesa) and
[OrchardLinux/m1n1](https://github.com/OrchardLinux/m1n1), carries its author's
sign-off: `Signed-off-by: Your Name <you@example.org>` (`git commit -s`), with
your real name and email. By signing off you certify the
[Developer Certificate of Origin](https://developercertificate.org/) for your
own work; upstream takes no change without it. The other Orchard repositories
(this one, tools, the distributions and the rest) need no sign-off: what you
contribute there is under the repository's licence.

- Sign off only what you wrote. Nobody claims someone else's work with their
  own sign-off.
- A commit that derives from someone else's work (another fork, another
  contributor's port) keeps that person as its author. It carries their
  sign-off only if their original work has one, or if they give it
  explicitly. Nobody adds a sign-off for someone else without their approval.
- A missing sign-off doesn't hold up a merge. We merge, then ask the author for
  it until it is there: push the signed-off commit to your branch, or post the
  exact `Signed-off-by:` line as a comment on the pull request.

## Where kernel changes go

The kernel's source is [OrchardLinux/linux](https://github.com/OrchardLinux/linux):
branch `main` for the arm64 boards, `armv7` for the 32-bit ones. Kernel work is
a pull request there, against the source; orchard holds no kernel patches. Its
checks compile every platform of the branch and run orchard's tests of the
kernel source.

Kernel work follows upstream Linux and Asahi practice: standard kernel
interfaces and frameworks, upstream commit style, and hardware described in
the shared chip or model device-tree files. A feature may start in one driver:
through the standard interface, other drivers can add it later and userspace
works with all of them. A kernel pull request is reviewed by kernel practice,
and is not asked for work that belongs in another repository, such as desktop
UI.

- Keep driver changes and device trees in separate commits: a device tree
  commit that also changes a driver hides that it changes behaviour on other
  devices.
- Build your branch with `orchard build … --kernel-tree DIR`.
- What a board needs beside its kernel (its `devices/<board>/` data, firmware
  recipe, docs) is a pull request in orchard. Orchard's builds take the
  merged kernel themselves (`kernel/README.md`); the kernel pull request
  merges first.

m1n1 works the same way: its source is [OrchardLinux/m1n1](https://github.com/OrchardLinux/m1n1),
and m1n1 work is a pull request there. `boot/m1n1/upstream.lock` names the
commit a checkout builds; CI builds m1n1 `main` as it is (see `boot/m1n1/README.md`).

## Writing kernel commits

Write commits as you would for upstream Linux:

- Subject in the subsystem's style (`Input: apple_z2: …`,
  `arm64: dts: apple: …`), one logical change per patch, and a body that says
  what changes and why.
- Hardware differences belong in match data and the device tree, selected by
  compatible. No checks for a specific machine inside shared code, and no
  module parameters for hardware behaviour.
- Bindings for new compatibles or properties go in
  `Documentation/devicetree/bindings`, in their own patch.
- The author is whoever wrote the code. If a patch derives from someone else's
  work, they stay the author, and an `[Orchard: from <repo> <commit>; …]` note
  above the sign-offs says where it comes from and what changed.
  Each author's own `Signed-off-by` follows ([Sign-off](#sign-off)).

## Kernel configuration

One config builds every device on a platform: `apple-4k` covers A7, A8 and
A8X, `apple-16k` covers A9 and later, `apple-armv7` the 32-bit boards. Its
source is the platform's defconfig in the kernel tree
(`arch/<arch>/configs/orchard_<platform>_defconfig`); change it there, with
`make savedefconfig`, in the kernel pull request. For each change, the commit
message says which options change, which device or feature needs them, and
why. That covers options you turn off too, and options you switch from module
(`=m`) to built-in (`=y`). Make a change in both arm64 defconfigs unless it's
only about the page size.

Orchard keeps no copy: every build makes its `.config` from the defconfig of
the kernel commit it builds, and each build publishes it as `config-<platform>`.

## Bring-up material

Bring-up documentation is welcome: what you measured, traced or found out, in
`docs/bring-up/` or the device's docs. It's often the only record of how the
hardware works.

Tools you used to get there stay on your fork: overlay modules, development
device trees, debug switches. Main carries the final form that boots on the
device.

## Private data

Public files contain recipes and code, not Apple firmware, calibration data,
device trees dumped from a device, or credentials. Firmware is extracted on the
user's host from the recipe in `devices/<device>/firmware.json`.

## Testing

- Run the unit tests: `PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -s tests -v`.
- Test the exact revision you submit on the device, and say in the PR how: the
  command, the image, and what worked and what didn't.
- If you change a shared driver or config, say which other devices use it.
  We test those we have (currently the iPad 6, J71b) before merging.

Unit tests don't show that a device boots. A device feature is `working` in its
descriptor only after it was seen working on the device.

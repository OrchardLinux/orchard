# Fire TV Stick (tank): LK payload and fake boot header

Ported from amonet (Copyright (C) 2019 Ilya Zhuravlev, MIT, `LICENSES/amonet.txt`),
with the tank addresses of its tank branch. Built by the armv7 recovery tools'
container (`build`, called from `boot/initramfs/recovery/build-tools-in-container`);
never by hand. What they do and where the install writes them:
[docs/bring-up/tank.md](../../../docs/bring-up/tank.md#install-onto-the-emmc-untested).
Untested on a stick.

- `lk-payload.c`, `lk-payload-start.S`, `lk-payload.ld`, `libc.c`: runs in Amazon's
  old LK from eMMC boot0 + 0x80000 → `tank-lk-payload.bin`.
- `microloader.c`, `microloader-start.S`, `microloader.ld`, `inject.py`: the code the
  boot header's return chain enters, and the 1 KiB header → `tank-microloader.bin`.
- `common.h`: the LK build's addresses (amonet). They fit one LK build only.

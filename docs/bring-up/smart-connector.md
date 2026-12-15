# Smart Connector

How a keyboard case on the iPad's Smart Connector reaches iPadOS, and what
it takes under Linux. The protocol is read from the iPadOS 17.7 kernelcache
for T8020 (`AppleOrion`, `IOAccessoryManager`, `AppleCS46L21IDBD`,
`AppleAuthCPI2C`). It was tested on an iPad 8 (J171a) with a Logitech
Rugged Combo 3 (046d:d10b, model Y-U0073, firmware 21.01.0017).

Orchard's kernel describes the controller on the iPad 8, iPad Air 3 and
iPad 9 (`apple,bellatrix-smart-connector`) and binds no driver to it.
`orchard-smart-connector` does the steps below from userspace through
`i2c-dev` and hands the keyboard to the kernel through `uhid`
([keyboards.md](../keyboards.md#smart-connector-keyboards)). Letters,
modifiers and the consumer keys all work, and the keys keep working after
s2idle.

## Boards

From Apple's device trees in the IPSWs that `firmware.json` pins
(`/arm-io/i2cN/orion-ic`):

| Boards | SoC | Chip | Bus, address | Interrupt | `function-enable` | Linux today |
|---|---|---|---|---|---|---|
| J171a/J172a (iPad 8), J217/J218 (iPad Air 3) | T8020 | Bellatrix, rev 0x11 | i2c2, 0x13 | aop-gpio 22 | aop-gpio 23 | i2c2 disabled |
| J181/J182 (iPad 9) | T8030 | Bellatrix, rev 0x11 | i2c2, 0x13 | aop-gpio 23 | aop-gpio 22 | i2c2 disabled |
| J317–J321x (iPad Pro 3), J417–J421 (iPad Pro 4) | T8027 | Bellatrix, rev 0x11 | i2c2, 0x13 | aop-gpio 22 | none | i2c2 disabled |
| J171/J172 (iPad 7) | T8010 | Bellatrix, rev 0x11 | i2c1, 0x13 | aop-gpio 13 | none | `apple,bellatrix` (`apple_bellatrix_power`, reads only) |
| J120/J121, J207/J208 (iPad Pro 2) | T8011 | Bellatrix, rev 0x11 | i2c1, 0x13 | gpio 213 | aop-gpio 24 | `apple,orion-bellatrix-vbus` (ADC) |
| J127/J128, J98a/J99a (iPad Pro, 1st gen.) | S8001 | `orion,micro` | i2c1, 0x70 | gpio 216 | none | nothing |

The iPad 9 swaps the interrupt and enable lines, so a driver takes both
from the device tree. The first iPad Pros use a different chip
(`AppleOrionMCU`), and nothing below is checked on it. The iPad Pro 3 and
4 set `supports-hsaid` on `orion-ic` and have `uart6/hsaid-uart`, so
iPadOS may move their data to the high-speed UART path
(`AppleOrionHSAIDBus`); that is not checked. On the iPad 7, iPad Pro 2,
iPad 8, iPad Air 3 and iPad 9 all data goes over Bellatrix's I2C
registers.

## Bellatrix registers

Bellatrix has the same ID-bus engine as Tristar (`apple_tristar_idbus.c`),
with a different send sequence.

| Reg | Meaning |
|---|---|
| 0x00 | CONTROL. Bit 0 disables the ID bus: setting it drops an attached accessory, and only a chip reset brings it back. iPadOS clears it in `_initIC`. Bit 2 is high-speed mode. Bit 4 is ADC mode. |
| 0x01 | Power switch. Bit 6 = accessory power off. iPadOS writes the shadow value 0x03 with bits 5:4 cleared (reads back 0x33). |
| 0x02 | Bit 0 = high current (1200 mA instead of 50 mA) |
| 0x03 | Set to 0x38 when 0xd1 reads 0xa0 (`getChipRevision`) |
| 0x05 | ID-bus control: 0x04 BREAK, 0x08 bus reset |
| 0x06 | Bits 5:4 = 10 for low-speed mode (`setHighSpeedMode(0)`). Reset value 0x00 leaves the read path dead. |
| 0x0c | STATUS. 0x80 = accessory present, 0x04 = gone |
| 0x0d | EVENT, write to clear: 0x02 unknown, 0x04 connection changed, 0x08 digital ID, 0x10 response ready, 0x20 CRC error |
| 0x10, 0x11 | faulta, faultb (0x11 bit 4 = dock removed) |
| 0x16, 0x17 | CON_DET, status 1/2 |
| 0x20–0x61 | ID-bus RX window from 0x20, TX window ending at 0x61 |
| 0x73 | Reads 0x74 once the chip is up after a reset |
| 0x74 | 8 bytes: last Get-ID reply with CRC |
| 0xa0–0xa5 | ADC: channel 0xa0, status 0xa2 bit 0, result 0xa4 + 0xa5 bits 1:0 |
| 0xd1 | Chip revision |

## Bring-up

1. Reset the chip as `AppleOrionBellatrix::resetIC` does, where the board
   has `function-enable`. Hold it low for 10 ms, then high, wait 5 ms, then
   poll 0x73 until it reads 0x74. Clear CONTROL bit 0. About 0.3 s later
   STATUS reads 0x80 with a case attached.
2. 0x06 = 0x20 (bits 5:4 = 10) and CONTROL bit 2 cleared, as
   `handleDetectChange` does on every attach. Without this, reads return
   only `BA`.
3. 0x03 = 0x38 if 0xd1 reads 0xa0.
4. Accessory power on: 0x02 bit 0 = 1, 0x01 = 0x03.

An ID-bus reset (0x05 = 0x08) after a working session drops the case.
The chip reset brings it back.

## ID-bus commands

Send as `AppleOrionIDBus` does: write 0x20 = 0, then one block write
starting at `0x60 - tx_len` that holds the request in reverse order, the RX
length byte `(rx_len - 1) << 1` (lands in 0x60) and the GO byte
`((tx_len - 1) << 1) | 1` (lands in 0x61). Two separate writes, as Tristar
takes them, do not work. Wait for EVENT 0x10 or for 0x61 bit 7 to clear.
The reply starts at 0x20 without its CRC, which the chip checks.

For these commands `rx_len` must not be larger than the real reply. If it
is, the engine hangs until a bus reset. The bulk frames below are
different: the host reads every bulk reply with the whole window (5 bytes
of header and 0x3a of data), and the engine finishes with a shorter one.

| Request | Reply | Notes |
|---|---|---|
| `74 00 00` Get-ID | `75 00 f2 01 00 00 00` | Rugged Combo 3 |
| `72` Get-State | `73 00 00 00 00` | |
| `70 80 00` Power | `71` | as iPadOS's `handleIDBusCommand` |
| `B0` | `B1 10 05` | bulk transport version 0x10, 5 endpoints |
| `B2 n` | `B3 n fh fl` | function of endpoint n |

The Rugged Combo 3's endpoints are 0 = HID (function 2), 1 = I2C tunnel
(3), 2 = iAP (4), 3 = External Accessory (1) and 4 = power delivery (5).

## Bulk transport

From `IOAccessoryIDBusBulkData`:

- Write: `BD seq flags rxlen opcode endpoint data…`. Bit 7 of `flags`
  means more frames follow. `rxlen` is the largest reply the host takes
  (0x3a). `seq` starts at 1 and counts per frame.
- Reply: `BE seq flags opcode endpoint data…`, where `flags & 0x3f` is the
  data length and bit 7 means more parts. Get them with `BF seq rxlen`,
  `seq` + 1 per part. A part can be fetched again with the same `seq`, so
  read the 5-byte header first, then the part with its exact length.
- Read: `BB seq rxlen`, where `seq` is the number of the next `BC`
  expected (1, 2, 3 …). The reply is `BC seq flags opcode endpoint data…`,
  or `BA 00 00 00 00` when there is nothing. Leave a `BB` running until the
  chip answers. A `BB` aborted with 0x60 = 0x01 loses its data.
- Some opcodes get no reply at all (for example 0x60 on any endpoint). The
  engine then hangs until a bus reset.

## HID (endpoint 0)

`IOAccessoryIDBusHIDDevice` sends only three opcodes:

- 0x0C start, no data. The reply 0x0D carries 153 bytes: VID 046d,
  PID d10b, one byte 0x09, then the 148-byte HID report descriptor.
- 0x01 GetReport `[type + 1, id]`. The case does not answer it for
  report 1.
- 0x10 SetReport `[type + 1, id, data…]`

Input comes as `BC` with opcode 0x11 (`RetHIDReportRead`) or 0x22
(`RetHIDReportMultipleRead`). Reports from the Rugged Combo 3:

- Report 1: `01 modifiers key1…key6` (no reserved byte)
- Report 2: usage 0x66 Keyboard Power, `02 01` on the first key after a
  pause
- Report 3: 15 consumer bits (brightness, media, volume, search, …)

A host can hand the descriptor and reports to `hid_allocate_device` and
`hid_input_report`; `hid-generic` then does the rest.

## I2C tunnel (endpoint 1)

The case's MFi authentication coprocessor (2.0C, version 5, device ID
0x200) sits at I2C address 0x10 behind endpoint 1. `AppleCS46L21IDBD`
sends:

- `0x71 [addr, read_len, write data…]`
- reply `0x70 [status, read data…]`: status 04 = ok, 01 = NAK or busy,
  retry

Write the register, wait 10 ms, then read, as Apple does; the chip sleeps
between accesses. `0x69` reads the OTP block (reply 0x6a).

## What unlocks the keys

The case sends no key reports until the host has done this. The order is
the prototype's; step 2 is what iPadOS sends, and nobody has checked
whether the case needs it.

1. HID start (0x0C) on endpoint 0.
2. External Accessory start `0x0D` and open `0x3F` on endpoint 3.
3. MFi authentication through the tunnel, as `AppleAuthCPI2C`. Read the
   certificate length (0x30) and the certificate (0x31…, 908 bytes). Write
   the challenge length (0x20) and a 20-byte challenge (0x21). Start with
   0x10 = 01, poll 0x10 until the upper nibble is nonzero, then read the
   signature length (0x11) and the signature (0x12). The case watches its
   coprocessor: without the certificate read it never starts iAP2.
4. The case then sends the iAP2 detect `ff 55 02 00 ee 10` on endpoint 2
   (opcode 0x02, case to host). Send it back (opcode 0x01). The case sends
   SYN, the host answers SYN+ACK with the same link parameters, and the
   case ACKs.
5. The first control-session message must be `AuthenticationSucceeded`
   (0xAA05). Any other message first, even StartIdentification, restarts
   the case's firmware, and it drops off the bus.
6. StartIdentification (0x1D00). The case sends IdentificationInformation;
   answer IdentificationAccepted (0x1D02).
7. Answer StartPowerUpdates (0xAE00) with a PowerUpdate (0xAE01).

From then on, `BB` reads return the HID reports. Without steps 4–7 no
report arrives, not even a consumer key.

## Pitfalls

- CONTROL bit 0 drops an attached accessory. `apple-orion-vbus` on the
  iPad Pro 2 expects exactly 0x81 and 0x91 in CONTROL, so it fails once
  bit 0 is cleared (orchard#908). ADC mode alone (bit 4) leaves the case
  attached.
- Accessory power off and on (0x01 = 0x43, then 0x03) restarts the case.
  It then answers only `BA` until the host starts again from the HID
  start. A healthy session leaves a `BB` open until a key comes; a case
  that answers `BB` with `BA` again and again has restarted.
- While the coprocessor signs, Bellatrix reports a new digital ID (EVENT
  0x08) and its Get-ID reply overwrites the start of the RX window. Ask
  again for a tunnel reply that comes back garbled.
- The interrupt line (aop-gpio 22 on the iPad 8) stays high whatever
  happens on the bus, with every mask in 0x0e that was tried; Linux
  cannot request edges on it either. The service polls instead.
- The case keeps its session through s2idle; typing works after resume
  without a new handshake.
- Apple's accessory firmware catalogue has no entry for the Rugged Combo 3
  (`MobileAccessoryUpdate_X533c_EA`), so there is nothing to update.

## Open

- The first-generation iPad Pros (`orion,micro`, orchard#755)
- Apple's own Smart Keyboard and other cases
- The power delivery endpoint: the case acks iPadOS's PDOs but sends
  no request
- A kernel driver: one Bellatrix driver per board that owns the chip,
  instead of `apple_bellatrix_power` and `apple-orion-vbus` beside the
  userspace service
- The controller's interrupt (it would let the service sleep instead of
  polling)

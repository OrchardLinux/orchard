# J320 USB-C charging in Linux

How USB-C charging was brought up on the iPad Pro 12.9-inch 3rd generation
(J320/J320X, `iPad8,5`/`iPad8,6`, A12X / `T8027`). Unlike the Lightning boards
in [charging/](charging/README.md), nothing in Linux negotiates a charge
current here: the SMC owns the charger and the USB-C controller negotiates the
contract. The only requirement is that the boot chain not leave the USB-C
controller hung.

Evidence vocabulary follows [charging/README.md](charging/README.md):
**Hardware** is measured on a J320; **Inferred** is reasoning, not measured.

## Result (2026-12-26)

| Piece | J320 state | Evidence |
|---|---|---|
| AC input seen by the SMC | `macsmc-ac` online, 15 W input limit | Hardware |
| Battery gauge | `macsmc-battery` reports capacity, voltage, current, status | Hardware |
| Active charge from below full | `status=Charging`, `current_now` positive (about +465 mA into the pack), pack voltage rising | Hardware |
| Re-attach after unplug | Power re-recognised after unplug/replug; the controller does not wedge on detach | Hardware |
| Dedicated USB-C controller driver (`tipd`, i2c `0-0038`) | Not loaded, not required | Hardware |

Read with the standard `power_supply` class:

```sh
cat /sys/class/power_supply/macsmc-ac/online           # 1
cat /sys/class/power_supply/macsmc-battery/status      # Charging
cat /sys/class/power_supply/macsmc-battery/current_now # positive = into the pack
cat /sys/class/power_supply/macsmc-battery/capacity
```

Measured on Omarchy A on J320: up over 6 minutes, stable; at 93 % the pack
took about +465 mA with the voltage climbing 4.097 -> 4.103 V, `macsmc-ac`
online at a 15 W input limit. The rate is gentle near a full pack (about
1.9 W through a board USB-A path); a direct USB-C wall source may be faster
(not yet measured).

## How it works

```
USB-C source -- ACE USB-C controller (ADT: usbc,cd3217, i2c 0x38) -- PD contract
                       | stays alive through boot
                       v
                 SMC (macsmc) -- runs the charger -- battery
                       |
                 power_supply: macsmc-ac, macsmc-battery
```

- The SMC negotiates and runs the charge loop itself; Linux only reads and
  reports it through `macsmc`. There is no software input-limit loop to write,
  unlike the D2365/Tristar boards. *(Hardware: charging proceeds with no such
  driver loaded. Inferred: the SMC does the negotiation.)*
- The ACE USB-C controller (the ADT node `usbc,cd3217`) must still be
  answering when Linux starts. If it is, the contract holds into Linux and the
  SMC charges.

## The one dependency: keep the USB-C controller alive through boot

On a plain boot the ACE is left powered but hung before iBSS, so the SMC never
gets a contract and the pack only discharges. That is a boot-chain problem,
not a Linux one, and it is resolved before Linux runs. For reference the
controller lives on `T8027` at i2c `0x38`; its data/clock are GPIO 204/205,
the DFU-status wire is GPIO 203, and the interrupt to the AP is GPIO 211.

Keeping it alive is done in the boot tool, not in Orchard, and the method and
a stage-by-stage trace are written up externally:

- usbliter8-t8027 issue #3:
  <https://github.com/burnegg/usbliter8-t8027/issues/3>

That write-up does not contain, and this page does not need, any Apple
startup-code payload: extract your own from your own device, per
[CONTRIBUTING](../../CONTRIBUTING.md)'s "Private data" rule.

## Open / not yet done

- *Inferred:* whether Orchard's own boot path (Pongo + m1n1) leaves the ACE
  alive, or whether it needs the same controller nudge the external tool does.
  Not tested. If it hangs the ACE, the nudge would belong in the pre-iBSS
  stage ([OrchardLinux/m1n1](https://github.com/OrchardLinux/m1n1)), since the
  controller is already hung by the time m1n1 runs.
- A normal-versus-nudge control run, and a direct USB-C wall-charger rate
  measurement.
- Shared T8027 work is tracked in
  [Orchard issue #343](https://github.com/OrchardLinux/orchard/issues/343).

# BenchPod v4 pogo fixture

A passive fixture for flashing and testing BenchPod v4 digital boards. Eight SMD pogo pins touch two
groups of test pads on the bottom of the pod:

- **J10** (6 pads, right of the STM32): SWD, NRST and the USART2 console.
- **J12** (2 pads, next to the input eFuse U57): 5 V and GND.

The fixture board lies flat in a printed stand with a toggle clamp lever (benchpod-private,
`enclosure/pogo_fixture_stand.py`). Per pod: drop it on the four pins, push the lever down, flash,
lift the lever.

The board is drawn in the same coordinates as `../benchpod-digital/vbench-pod.kicad_pcb`, so every
hole and pin lines up with the pod.

## Parts

| Ref | Part | Notes |
|---|---|---|
| P1–P8 | BAT WIRELESS BWCD-L6.5W2.0H2.0, LCSC C2826552 | SMD pogo pin, 6.5 mm, 2.0 mm plunger out, 100 g; JLC reflows them. In the BOM and placement files. |
| J1 | Bossie BX-PZ2.54-1-8PWZ, LCSC C49326132 | 1×8 right-angle pin header, 2.54 mm; goes to the controller pod, the pins hang over the bottom edge. JLC can place it (through-hole). |
| H1, H2 | 6.4 mm holes (no part) | The stand's posts under the pod's H11/H14 come up through them |
| H3, H4 | M2.5 plated holes (no part) | M2.5×6 screws into the stand's floor |

Every part has an LCSC number, so JLC can assemble the whole board: the BOM has two lines (8 pogo pins, 1 header). The pogo pins have a 3D model (`../libs/3dmodels/BWCD-L6.5W2.0H2.0.step`), so they show in KiCad's 3D viewer.

The stand holds the pod 5.5 mm above the fixture board, which presses the pins 1.0 mm.

## Pin map

| Pin | Pod pad | Net | J1 |
|---|---|---|---|
| P1 | J10.1 | GND | 5 |
| P2 | J10.2 | SWCLK | 4 |
| P3 | J10.3 | NRST | 6 |
| P4 | J10.4 | SWDIO | 3 |
| P5 | J10.5 | USART2_TX (the pod's console out) | 7 |
| P6 | J10.6 | USART2_RX | 2 |
| P7 | J12.1 | +5V_EFUSE (before the pod's input eFuse) | 8 |
| P8 | J12.2 | GND | 5 |

J1: 1 GND, 2 POD_RX, 3 SWDIO, 4 SWCLK, 5 GND, 6 NRST, 7 POD_TX, 8 POD_5V.

## Using it

Wire J1 to a controller BenchPod. Use its target power for POD_5V, three LA channels for SWDIO,
SWCLK and NRST, and a UART receive channel on POD_TX. A loop on the controller then:

1. Keeps target power on, current-limited, and waits until the pod draws current.
2. Waits for the boot banner on the UART.
3. Flashes the pod over SWD.
4. Reads the self-test result and shows pass or fail.
5. Waits for the current to drop when the pod comes off.

## Rules for using it safely

All eight pogo pins are the same height, so ground does not make contact before 5 V and the
signals. Follow these rules, and build them into the controller's loop:

- **Power only with the lever down.** Switch POD_5V on after the lever is down (an operator key or
  a lever switch) and off before the lever goes up. Do not leave it on while a pod goes on or comes
  off: step 1 above should wait for that signal instead of keeping power on.
- **Limit the current to less than 1.5 A.** P7 is the only 5 V pin and one pogo pin is rated 1.5 A.
- **Keep SWDIO, SWCLK, NRST and the UART released** until 5 V is stable, and release them again
  before power goes off.
- **No USB-C on the pod while it is in the fixture.** POD_5V reaches the pod before its input
  eFuse, on the same node as the USB-C VBUS pins, so a connected cable puts two supplies in parallel.
- **Mark pin 1 on the J1 cable.** J1 is an open 1x8 header without a key. Plugged in backwards,
  5 V (pin 8) meets GND (pin 1).
- **Handle with ESD care.** On the v4 pod the NRST pad goes straight to the MCU's reset pin with
  only a 100 nF capacitor, so the fixture is where that pin is exposed. Add a series resistor in the
  fixture's NRST wire if it needs more protection.

Reset timing on v4: a reset pulse on NRST should last at least 100 µs, then wait at least 5 ms
before talking to the pod.

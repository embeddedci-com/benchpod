# BenchPod

**NOTE1: Some tagged versions will have obvious mistakes in them, but as those got built, they're in the repo for historical reasons.**

**NOTE2: Don't build these boards yourself without any necessary changes. The current tagged versions are not production-ready yet.**

**An open hardware bench tool with sensor sim, CAN, analog I/O, and power control, with a Python SDK and pytest integration.**

Embedded teams often end up with a bench full of equipment that's hard to share, hard to automate, and difficult to use remotely. Setting up tests often means being physically present, and that doesn't scale well across a team.

BenchPod is an attempt to make that easier. One board with sensor simulation over I2C and SPI, CAN bus, analog input and output, programmable power control, a logic analyzer, and an FPGA for fast protocol mocking, connected over Ethernet or USB (Wi-Fi through the separate Wi-Fi bridge) so it can be shared across a team or accessed remotely. A Python SDK and pytest integration make it straightforward to go from manual bench work to automated tests without changing your setup.

This repo contains the KiCad source files for the board, plus the SPICE simulations used while designing the analog front ends.

---

## What's in this repo

```
pcb/
  benchpod-digital/              # Digital board (KiCad project, v3r2 to v4)
    mcu, memory, fpga, LogicAnalyzer, la-pulls, headers, dut-power,
    module-link, can, ethernet, usb, power, regulators
  benchpod-analog/               # Analog module (v3r3 to v4)
    analog-power-v2, analog-power-5v-6v, analog-power-logic-ref, analog-switching,
    analog-to-digital-v2, digital-to-analog-v2, module-connector, power
  wifi-bridge/                   # Wi-Fi bridge (Ethernet to Wi-Fi, USB-C powered)
    esp32, ethernet, power, programming
  benchpod-pogo-fixture/         # Pogo-pin fixture for flashing and testing v4 digital boards
  libs/                          # Shared symbol, footprint, and 3D-model libraries

datasheet/                       # Datasheet sources (Markdown) and PDF build
tools/
  jlc/                           # JLCPCB export with safety checks
  pcb/                           # Silkscreen helper for v4

spice/                           # LTspice / ngspice simulations for the analog front ends
  adc-v1/  adc-v2/  dac-v2/
```

Library paths in `fp-lib-table`, `sym-lib-table`, and the PCB are stored relative to
the project (`${KIPRJMOD}/..`), so the project opens in KiCad straight after cloning.

---

## Which board do I have?

The board name is printed on the silkscreen (for example "BenchPod v3-r1"). Find it in the table
below to get the git tag with the exact design files for your board:

| Silkscreen | Board | Tag | KiCad project | What changed |
|---|---|---|---|---|
| BenchPod v3 | Analog + digital | `analog-v3` | `pcb/benchpod` | First v3 board. STM32H563ZIT6, INA238 current monitors. |
| BenchPod v3-Digital | Digital only | `digital-v3` | `pcb/benchpod-digital` | First digital-only board: the v3 without the analog section. STM32H563ZGT6 (1 MB flash), INA226 current monitors. |
| BenchPod v3-r1 | Analog + digital | `analog-v3r1` | `pcb/benchpod` | STM32H563ZGT6 and INA226 like the digital board. Monitors the pod's own current (INA226 at 0x41). The 5.5 V analog rail comes from a 7 V boost instead of the 14 V rail, so U50 no longer runs hot. TPS65131 compensation caps fixed. THS4551 and TPS7A2050 in their smaller packages (RUN, DQN). |
| BenchPod v3r2-Digital | Digital only | `digital-v3r2` | `pcb/benchpod-digital` | Monitors the pod's own current (INA226 at 0x41). |
| BenchPod v3-r2 | Analog + digital | `analog-v3r2` | `pcb/benchpod` | One DAC8554 quad DAC (a channel per output) replaces the DAC8551 and its two TMUX1104 muxes. The ±14 V supply starts off and the firmware switches it on. 0.1 % resistors around the ADC driver for a smaller zero offset between pods. Fixed 9.1 pF ADC compensation instead of the trimmer. SWD and USART2 on DNP 2x2 headers instead of H1-H3. More ESD clamps (USB CC, +1V8, LA_VCCIO, the 0-5 V SMA). Board revision strap 2.70 V. |
| BenchPod v3r3-Digital | Digital only | `digital-v3r3` | `pcb/benchpod-digital` | 24-pin FFC connector (CN1) for the analog module. The module 5 V and the USB-A bridge 5 V are switched by SY6280AAC power switches, with TVS diodes on the 5 V outputs. 3.3 V buck becomes a TPS62130A with a 2.2 uH inductor. PSRAM in SOP-8. Ethernet EMI changes from the Microchip and TI reference designs: RJ45 chassis ground straight to GND, center taps fed through a 0 ohm resistor, 8.2 pF on the four data lines, a flow-through TPD4E05U06 ESD clamp. 100 nF + 470 pF at the J4, J5 and J6 terminals. Connectors placed for the enclosure. |
| BenchPod v3-r3-analog | Analog module | `analog-v3r3` | `pcb/benchpod-analog` | First analog module: the analog section on its own board, connected to the v3r3 digital board by a 24-pin FFC (CN1). Front-panel connectors for the enclosure: a lead-free BNC for the ADC input (ready for 10x probes), pluggable terminal blocks for the DAC outputs (one 6-pin block) and the 4-20 mA loop. Module ID EEPROM. +3V3 from an AP2112K-3.3. |
| BenchPod v3-r4-analog | Analog module | `analog-v3r4` | `pcb/benchpod-analog` | ADC low range: relay K5 switches the input divider from ±32.8 V to ±5.46 V for 6x the resolution. |
| BenchPod v4-Digital | Digital only | `digital-v4` | `pcb/benchpod-digital` | First board with built-in 5 V I/O: an LSF0108 level shifter on every LA channel, 1.8, 3.3 or 5 V, J1 pin 21 as the switched and measured reference. Pull-up or pull-down with 10k, 2.2k or both on every channel (two TCA6416A). Switched DUT supplies on J1: pin 17 3.3 V behind a current-limited switch (SY6280AAC, about 1.45 A), pin 18 1.8 V from its own regulator (AP2112K-1.8, about 250 mA continuous). Current limit on the 3.3 V LA bank feed (SY6280AAC, about 0.68 A) and a 1k bleeder on J1 pin 21, with more decoupling at the level shifters and the pin 21 switch. Pull-ups on the two unused ROM bootloader inputs (PA10, PB5). ESD protection on the reset and boot buttons (100 nF and a series resistor at each switch). Labels and pin-1 marks on the power terminals. USB-A host port for the DUT's own USB (flashing and USB host). Second board revision strap. Memory-mapped W25Q. Ordered, not yet brought up. |
| BenchPod v4-Analog | Analog module | `analog-v4` | `pcb/benchpod-analog` | 4-20 mA input behind a 30 mA limiter with a 100 ohm sense resistor. DAC clock and data swapped on the flat cable (pairs with the v4 digital board). More ESD clamps. Labels and pin-1 marks on the terminals. Module EEPROM revision 4.0. Ordered, not yet brought up. |

To get the files for your board, check out its tag:

```
git checkout analog-v3r1
```

Every tag holds all KiCad projects; use the folder from the table. `pcb/benchpod` (the single board) exists only in the tags up to `analog-v3r2`. Older boards: `v1.0.0` and
`v1.0.1` are v1, `v2.0.0` is v2.

The v3 tags used to be named `v3.0.0` (now `analog-v3`), `v3.0.1-digital` (now `digital-v3`),
`v3.0.1-analog` (now `analog-v3r1`) and `v3.0.2-digital` (now `digital-v3r2`).

v4 is the first board with 5 V I/O. It was called digital v3r4 and analog module v3r5 while it
was designed; the feature jump made it a major version. A v4 digital board needs a v4 analog
module (or both older): the DAC lines on the flat cable are swapped.

One firmware runs on all v3 and v4 boards. The pod's own current needs firmware newer than 3.5.1.
The v3-r2 board needs firmware newer than 3.9.4: older firmware runs it as a v3-r1 and its DAC
outputs and ±12 V stay off.

## Wi-Fi bridge

`pcb/wifi-bridge` is a small ESP32-WROOM-32E board that puts a BenchPod on Wi-Fi through its RJ45
port. It is powered over USB-C (power only), flashed once over a Tag-Connect TC2030 (ESP-Prog
pinout) and updated by the pod over Ethernet afterwards. The silkscreen says "WiFi Bridge rev3" (tag `wifi-bridge-rev3`).
Rev3 replaces the 3.3 V buck with a forced-PWM TLV62569A and adds a ferrite pi filter at the USB-C
input, to keep the buck's switching noise off the cables. It also has a damper at the buck input against hot-plug
overshoot, grounded button frames with a capacitor and series resistor on each button line, and the
USB-C shell tied straight to ground. `tools/jlc/jlc-export wifi-bridge` runs the
safety checks and writes the gerbers, BOM and placement files for JLCPCB (see `tools/jlc/README.md`).

---

## License

Hardware (schematics, PCB layout) is released under [CERN OHL-W v2](https://ohwr.org/cern_ohl_w_v2.txt).

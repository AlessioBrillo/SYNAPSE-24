# Wiring sheet — Kit 2.0

The one place for the pins and the power path; `BRINGUP_SOP.md` has the procedure and the safety rules. The pin map is
`config/hardware.yaml`, and `tests/test_docs_pins.py` holds this table to it. **Nobody has wired this on a bench yet.**
Breakout silkscreens differ between sellers: match each signal by its function and check your board's own page.

## Connections

```
                    ┌──────────────── ESP32-S3 DevKitC-1 N8R8 ────────────────┐
  MAX30001/3  SCLK ─┤ 12                                                  3V3 ├─► VCC of every breakout
  (ECG, SPI)  SDI  ─┤ 11                                                  GND ├─► GND of every breakout
              SDO  ─┤ 13                                                      │
              CS   ─┤ 14                          8 (SDA) ──┬── MAX30101 (PPG, 0x57)
                    │                             9 (SCL) ──┼── ICM-42688-P (IMU, 0x68: AD0→GND, CS→3V3)
  MAX30101    INT  ─┤ 5                                     └── INA219 (power, 0x40)
  ICM-42688-P INT  ─┤ 6                                                       │
                    └─────────────────────────────────────────────────────────┘
  Electrodes ─► ECG breakout: two only (placement in BRINGUP_SOP.md §0)
  Not connected: GPIO 1, 4 (battery divider), 10 (G2 sync), 15; the ECG interrupt pin
```

## Pins

| Signal | GPIO |
|---|---|
| MAX30001 / MAX30003 SCLK | **12** |
| MAX30001 / MAX30003 SDI (MOSI) | **11** |
| MAX30001 / MAX30003 SDO (MISO) | **13** |
| MAX30001 / MAX30003 CS | **14** |
| MAX30101 + ICM-42688-P + INA219 SDA | **8** |
| MAX30101 + ICM-42688-P + INA219 SCL | **9** |
| MAX30101 INT | 5 |
| ICM-42688-P INT | 6 |
| ICM-42688-P **CS** | **3V3** (it chooses the bus: high = I²C, low = SPI and nothing answers at 0x68) |
| Battery divider (optional) | **4** (ADC1_CH3), not wired on the bench: the bench images report the battery as not available |
| All VCC | 3V3 (the PPG board must make its own 5 V for the green LED: `PROCUREMENT.md`, "The green LED needs 5 V") |
| All GND | GND |

I²C addresses: 0x57 (PPG), 0x68 (IMU, **AD0 tied low**: there is no 0x69 image for this kit), 0x40 (INA219). The ECG
interrupt pin is not used. GPIO 1 and 15 stay free; GPIO 10 is the G2 sync line, leave it unconnected.

> **GPIO 26-37 are not usable on the DevKitC-1 N8R8**: 26-32 are the SPI flash and 33-37 the octal PSRAM. Earlier revisions of this document put signals on GPIO 27, 34 and 36; do not wire those.
> The pin map is `config/hardware.yaml` / `firmware/esp32_band/config/Kconfig`;
> `tests/test_firmware_first_light.py` fails if two functions share a pin or one lands on 26-37.

## Power on battery

**Every on-body step and the soak:**

```
LiPo+ ─► INA219 VIN+ │ INA219 VIN− ─► buck-boost VIN │ buck-boost 3V3 OUT ─► DevKit 3V3 pin
LiPo− ─────────────── GND (INA219, buck-boost, DevKit, every sensor) ────────────────────
```

- The regulator is a **3.3 V buck-boost** (PROCUREMENT row 18). A charged cell is 4.2 V, above
  the ESP32-S3's 3.6 V limit, so it never goes on the 3V3 pin directly; on the 5V pin the
  DevKit's LDO drops out as the cell falls below ~3.6 V and the rail sags.
- **USB unplugged** while the regulator feeds 3V3: with both, the DevKit's LDO and the module
  drive the same rail. Flash and configure on USB with the battery disconnected, then swap.
- The INA219 sits on the **battery side**, so it measures what the cell delivers (regulator
  losses included), which is what the soak runtime depends on.
- The battery divider (GPIO 4) is not wired on the bench: the bench images report the battery
  as not available.
- **Every run judged by the validator is on battery, off the body too** (T05, T11, T12, T13): on USB the
  current does not go through the INA219 and `measured_power_in_kit_envelope` fails.

**INA219 goes in series with the rig's supply, not on a tap.** The monitor
measures the current through its shunt: battery+ → INA219 `VIN+`, INA219
`VIN−` → the regulator that feeds the ESP32-S3 and every sensor (diagram above). With
only the I²C wires attached the POWER stream will happily report `0 mA`, and a
zero reading is indistinguishable from a working measurement. Before the first
session, verify the reading against a **known load** (a resistor drawing a
known current from the same rail); the ratio measured/expected must be ~1
(§4a). The 0.1 Ω shunt and address 0x40 are declared once in
`config/hardware.yaml` (`metadata.ina219_config`); `tools/generate_contracts.py`
generates the C macros the driver uses, and `tools/check_contract.py` fails on
drift. Do not edit Kconfig to change a shunt: change the contract.

## Pull-ups

Add 4.7 kΩ pull-ups on SDA/SCL if your breakouts do not include them — a
missing pull-up presents as `ESP_ERR_NOT_FOUND` on the PPG PART_ID. **The common purple
MAX30102 breakout pulls SDA/SCL up to its own 1.8 V regulator**: on a 3.3 V bus the other
parts may not read a 1.8 V high reliably. Check with the multimeter (SDA idle, nothing
transmitting): if it reads ~1.8 V, cut or remove that breakout's pull-ups (or move them to
3.3 V) and keep the 4.7 kΩ to 3V3.

## Before the first power

With a multimeter, USB and battery disconnected: no short between 3V3 and GND; each row of the table has continuity; the
IMU's AD0 goes to GND and its CS to 3V3. Then `BRINGUP_SOP.md` §1.

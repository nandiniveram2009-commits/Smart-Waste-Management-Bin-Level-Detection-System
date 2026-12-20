# Hardware Wiring & Power Design

## Pinout Table

| Peripheral | Pin | ESP32 GPIO | Notes |
|---|---|---:|---|
| **HC-SR04** | VCC | `5V / VIN` | Sensor requires 5V for reliable ultrasonic bursts |
| **HC-SR04** | GND | `GND` | Common ground |
| **HC-SR04** | TRIG | `GPIO5` | 3.3V logic HIGH is accepted as trigger by HC-SR04 |
| **HC-SR04** | ECHO | `GPIO18` | **MUST pass through 5V → 3.3V voltage divider** |
| **DHT11/22** *(opt.)* | VCC | `3.3V` | 3.3V compatible |
| **DHT11/22** *(opt.)* | DATA | `GPIO4` | Add 10 kΩ pull-up to 3.3V if bare sensor (module has built-in) |
| **MQ-135** *(opt.)* | VCC | `5V` | Heater requires 5V |
| **MQ-135** *(opt.)* | AO | `GPIO34` | ADC1 input-only pin (keep AO ≤ 3.3V or add divider) |
| **Buzzer** *(opt.)* | + | `GPIO25` | Active 3.3V buzzer |
| **Alert LED** *(opt.)* | Anode | `GPIO26` | Through 220 Ω current-limiting resistor to GND |

---

## Voltage Divider Explanation (HC-SR04 ECHO → ESP32 GPIO18)

The ESP32 GPIOs are **3.3V tolerant only**. Connecting the HC-SR04's 5V `ECHO` output directly to `GPIO18` can damage the ESP32 over time. We use a resistor voltage divider:

```text
                R1 = 1 kΩ
HC-SR04 ECHO (5V) ──[ 1kΩ ]──┬──> ESP32 GPIO18 (3.33V)
                             │
                          [ 2kΩ ]  R2 = 2 kΩ
                             │
                            GND

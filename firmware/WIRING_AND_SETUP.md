# ESP32 Hardware Wiring & Enclosure Setup Guide

## 1. Component List
- **Microcontroller:** ESP32 DevKit v1 (Wi-Fi enabled, 3.3 V logic)
- **Level Sensor:** HC-SR04 Ultrasonic Distance Sensor (5 V VCC)
- **Gas / Odor Sensor (Optional):** MQ-135 Air Quality Sensor
- **Temp / Humidity (Optional):** DHT11 or DHT22
- **Local Alert (Optional):** LED / 5 V Relay + Active Buzzer
- **Power (Outdoor Deployment):** 5 V Solar Panel + TP4056 Li-ion Charger + 18650 Li-ion Battery + IP65 Enclosure

---

## 2. Safe Wiring Connections

| Module | Module Pin | ESP32 Pin | Notes |
|---|---|---|---|
| **HC-SR04** | `VCC` | `5V / VIN` | HC-SR04 requires 5 V supply |
| **HC-SR04** | `GND` | `GND` | Common ground |
| **HC-SR04** | `TRIG` | `GPIO 5` | 3.3 V trigger pulse works reliably |
| **HC-SR04** | `ECHO` | `GPIO 18` | **Use a voltage divider (5 V → 3.3 V)**: e.g., `1 kΩ` from ECHO to GPIO 18 and `2 kΩ` from GPIO 18 to GND |
| **MQ-135** | `AO` | `GPIO 34` | Input-only ADC1 pin (safe while Wi-Fi is active) |
| **DHT11** | `DATA` | `GPIO 4` | Add 10 kΩ pull-up resistor to 3.3 V if using bare sensor |
| **Alert LED** | `+` | `GPIO 2` | Built-in LED or external LED via 220 Ω resistor |
| **Buzzer / Relay** | `IN` | `GPIO 15` | Triggers locally when `fill_level > 80%` |

---

## 3. Sensor Mounting & Calibration (Step 2 & Step 10)
1. Mount the **HC-SR04** inside the bin lid facing straight down toward the center of the bin.
2. Place an **acoustic foam collar / acrylic shield** around the transducers to prevent stray wall reflections and moisture ingress.
3. Measure bin depth (`BIN_DEPTH_CM`, default `30.0 cm`):
   - **Empty:** ~`30 cm` → `0%`
   - **Half-Full:** `15 cm` → `50%`
   - **Full Alert:** `<= 5 cm` → `>= 83.3%` (alert triggers above `80%`)
4. Validate in `5 cm` fill increments and verify error stays within `±2 cm`.

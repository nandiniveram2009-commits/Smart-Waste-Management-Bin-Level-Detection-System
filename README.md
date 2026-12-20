# Smart-Waste-Management-Bin-Level-Detection-System
An end-to-end IoT platform that monitors garbage bin fill levels using ultrasonic sensors on ESP32 nodes, streams telemetry over MQTT, visualizes live bin status on both a custom Web Dashboard and Node-RED, triggers alerts when bins approach capacity, and optimizes municipal/campus collection routes


---

## Features

- **Real-Time Fill-Level Sensing**: HC-SR04 ultrasonic measurements with 5-sample median filtering, range rejection, and level clamping (`0–100%`).
- **Environmental & Gas Telemetry**: Optional DHT11/DHT22 (temperature & humidity) and MQ-135 (air quality / odor gas index).
- **Smart Alerting with Hysteresis**: Publishes `"Bin Full!"` once when exceeding `80%` (resets below `75%` to prevent alert spam), plus local LED + buzzer notification.
- **MQTT Last Will & Testament (LWT)**: Tracks node `online`/`offline` health automatically.
- **Power-Optimized Solar Node**: Optional ESP32 deep sleep (15 min default) powered by 5V solar -> TP4056 -> 18650 Li-ion (`> 7 days` autonomy even without sun).
- **Modern Web Dashboard**: Zero-build HTML/CSS/JS dashboard using `mqtt.js` over WebSockets, Leaflet map, Chart.js history, audio/toast alerts, dark/light themes, and a built-in **Demo Mode** when no broker is running.
- **Node-RED Automation**: Importable flow with gauges, trend charts, worldmap markers, alert acknowledgment switch, email alerts, and Twilio-style SMS webhook.
- **Python Hardware-Free Simulator**: Simulates 8+ realistic bins with GPS coordinates, variable fill rates, and periodic pickups.
- **Analytics Suite**: Linear-regression time-to-full predictor, nearest-neighbour collection route optimizer (outputs `route.json` + Google Maps URL), and ThingSpeak logger.

---

## System Architecture

```mermaid
flowchart LR
    subgraph Bin["Smart Bin Node (ESP32)"]
        US["HC-SR04 Ultrasonic"] --> ESP["ESP32 DevKit"]
        DHT["DHT11/22 (Optional)"] --> ESP
        MQ["MQ-135 Gas (Optional)"] --> ESP
        ESP --> BUZ["Buzzer + LED"]
    end

    ESP -- "MQTT (TCP 1883)" --> MOSQ["Mosquitto / HiveMQ Broker"]
    ESP -. "HTTP POST (Optional)" .-> TS["ThingSpeak Cloud"]

    MOSQ -- "MQTT 1883" --> NR["Node-RED"]
    MOSQ -- "WebSockets 9001" --> WEB["Web Dashboard"]
    MOSQ -- "MQTT 1883" --> ANA["Python Analytics"]

    NR --> ALERTS["Email / SMS Webhook"]
    ANA --> ROUTE["Route Optimizer (Google Maps)"]

    ## Authors

* **GitHub:** [nandiniverma2009](https://github.com)
* **LinkedIn:** [NandiniVerma](https://linkedin.com)


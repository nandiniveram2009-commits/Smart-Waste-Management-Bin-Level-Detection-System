# System Architecture

## End-to-End Component Diagram

```mermaid
flowchart TB
    subgraph Edge["Field Layer (Smart Bins)"]
        S1["HC-SR04 Ultrasonic"]
        S2["DHT11 / DHT22"]
        S3["MQ-135 Gas Sensor"]
        ESP["ESP32 DevKit\n(Median Filter + Clamp + Hysteresis)"]
        LOCAL["Buzzer & Status LED"]

        S1 --> ESP
        S2 --> ESP
        S3 --> ESP
        ESP --> LOCAL
    end

    subgraph Broker["Messaging Layer"]
        MOSQ["Eclipse Mosquitto\nTCP :1883 | WebSockets :9001"]
    end

    subgraph Apps["Application & Automation Layer"]
        NR["Node-RED (:1880)\nGauges, Worldmap, Email & SMS Webhook"]
        WEB["Web Dashboard (:8080)\nLeaflet Map, Chart.js, Alerts, ETA"]
        PY["Python Analytics\nTime-to-Full + Route Optimizer + ThingSpeak"]
    end

    subgraph Cloud["Optional Cloud"]
        TS["ThingSpeak Channel"]
        GMAPS["Google Maps Route Link"]
    end

    ESP -- "smartbin/{id}/data\nsmartbin/{id}/alert\nsmartbin/{id}/status (LWT)" --> MOSQ
    ESP -. "HTTP POST (optional)" .-> TS

    MOSQ -- "MQTT 1883" --> NR
    MOSQ -- "WS 9001" --> WEB
    MOSQ -- "MQTT 1883" --> PY

    PY --> TS
    PY --> GMAPS

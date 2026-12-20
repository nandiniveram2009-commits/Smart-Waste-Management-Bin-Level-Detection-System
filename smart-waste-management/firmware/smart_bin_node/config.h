/*
 * Smart Waste Management & Bin Level Detection System
 * Firmware for ESP32 DevKit + HC-SR04 + DHT11/22 + MQ-135
 *
 * Features:
 *  - 5-sample median-filtered ultrasonic distance measurement
 *  - Level % calculation with clamping & EMPTY/HALF/FULL classification
 *  - State-change alert with hysteresis (avoids alert spam)
 *  - MQTT Last Will & Testament (online/offline)
 *  - Non-blocking Wi-Fi / MQTT reconnect with timeout
 *  - Local LED + Buzzer indication when bin is FULL
 *  - Optional Deep Sleep mode (solar/battery operation)
 *  - Optional ThingSpeak HTTP POST logging
 */

#include <WiFi.h>
#include <PubSubClient.h>
#include <HTTPClient.h>
#include <DHT.h>
#include "config.h"

#if DEBUG_SERIAL
  #define DBG_PRINT(x)    Serial.print(x)
  #define DBG_PRINTLN(x)  Serial.println(x)
  #define DBG_PRINTF(...) Serial.printf(__VA_ARGS__)
#else
  #define DBG_PRINT(x)
  #define DBG_PRINTLN(x)
  #define DBG_PRINTF(...)
#endif

// Persist alert state across deep-sleep cycles in RTC slow memory
RTC_DATA_ATTR bool rtcIsFullAlertActive = false;

WiFiClient espClient;
PubSubClient mqttClient(espClient);
DHT dht(PIN_DHT, DHT_TYPE);

unsigned long lastPublishMs = 0;

// ----------------------------------------------------------------------------
// Helper: Clamp float
// ----------------------------------------------------------------------------
float clampFloat(float val, float minVal, float maxVal) {
  if (val < minVal) return minVal;
  if (val > maxVal) return maxVal;
  return val;
}

// ----------------------------------------------------------------------------
// Ultrasonic Measurement: 5 readings -> reject out-of-range -> median
// ----------------------------------------------------------------------------
float readSingleUltrasonicCm() {
  digitalWrite(PIN_TRIG, LOW);
  delayMicroseconds(2);
  digitalWrite(PIN_TRIG, HIGH);
  delayMicroseconds(10);
  digitalWrite(PIN_TRIG, LOW);

  // Timeout 30ms (~500 cm max)
  unsigned long durationUs = pulseIn(PIN_ECHO, HIGH, 30000UL);
  if (durationUs == 0) {
    return -1.0f;
  }
  float distanceCm = (durationUs * 0.0343f) / 2.0f;
  if (distanceCm < US_MIN_VALID_CM || distanceCm > US_MAX_VALID_CM) {
    return -1.0f;
  }
  return distanceCm;
}

float readFilteredDistanceCm() {
  float validSamples[US_SAMPLE_COUNT];
  int validCount = 0;

  for (int i = 0; i < US_SAMPLE_COUNT; i++) {
    float d = readSingleUltrasonicCm();
    if (d > 0.0f) {
      validSamples[validCount++] = d;
    }
    delay(40); // Avoid echo interference between pings
  }

  if (validCount == 0) {
    DBG_PRINTLN("[US] All ultrasonic readings out of range!");
    return -1.0f;
  }

  // Simple insertion sort for small array (<= 5 elements)
  for (int i = 1; i < validCount; i++) {
    float key = validSamples[i];
    int j = i - 1;
    while (j >= 0 && validSamples[j] > key) {
      validSamples[j + 1] = validSamples[j];
      j--;
    }
    validSamples[j + 1] = key;
  }

  float median = validSamples[validCount / 2];
  float adjusted = median - SENSOR_OFFSET_CM;
  return adjusted < 0.0f ? 0.0f : adjusted;
}

// ----------------------------------------------------------------------------
// Level & Status Calculation
// ----------------------------------------------------------------------------
float calculateLevelPercent(float distanceCm) {
  if (distanceCm < 0.0f) {
    return 0.0f;
  }
  float rawPct = 100.0f - ((distanceCm / BIN_DEPTH_CM) * 100.0f);
  return clampFloat(rawPct, 0.0f, 100.0f);
}

const char* classifyStatus(float levelPct) {
  if (levelPct > THRESHOLD_FULL_PCT) {
    return "FULL";
  } else if (levelPct >= THRESHOLD_HALF_PCT) {
    return "HALF";
  }
  return "EMPTY";
}

// ----------------------------------------------------------------------------
// Battery Estimation
// ----------------------------------------------------------------------------
int readBatteryPercent() {
#if ENABLE_BATTERY_ADC
  int raw = analogRead(PIN_BATTERY_ADC);
  // Assumes 1:1 divider (e.g., 100k + 100k): Vbat = (raw / 4095) * 3.3 * 2
  float voltage = (raw / 4095.0f) * 3.3f * 2.0f;
  float pct = ((voltage - 3.2f) / (4.2f - 3.2f)) * 100.0f;
  return (int)clampFloat(pct, 0.0f, 100.0f);
#else
  return 100; // USB / regulated 5V supply placeholder
#endif
}

// ----------------------------------------------------------------------------
// Local Buzzer & LED Alert
// ----------------------------------------------------------------------------
void updateLocalAlert(bool isFull) {
  if (isFull) {
    digitalWrite(PIN_LED, HIGH);
    // Short double beep so it's noticeable without continuous noise
    for (int i = 0; i < 2; i++) {
      digitalWrite(PIN_BUZZER, HIGH);
      delay(120);
      digitalWrite(PIN_BUZZER, LOW);
      delay(100);
    }
  } else {
    digitalWrite(PIN_LED, LOW);
    digitalWrite(PIN_BUZZER, LOW);
  }
}

// ----------------------------------------------------------------------------
// Non-blocking Wi-Fi & MQTT Connection with Timeout
// ----------------------------------------------------------------------------
bool ensureWiFiConnected() {
  if (WiFi.status() == WL_CONNECTED) {
    return true;
  }

  DBG_PRINTF("[WiFi] Connecting to %s", WIFI_SSID);
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

  unsigned long startMs = millis();
  while (WiFi.status() != WL_CONNECTED) {
    if (millis() - startMs >= WIFI_TIMEOUT_MS) {
      DBG_PRINTLN("\n[WiFi] Connection timeout!");
      return false;
    }
    delay(250);
    DBG_PRINT(".");
  }

  DBG_PRINTF("\n[WiFi] Connected. IP: %s, RSSI: %d dBm\n",
             WiFi.localIP().toString().c_str(), WiFi.RSSI());
  return true;
}

bool ensureMqttConnected() {
  if (mqttClient.connected()) {
    return true;
  }

  mqttClient.setServer(MQTT_BROKER, MQTT_PORT);
  String clientId = String("smartbin-") + BIN_ID + "-" + String((uint32_t)ESP.getEfuseMac(), HEX);

  unsigned long startMs = millis();
  while (!mqttClient.connected()) {
    if (millis() - startMs >= MQTT_TIMEOUT_MS) {
      DBG_PRINTLN("[MQTT] Connection timeout!");
      return false;
    }

    DBG_PRINTF("[MQTT] Connecting to %s:%d as %s...\n", MQTT_BROKER, MQTT_PORT, clientId.c_str());

    bool connected = false;
    if (strlen(MQTT_USER) > 0) {
      connected = mqttClient.connect(
        clientId.c_str(), MQTT_USER, MQTT_PASSWORD,
        TOPIC_STATUS, 1, true, "offline"
      );
    } else {
      connected = mqttClient.connect(
        clientId.c_str(),
        TOPIC_STATUS, 1, true, "offline"
      );
    }

    if (connected) {
      DBG_PRINTLN("[MQTT] Connected!");
      mqttClient.publish(TOPIC_STATUS, "online", true);
      return true;
    }

    DBG_PRINTF("[MQTT] Failed rc=%d, retrying...\n", mqttClient.state());
    delay(500);
  }
  return false;
}

// ----------------------------------------------------------------------------
// Optional ThingSpeak HTTP POST
// ----------------------------------------------------------------------------
void postToThingSpeak(float levelPct, float temp, float hum, int gas) {
#if ENABLE_THINGSPEAK
  if (WiFi.status() != WL_CONNECTED) return;

  HTTPClient http;
  String payload = String("api_key=") + THINGSPEAK_API_KEY +
                   "&field1=" + String(levelPct, 1) +
                   "&field2=" + String(temp, 1) +
                   "&field3=" + String(hum, 1) +
                   "&field4=" + String(gas);

  http.begin(THINGSPEAK_URL);
  http.addHeader("Content-Type", "application/x-www-form-urlencoded");
  int code = http.POST(payload);
  DBG_PRINTF("[ThingSpeak] HTTP %d\n", code);
  http.end();
#else
  (void)levelPct; (void)temp; (void)hum; (void)gas;
#endif
}

// ----------------------------------------------------------------------------
// Read Sensors, Compute State, Publish Telemetry & Alerts
// ----------------------------------------------------------------------------
void sampleAndPublish() {
  float distanceCm = readFilteredDistanceCm();
  if (distanceCm < 0.0f) {
    DBG_PRINTLN("[WARN] Skipping publish due to invalid ultrasonic reading.");
    return;
  }

  float levelPct = calculateLevelPercent(distanceCm);
  const char* status = classifyStatus(levelPct);

  float temp = 0.0f;
  float hum = 0.0f;
#if ENABLE_DHT
  float t = dht.readTemperature();
  float h = dht.readHumidity();
  if (!isnan(t)) temp = t;
  if (!isnan(h)) hum = h;
#endif

  int gas = 0;
#if ENABLE_MQ135
  gas = analogRead(PIN_MQ135);
#endif

  int battery = readBatteryPercent();
  int rssi = WiFi.RSSI();
  unsigned long ts = millis() / 1000UL;

  // Hysteresis logic for state-change alert
  bool triggerAlert = false;
  if (!rtcIsFullAlertActive && levelPct > THRESHOLD_FULL_PCT) {
    rtcIsFullAlertActive = true;
    triggerAlert = true;
  } else if (rtcIsFullAlertActive && levelPct < (THRESHOLD_FULL_PCT - ALERT_HYSTERESIS)) {
    rtcIsFullAlertActive = false;
  }

  updateLocalAlert(levelPct > THRESHOLD_FULL_PCT);

  // Build JSON payload
  char jsonBuffer[320];
  snprintf(
    jsonBuffer, sizeof(jsonBuffer),
    "{\"bin_id\":\"%s\",\"level\":%.1f,\"distance_cm\":%.2f,"
    "\"temp\":%.1f,\"hum\":%.1f,\"gas\":%d,\"status\":\"%s\","
    "\"battery\":%d,\"rssi\":%d,\"ts\":%lu}",
    BIN_ID, levelPct, distanceCm, temp, hum, gas, status, battery, rssi, ts
  );

  DBG_PRINTF("[DATA] %s\n", jsonBuffer);

  if (ensureWiFiConnected() && ensureMqttConnected()) {
    mqttClient.publish(TOPIC_DATA, jsonBuffer, false);

    if (triggerAlert) {
      DBG_PRINTF("[ALERT] Publishing 'Bin Full!' to %s\n", TOPIC_ALERT);
      mqttClient.publish(TOPIC_ALERT, "Bin Full!", false);
    }

    mqttClient.loop();
    postToThingSpeak(levelPct, temp, hum, gas);
  }
}

// ----------------------------------------------------------------------------
// Deep Sleep Helper
// ----------------------------------------------------------------------------
void enterDeepSleep() {
#if ENABLE_DEEP_SLEEP
  DBG_PRINTF("[PWR] Entering deep sleep for %d seconds...\n", DEEP_SLEEP_SECONDS);
  if (mqttClient.connected()) {
    mqttClient.disconnect();
  }
  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);
  esp_sleep_enable_timer_wakeup((uint64_t)DEEP_SLEEP_SECONDS * 1000000ULL);
  esp_deep_sleep_start();
#endif
}

// ----------------------------------------------------------------------------
// Arduino Setup & Loop
// ----------------------------------------------------------------------------
void setup() {
#if DEBUG_SERIAL
  Serial.begin(115200);
  delay(200);
#endif
  DBG_PRINTF("\n=== Smart Bin Node Starting (%s) ===\n", BIN_ID);

  pinMode(PIN_TRIG, OUTPUT);
  pinMode(PIN_ECHO, INPUT);
  pinMode(PIN_BUZZER, OUTPUT);
  pinMode(PIN_LED, OUTPUT);
  digitalWrite(PIN_TRIG, LOW);
  digitalWrite(PIN_BUZZER, LOW);
  digitalWrite(PIN_LED, LOW);

#if ENABLE_DHT
  dht.begin();
#endif

  ensureWiFiConnected();
  ensureMqttConnected();

#if ENABLE_DEEP_SLEEP
  sampleAndPublish();
  delay(250); // Allow TCP packets to flush
  enterDeepSleep();
#endif
}

void loop() {
#if !ENABLE_DEEP_SLEEP
  if (WiFi.status() == WL_CONNECTED && mqttClient.connected()) {
    mqttClient.loop();
  }

  unsigned long now = millis();
  if (now - lastPublishMs >= PUBLISH_INTERVAL_MS) {
    lastPublishMs = now;
    sampleAndPublish();
  }
#endif
}

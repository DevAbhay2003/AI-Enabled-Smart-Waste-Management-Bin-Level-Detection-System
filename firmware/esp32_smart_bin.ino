/*
 * Smart Waste Management & Bin Level Detection System
 * ESP32 Firmware: HC-SR04 Ultrasonic + DHT11 + MQ-135 + Local Alert + MQTT / HTTP
 *
 * Matches Steps 1-4 & 8 of the project specification:
 *  - HC-SR04: TRIG -> GPIO 5, ECHO -> GPIO 18 (via 5V -> 3.3V voltage divider)
 *  - DHT11:   DATA -> GPIO 4
 *  - MQ-135:  AO   -> GPIO 34 (ADC1)
 *  - Alert:   LED  -> GPIO 2 (built-in / external), Buzzer -> GPIO 15
 */

#include <WiFi.h>
#include <PubSubClient.h>
#include <HTTPClient.h>
#include "DHT.h"

// ---- Configuration ----
#define BIN_ID              "BIN-01"
#define BIN_DEPTH_CM        30.0f
#define ALERT_THRESHOLD_PCT 80.0f

// Pin Definitions
#define TRIG_PIN      5
#define ECHO_PIN      18
#define DHT_PIN       4
#define DHT_TYPE      DHT11
#define MQ135_PIN     34
#define ALERT_LED_PIN 2
#define BUZZER_PIN    15

// Network & Broker Settings (replace with your environment)
const char* WIFI_SSID     = "Your_SSID";
const char* WIFI_PASS     = "Your_Password";
const char* MQTT_BROKER   = "broker.hivemq.com";
const int   MQTT_PORT     = 1883;

// Optional: Set to 1 to also POST telemetry directly to the local Python REST API
#define ENABLE_HTTP_POST 0
const char* API_URL      = "http://192.168.1.100:8000/api/v1/telemetry";

// Optional: Set to 1 for battery/solar deployments (Step 8: 15-minute deep sleep)
#define ENABLE_DEEP_SLEEP 0
#define SLEEP_MINUTES     15ULL

DHT dht(DHT_PIN, DHT_TYPE);
WiFiClient wifiClient;
PubSubClient mqttClient(wifiClient);

String topicData  = String("smartbin/") + BIN_ID + "/data";
String topicAlert = String("smartbin/") + BIN_ID + "/alert";

float measureSingleDistanceCm() {
  digitalWrite(TRIG_PIN, LOW);
  delayMicroseconds(2);
  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);

  // Timeout 30 ms (~5 m max) prevents blocking on open air
  unsigned long duration = pulseIn(ECHO_PIN, HIGH, 30000UL);
  if (duration == 0) {
    return -1.0f;
  }
  return (duration * 0.0343f) / 2.0f;
}

float measureMedianDistanceCm(int samples = 5) {
  float readings[9];
  int validCount = 0;
  if (samples > 9) samples = 9;

  for (int i = 0; i < samples; ++i) {
    float d = measureSingleDistanceCm();
    if (d > 0.5f && d <= BIN_DEPTH_CM + 10.0f) {
      readings[validCount++] = d;
    }
    delay(40);
  }
  if (validCount == 0) {
    return BIN_DEPTH_CM;
  }

  // Insertion sort for median filtering (reduces wall reflection outliers)
  for (int i = 1; i < validCount; ++i) {
    float key = readings[i];
    int j = i - 1;
    while (j >= 0 && readings[j] > key) {
      readings[j + 1] = readings[j];
      --j;
    }
    readings[j + 1] = key;
  }
  return readings[validCount / 2];
}

float computeFillLevelPct(float distanceCm) {
  float level = 100.0f - (distanceCm / BIN_DEPTH_CM * 100.0f);
  if (level < 0.0f) return 0.0f;
  if (level > 100.0f) return 100.0f;
  return level;
}

float readGasPpm() {
  int rawAdc = analogRead(MQ135_PIN); // 0..4095 on ESP32 12-bit ADC
  // Approximate air-quality index scaling for demo calibration (150 - 650 ppm range)
  return 150.0f + (rawAdc / 4095.0f) * 500.0f;
}

void ensureWifiConnected() {
  if (WiFi.status() == WL_CONNECTED) return;
  Serial.print("Connecting to WiFi");
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 15000) {
    delay(500);
    Serial.print(".");
  }
  Serial.println(WiFi.status() == WL_CONNECTED ? " connected!" : " failed.");
}

void ensureMqttConnected() {
  if (mqttClient.connected()) return;
  String clientId = String("SmartBin-") + BIN_ID + "-" + String((uint32_t)ESP.getEfuseMac(), HEX);
  while (!mqttClient.connected()) {
    if (mqttClient.connect(clientId.c_str())) {
      Serial.println("MQTT connected.");
    } else {
      Serial.print("MQTT retry, rc=");
      Serial.println(mqttClient.state());
      delay(2000);
    }
  }
}

void publishCycle() {
  float distanceCm = measureMedianDistanceCm(5);
  float levelPct   = computeFillLevelPct(distanceCm);
  float tempC      = dht.readTemperature();
  float humPct     = dht.readHumidity();
  float gasPpm     = readGasPpm();

  if (isnan(tempC)) tempC = 28.0f;
  if (isnan(humPct)) humPct = 55.0f;

  // Local LED & Buzzer indicator when fill level exceeds 80%
  bool isFull = levelPct > ALERT_THRESHOLD_PCT;
  digitalWrite(ALERT_LED_PIN, isFull ? HIGH : LOW);
  digitalWrite(BUZZER_PIN, isFull ? HIGH : LOW);

  char payload[256];
  snprintf(
      payload,
      sizeof(payload),
      "{\"bin_id\":\"%s\",\"distance_cm\":%.2f,\"level\":%.1f,\"temp\":%.1f,\"hum\":%.1f,\"gas_ppm\":%.1f,\"rssi_dbm\":%d}",
      BIN_ID, distanceCm, levelPct, tempC, humPct, gasPpm, WiFi.RSSI()
  );

  Serial.print("Telemetry -> ");
  Serial.println(payload);

  if (mqttClient.connected()) {
    mqttClient.publish(topicData.c_str(), payload);
    if (isFull) {
      mqttClient.publish(topicAlert.c_str(), "Bin Full!");
    }
  }

#if ENABLE_HTTP_POST
  if (WiFi.status() == WL_CONNECTED) {
    HTTPClient http;
    http.begin(API_URL);
    http.addHeader("Content-Type", "application/json");
    int code = http.POST(payload);
    Serial.printf("HTTP POST status: %d\n", code);
    http.end();
  }
#endif
}

void setup() {
  Serial.begin(115200);
  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
  pinMode(ALERT_LED_PIN, OUTPUT);
  pinMode(BUZZER_PIN, OUTPUT);
  digitalWrite(ALERT_LED_PIN, LOW);
  digitalWrite(BUZZER_PIN, LOW);

  dht.begin();
  ensureWifiConnected();
  mqttClient.setServer(MQTT_BROKER, MQTT_PORT);
  ensureMqttConnected();

#if ENABLE_DEEP_SLEEP
  publishCycle();
  Serial.println("Entering deep sleep...");
  esp_sleep_enable_timer_wakeup(SLEEP_MINUTES * 60ULL * 1000000ULL);
  esp_deep_sleep_start();
#endif
}

void loop() {
  ensureWifiConnected();
  ensureMqttConnected();
  mqttClient.loop();

  publishCycle();
  delay(5000);
}

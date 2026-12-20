/*
  AgriSathi ESP32 irrigation node
  Wiring:  Soil sensor AOUT -> GPIO34 | sensor VCC -> 3.3V | sensor GND -> GND
           Relay IN -> GPIO26 | relay VCC -> 5V (VIN) | relay GND -> GND
  The pump runs from its OWN low-voltage DC supply through the relay contacts (COM and NO).
  Never power a pump from an ESP32 pin. Never use mains voltage for this project.
  Arduino IDE: install the "esp32" board package. No extra libraries needed.
*/
#include <WiFi.h>
#include <HTTPClient.h>

// ---- EDIT THESE ----
const char* WIFI_SSID = "YOUR_WIFI_NAME";
const char* WIFI_PASS = "YOUR_WIFI_PASSWORD";
const char* SERVER_URL = "http://192.168.1.10:5000/api/device/reading";  // your computer's IP
const char* DEVICE_KEY = "PASTE_DEVICE_KEY_FROM_IRRIGATION_PAGE";
// --------------------

const int SENSOR_PIN = 34;
const int RELAY_PIN = 26;
const bool RELAY_ACTIVE_LOW = true;          // most relay boards switch ON with LOW
const unsigned long SEND_EVERY_MS = 10000;   // how often to report
const unsigned long MAX_RUN_MS = 5UL * 60000;    // safety: pump never runs longer than 5 min in a row
const unsigned long REST_MS = 2UL * 60000;       // then it rests 2 min
const unsigned long SERVER_TIMEOUT_MS = 60000;   // no server contact for 60 s -> pump off

bool pumpOn = false;
unsigned long pumpStarted = 0, restUntil = 0, lastSend = 0, lastServerOk = 0;

void setPump(bool on) {
  if (on && millis() < restUntil) on = false;            // still resting
  if (on && !pumpOn) pumpStarted = millis();
  if (!on && pumpOn && millis() - pumpStarted >= MAX_RUN_MS) restUntil = millis() + REST_MS;
  pumpOn = on;
  digitalWrite(RELAY_PIN, (on ^ RELAY_ACTIVE_LOW) ? HIGH : LOW);
}

int readRaw() {                                          // average 10 samples to reduce noise
  long sum = 0;
  for (int i = 0; i < 10; i++) { sum += analogRead(SENSOR_PIN); delay(5); }
  return sum / 10;
}

int parsePump(const String& body) {                      // finds "pump": 1 or "pump":0
  int k = body.indexOf("\"pump\"");
  if (k < 0) return -1;
  int c = body.indexOf(':', k);
  if (c < 0) return -1;
  while (++c < (int)body.length() && body[c] == ' ') {}
  return body[c] == '1' ? 1 : 0;
}

void connectWifi() {
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  Serial.print("Connecting to Wi-Fi");
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; i++) { delay(500); Serial.print("."); }
  Serial.println(WiFi.status() == WL_CONNECTED ? " connected" : " failed");
}

void setup() {
  Serial.begin(115200);
  pinMode(RELAY_PIN, OUTPUT);
  setPump(false);
  analogSetPinAttenuation(SENSOR_PIN, ADC_11db);
  connectWifi();
  lastServerOk = millis();
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) connectWifi();

  if (pumpOn && millis() - pumpStarted >= MAX_RUN_MS) { setPump(false); Serial.println("Safety: max run time reached"); }
  if (pumpOn && millis() - lastServerOk > SERVER_TIMEOUT_MS) { setPump(false); Serial.println("Safety: server silent, pump off"); }

  if (millis() - lastSend >= SEND_EVERY_MS) {
    lastSend = millis();
    int raw = readRaw();
    Serial.printf("raw=%d\n", raw);
    if (WiFi.status() == WL_CONNECTED) {
      HTTPClient http;
      http.begin(SERVER_URL);
      http.addHeader("Content-Type", "application/json");
      http.addHeader("X-API-Key", DEVICE_KEY);
      int code = http.POST("{\"raw\":" + String(raw) + "}");
      if (code == 200) {
        int p = parsePump(http.getString());
        if (p >= 0) { setPump(p == 1); lastServerOk = millis(); }
        Serial.printf("server ok, pump=%d\n", pumpOn);
      } else {
        Serial.printf("server error %d\n", code);
      }
      http.end();
    }
  }
  delay(50);
}

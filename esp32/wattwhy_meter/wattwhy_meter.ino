// WattWhy LK: counts turns of the electricity meter's spinning disc and sends
// the average power in watts to the laptop over Wi-Fi (MQTT).
//
// The sensor sees light reflected from the disc's edge. The mark on the edge
// changes that reflection once per turn, so the sensor needs a steady light
// source beside it. Do not open the meter or touch its wiring or seals.

#include <WiFi.h>
#include <PubSubClient.h>

// Wi-Fi name, password and laptop address. See wifi_secrets.example.h.
#include "wifi_secrets.h"

const float TURNS_PER_KWH = 480.0;  // "480 r/kWh" on the DD949 meter label
const char* TOPIC = "wattwhy/home1/meter";  // must match Receiver.py
const int SENSOR_PIN = 34;

// Sensor readings run from 0 to 4095. Watch "Sensor low/high" in Serial
// Monitor for at least one full turn, then set these two levels between the
// normal disc reading and the mark reading. Keep a gap between them: it stops
// a slow, noisy mark from being counted twice.
const int  LEVEL_HIGH = 2000;
const int  LEVEL_LOW  = 1500;
const bool MARK_READS_HIGH = false;  // true if the reading rises at the mark

// At the meter's 40 A limit (about 9600 W) one turn takes about 780 ms, so
// anything faster than this is noise.
const uint32_t MIN_TURN_MS = 400;
const uint32_t SEND_EVERY_MS = 10000;

WiFiClient wifiClient;
PubSubClient mqtt(wifiClient);

// Shared between the sensor task and loop()
portMUX_TYPE lock = portMUX_INITIALIZER_UNLOCKED;
uint32_t turnCount = 0;
uint32_t lastTurnMs = 0;
int levelMin = 4095;
int levelMax = 0;

// Runs separately so that a slow Wi-Fi connection does not miss the mark.
void sensorTask(void*) {
  float level = analogRead(SENSOR_PIN);
  bool wasMark = true;  // wait for plain disc first, then count the next mark
  for (;;) {
    level += (analogRead(SENSOR_PIN) - level) / 8;  // smooth out noise
    bool isMark = wasMark;
    if (level >= LEVEL_HIGH) isMark = MARK_READS_HIGH;
    else if (level <= LEVEL_LOW) isMark = !MARK_READS_HIGH;

    uint32_t now = millis();
    portENTER_CRITICAL(&lock);
    if (level < levelMin) levelMin = level;
    if (level > levelMax) levelMax = level;
    if (isMark && !wasMark && (turnCount == 0 || now - lastTurnMs >= MIN_TURN_MS)) {
      turnCount++;
      lastTurnMs = now;
    }
    portEXIT_CRITICAL(&lock);

    wasMark = isMark;
    vTaskDelay(pdMS_TO_TICKS(2));
  }
}

// One turn is 1/480 kWh = 7500 joules, so watts = 7500 / seconds per turn.
float wattsFor(uint32_t turns, uint32_t ms) {
  return (3600000.0f / TURNS_PER_KWH) * turns / (ms / 1000.0f);
}

void keepConnected() {
  static uint32_t lastTry = 0;
  static bool tried = false;
  if (mqtt.connected() || (tried && millis() - lastTry < 5000)) return;
  tried = true;
  lastTry = millis();

  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("Waiting for Wi-Fi...");
    // The Wi-Fi library stops retrying after some failures, so ask again.
    static uint32_t lastJoin = 0;
    if (millis() - lastJoin >= 20000) {
      lastJoin = millis();
      WiFi.reconnect();
    }
    return;
  }
  String id = "wattwhy-" + WiFi.macAddress();
  Serial.print("Connecting to the laptop... ");
  if (mqtt.connect(id.c_str())) Serial.println("connected");
  else Serial.printf("failed, code %d\n", mqtt.state());
}

void setup() {
  Serial.begin(115200);
  pinMode(SENSOR_PIN, INPUT);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.onEvent([](WiFiEvent_t, WiFiEventInfo_t info) {
    uint8_t reason = info.wifi_sta_disconnected.reason;
    Serial.printf("Wi-Fi not connected: %s (%u)\n",
                  WiFi.disconnectReasonName((wifi_err_reason_t)reason), reason);
  }, ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
  WiFi.begin(WIFI_NAME, WIFI_PASSWORD);
  mqtt.setServer(BROKER_IP, 1883);
  xTaskCreatePinnedToCore(sensorTask, "sensor", 4096, nullptr, 2, nullptr, 1);
}

void loop() {
  keepConnected();
  mqtt.loop();

  static uint32_t lastSend = 0;
  static uint32_t refCount = 0;  // the turn the next measurement starts from
  static uint32_t refMs = 0;
  static float watts = -1;       // unknown until one full turn is timed

  if (millis() - lastSend < SEND_EVERY_MS) {
    delay(5);
    return;
  }
  lastSend = millis();

  portENTER_CRITICAL(&lock);
  uint32_t count = turnCount, turnMs = lastTurnMs;
  int low = levelMin, high = levelMax;
  levelMin = 4095;
  levelMax = 0;
  portEXIT_CRITICAL(&lock);

  Serial.printf("Sensor low/high: %d/%d, marks seen: %u\n", low, high, (unsigned)count);

  if (count > refCount) {
    if (refCount > 0) watts = wattsFor(count - refCount, turnMs - refMs);
    refCount = count;
    refMs = turnMs;
  } else if (watts > 0) {
    // No new turn: the power cannot be higher than one turn in this time.
    watts = min(watts, wattsFor(1, millis() - refMs));
  }

  if (watts < 0) {
    Serial.println("Waiting for one full turn (75 seconds at 100 W)");
    return;
  }

  char message[40];
  snprintf(message, sizeof(message), "{\"power_w\": %.1f}", watts);
  bool sent = mqtt.connected() && mqtt.publish(TOPIC, message);
  Serial.printf("%s %s\n", sent ? "Sent" : "NOT sent", message);
}

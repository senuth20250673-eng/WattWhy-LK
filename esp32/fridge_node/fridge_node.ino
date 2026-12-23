// WattWhy LK: sends the fridge's temperature and door state to the laptop over
// Wi-Fi (MQTT). Runs on its own ESP32, separate from the meter's.
//
// DHT11 temperature module: VCC to 3V3, GND to GND, data to D4.
// Reed switch module (door): VCC to 3V3, GND to GND, DO to D27, with a magnet
// on the door. Use 3V3, not VIN: 5 V on a pin can damage the ESP32.

#include <WiFi.h>
#include <PubSubClient.h>

// Wi-Fi name, password and laptop address. See wifi_secrets.example.h.
#include "wifi_secrets.h"

const char* TOPIC = "wattwhy/home1/fridge";  // must match Receiver.py
const int TEMP_PIN = 4;
const int DOOR_PIN = 27;

// Change this to true once the reed module is wired to D27. Until then, the
// door is reported as unknown.
const bool HAS_DOOR_SENSOR = false;

// Most reed modules give LOW while the magnet is near. If the door shows as
// open when it is closed, change this to false.
const bool CLOSED_READS_LOW = true;

const uint32_t SEND_EVERY_MS = 10000;
const uint32_t READ_EVERY_MS = 2500;     // the DHT11 needs over a second between reads
const uint32_t TEMP_TOO_OLD_MS = 30000;  // after this, report no temperature
const uint32_t DOOR_SETTLE_MS = 50;  // ignores the switch's contact bounce

WiFiClient wifiClient;
PubSubClient mqtt(wifiClient);
portMUX_TYPE lock = portMUX_INITIALIZER_UNLOCKED;

bool readDoorOpen() {
  return HAS_DOOR_SENSOR && (digitalRead(DOOR_PIN) == LOW) != CLOSED_READS_LOW;
}

// How long the data pin stays at this level, in microseconds. -1 if too long.
int timeLevel(int level) {
  uint32_t start = micros();
  while (digitalRead(TEMP_PIN) == level)
    if (micros() - start > 120) return -1;
  return micros() - start;
}

// Reads the DHT11. Returns false if it does not answer or the data is damaged.
bool readTemperature(float& celsius) {
  uint8_t data[5] = {0};
  pinMode(TEMP_PIN, OUTPUT);  // ask for a reading by holding the pin low
  digitalWrite(TEMP_PIN, LOW);
  delay(20);

  portENTER_CRITICAL(&lock);  // the answer takes 4 ms and must not be interrupted
  pinMode(TEMP_PIN, INPUT_PULLUP);
  delayMicroseconds(5);
  bool ok = timeLevel(HIGH) >= 0 && timeLevel(LOW) >= 0 && timeLevel(HIGH) >= 0;
  for (int i = 0; ok && i < 40; i++) {
    int low = timeLevel(LOW), high = timeLevel(HIGH);
    ok = low >= 0 && high >= 0;
    data[i / 8] = data[i / 8] << 1 | (high > low);  // a long high is a 1
  }
  portEXIT_CRITICAL(&lock);

  uint8_t sum = data[0] + data[1] + data[2] + data[3];
  if (!ok || sum != data[4]) return false;
  celsius = data[2] + (data[3] & 0x7F) * 0.1f;
  if (data[3] & 0x80) celsius = -celsius;
  return true;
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
  pinMode(DOOR_PIN, INPUT_PULLUP);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_NAME, WIFI_PASSWORD);
  mqtt.setServer(BROKER_IP, 1883);
}

void loop() {
  keepConnected();
  mqtt.loop();

  static bool doorOpen = readDoorOpen();
  static bool lastRaw = doorOpen;
  static uint32_t rawSince = 0;
  static uint32_t lastSend = 0;
  static float celsius = 0;
  static bool haveTemp = false;
  static uint32_t lastRead = 0, lastGood = 0;

  if (millis() - lastRead >= READ_EVERY_MS) {
    lastRead = millis();
    if (readTemperature(celsius)) {
      haveTemp = true;
      lastGood = millis();
    } else if (millis() - lastGood >= TEMP_TOO_OLD_MS) {
      haveTemp = false;
    }
  }

  bool raw = readDoorOpen();
  if (raw != lastRaw) {
    lastRaw = raw;
    rawSince = millis();
  }
  bool doorChanged = raw != doorOpen && millis() - rawSince >= DOOR_SETTLE_MS;
  if (doorChanged) doorOpen = raw;

  bool timeToSend = millis() - lastSend >= SEND_EVERY_MS;
  if (!doorChanged && !timeToSend) {
    delay(5);
    return;
  }

  if (timeToSend) lastSend = millis();

  char temp[12] = "null";  // null means the sensor gave no reading
  if (haveTemp) snprintf(temp, sizeof(temp), "%.1f", celsius);
  else Serial.println("No temperature: check the DHT11's wires");

  char message[64];
  snprintf(message, sizeof(message), "{\"temp_c\": %s, \"door_open\": %s}",
           temp, !HAS_DOOR_SENSOR ? "null" : doorOpen ? "true" : "false");
  bool sent = mqtt.connected() && mqtt.publish(TOPIC, message);
  Serial.printf("%s %s\n", sent ? "Sent" : "NOT sent", message);
}

const int sensorPin = 34;

void setup() {
  Serial.begin(115200);
  pinMode(sensorPin, INPUT);

  Serial.println("ESP32 Phototransistor Test");
  Serial.println("--------------------------");
}

void loop() {
  int sensorValue = analogRead(sensorPin);

  float voltage = sensorValue * (3.3 / 4095.0);

  Serial.print("Sensor Value: ");
  Serial.print(sensorValue);

  Serial.print(" | Voltage: ");
  Serial.print(voltage, 3);

  Serial.println(" V");

  delay(500);
}
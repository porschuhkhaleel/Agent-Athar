#include <DHT.h>

#define DHTPIN 2
#define DHTTYPE DHT11
#define BUZZER_PIN 8

DHT dht(DHTPIN, DHTTYPE);
bool remoteBuzzerOn = false;

void setup() {
  Serial.begin(9600);
  pinMode(BUZZER_PIN, OUTPUT);
  digitalWrite(BUZZER_PIN, LOW);
  dht.begin();
}

void loop() {
  while (Serial.available() > 0) {
    String incoming = Serial.readStringUntil('\n');
    incoming.trim();
    if (incoming == "BUZZ_ON") {
      remoteBuzzerOn = true;
    } else if (incoming == "BUZZ_OFF") {
      remoteBuzzerOn = false;
      digitalWrite(BUZZER_PIN, LOW);
    }
  }

  float tempC = dht.readTemperature();
  float humPct = dht.readHumidity();

  if (!isnan(tempC) && !isnan(humPct)) {
    bool fridgeOutOfRange = (tempC < 2.0 || tempC > 8.0);
    if (fridgeOutOfRange || remoteBuzzerOn) {
      digitalWrite(BUZZER_PIN, HIGH);
      delay(150);
      digitalWrite(BUZZER_PIN, LOW);
    }

    Serial.print("{\"zone\":\"fridge\",\"temp_c\":");
    Serial.print(tempC, 1);
    Serial.print(",\"humidity_pct\":");
    Serial.print(humPct, 1);
    Serial.print(",\"store_status\":\"open\"}");
    Serial.println();
  }

  delay(5000);
}
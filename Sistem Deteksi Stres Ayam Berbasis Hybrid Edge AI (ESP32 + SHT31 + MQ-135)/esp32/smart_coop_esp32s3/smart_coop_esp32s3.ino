/*
 * =============================================================================
 * Sistem Deteksi Stres Ayam (Hybrid Edge AI - TinyML)
 * Board  : ESP32-S3
 * Sensor : SHT31 (I2C: SDA=GPIO8, SCL=GPIO9), MQ-135 (AO=GPIO4 / ADC1_CH3)
 * Aktuator:
 *   - Exhaust (2x DC Fan 12V)         : GPIO 10 & GPIO 11 (MOSFET PWM / Relay)
 *   - Air Intake (2x Motor DC L298N)  : Motor 1 (IN1=12, IN2=13, ENA=14)
 *                                       Motor 2 (IN3=15, IN4=16, ENB=17)
 *   - Lampu Kandang (Relay)           : GPIO 18 (bisa disesuaikan)
 * Cloud  : Firebase Realtime Database (REST API HTTPS) <-> Web GUI (Vercel)
 *
 * Library Arduino IDE yang diperlukan:
 *   1. Adafruit SHT31 Library (+ Adafruit BusIO)
 *   2. ArduinoJson (v7)
 * =============================================================================
 */

#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <Wire.h>
#include <Adafruit_SHT31.h>
#include <ArduinoJson.h>
#include <math.h>
#include "model.h"

// ======================== KONFIGURASI WI-FI & FIREBASE ========================
const char* WIFI_SSID       = "NAMA_WIFI_KAMU";
const char* WIFI_PASSWORD   = "PASSWORD_WIFI_KAMU";
// Contoh: "https://nama-project-default-rtdb.asia-southeast1.firebasedatabase.app"
// (tanpa garis miring di akhir)
const char* FIREBASE_DB_URL = "https://PROJECT_ID-default-rtdb.asia-southeast1.firebasedatabase.app";
// Opsional: isi Database Secret / Auth token jika RTDB rules butuh auth, atau biarkan ""
const char* FIREBASE_AUTH   = "";

// ======================== PEMETAAN PIN ESP32-S3 ===============================
// Sensor SHT31 (I2C)
#define PIN_SHT31_SDA     8
#define PIN_SHT31_SCL     9

// Sensor MQ-135 (Analog Out - wajib voltage divider 5V -> 3.3V!)
#define PIN_MQ135_AO      4   // ADC1_CH3

// Exhaust: 2x DC Fan 12V (MOSFET IRLZ44N PWM atau Relay)
#define PIN_EXHAUST_1     10
#define PIN_EXHAUST_2     11

// Air Intake: 2x Motor DC via Driver L298N / TB6612FNG
#define PIN_MOTOR1_IN1    12
#define PIN_MOTOR1_IN2    13
#define PIN_MOTOR1_ENA    14  // PWM Speed Motor 1

#define PIN_MOTOR2_IN3    15
#define PIN_MOTOR2_IN4    16
#define PIN_MOTOR2_ENB    17  // PWM Speed Motor 2

// Lampu Kandang (Relay) - ubah jika pakai pin lain
#define PIN_LAMP          18

// ======================== KONFIGURASI AKTUATOR ================================
// Set true jika modul Relay aktif-LOW (umumnya Relay 4-Channel 5V biru aktif LOW)
#define RELAY_ACTIVE_LOW      true
// Set true jika Exhaust (GPIO 10 & 11) dikontrol pakai PWM MOSFET; false jika pakai Relay ON/OFF
#define EXHAUST_USE_PWM       false

#define PWM_FREQ_HZ           5000
#define PWM_RESOLUTION_BITS   8
#define PWM_FULL_SPEED        255
#define PWM_MED_SPEED         180

// ======================== KALIBRASI MQ-135 (NH3) ==============================
// Sesuaikan dengan resistor divider yang kamu pasang di AO MQ-135:
// Contoh: R_top = 10k, R_bottom = 20k -> faktor pembagi = (10+20)/20 = 1.5
// Jika R_top = 10k, R_bottom = 10k    -> faktor pembagi = 2.0
const float VOLTAGE_DIVIDER_RATIO = 1.515f; // (1k + 2k) / 2k ≈ 1.515
const float MQ135_VCC             = 5.0f;
const float MQ135_RL_KOHM         = 10.0f;  // Resistor load modul MQ-135 (umumnya 10kΩ atau 1kΩ)
const float MQ135_R0_KOHM         = 76.63f; // Kalibrasi ulang di udara bersih jika perlu

// Kurva pendekatan NH3 dari datasheet MQ-135: ppm = a * (Rs/R0)^b
const float NH3_CURVE_A           = 102.2f;
const float NH3_CURVE_B           = -2.473f;

// Pre-heating MQ-135 (disarankan 60-120 detik saat alat baru nyala; set 5000 ms saat testing)
const unsigned long MQ135_WARMUP_MS     = 10000;
const unsigned long LOOP_INTERVAL_MS    = 3000;   // Baca sensor & inferensi tiap 3 detik
const unsigned long HISTORY_INTERVAL_MS = 30000;  // Simpan log ke /history tiap 30 detik

// ======================== OBJEK & STATE GLOBAL ================================
Adafruit_SHT31 sht31 = Adafruit_SHT31();
bool sht31Ready = false;

String controlMode = "AUTO"; // "AUTO" atau "MANUAL"
bool manualExhaust = false;
bool manualIntake  = false;
bool manualLamp    = false;

bool stateExhaust  = false;
bool stateIntake   = false;
bool stateLamp     = false;

unsigned long bootTimeMs        = 0;
unsigned long lastLoopMs        = 0;
unsigned long lastHistoryPushMs = 0;

// ======================== HELPER PWM (COMPATIBLE CORE 2.x & 3.x) ==============
void setupPwmPin(int pin, int legacyChannel) {
#if defined(ESP_ARDUINO_VERSION) && ESP_ARDUINO_VERSION >= ESP_ARDUINO_VERSION_VAL(3, 0, 0)
    ledcAttach(pin, PWM_FREQ_HZ, PWM_RESOLUTION_BITS);
#else
    ledcSetup(legacyChannel, PWM_FREQ_HZ, PWM_RESOLUTION_BITS);
    ledcAttachPin(pin, legacyChannel);
#endif
}

void writePwmPin(int pin, int legacyChannel, uint8_t duty) {
#if defined(ESP_ARDUINO_VERSION) && ESP_ARDUINO_VERSION >= ESP_ARDUINO_VERSION_VAL(3, 0, 0)
    ledcWrite(pin, duty);
#else
    ledcWrite(legacyChannel, duty);
#endif
}

void writeRelayPin(int pin, bool turnOn) {
    if (RELAY_ACTIVE_LOW) {
        digitalWrite(pin, turnOn ? LOW : HIGH);
    } else {
        digitalWrite(pin, turnOn ? HIGH : LOW);
    }
}

// ======================== KONTROL AKTUATOR ====================================
void setExhaustFans(bool turnOn, uint8_t speedDuty = PWM_FULL_SPEED) {
    stateExhaust = turnOn;
    if (EXHAUST_USE_PWM) {
        uint8_t duty = turnOn ? speedDuty : 0;
        writePwmPin(PIN_EXHAUST_1, 0, duty);
        writePwmPin(PIN_EXHAUST_2, 1, duty);
    } else {
        writeRelayPin(PIN_EXHAUST_1, turnOn);
        writeRelayPin(PIN_EXHAUST_2, turnOn);
    }
}

void setAirIntakeMotors(bool turnOn, uint8_t speedDuty = PWM_FULL_SPEED) {
    stateIntake = turnOn;
    if (turnOn) {
        // Motor DC #1 maju (putar hisap udara masuk)
        digitalWrite(PIN_MOTOR1_IN1, HIGH);
        digitalWrite(PIN_MOTOR1_IN2, LOW);
        writePwmPin(PIN_MOTOR1_ENA, 2, speedDuty);

        // Motor DC #2 maju
        digitalWrite(PIN_MOTOR2_IN3, HIGH);
        digitalWrite(PIN_MOTOR2_IN4, LOW);
        writePwmPin(PIN_MOTOR2_ENB, 3, speedDuty);
    } else {
        digitalWrite(PIN_MOTOR1_IN1, LOW);
        digitalWrite(PIN_MOTOR1_IN2, LOW);
        writePwmPin(PIN_MOTOR1_ENA, 2, 0);

        digitalWrite(PIN_MOTOR2_IN3, LOW);
        digitalWrite(PIN_MOTOR2_IN4, LOW);
        writePwmPin(PIN_MOTOR2_ENB, 3, 0);
    }
}

void setLamp(bool turnOn) {
    stateLamp = turnOn;
    writeRelayPin(PIN_LAMP, turnOn);
}

// ======================== BACA SENSOR =========================================
float readMq135AmmoniaPpm() {
    // Rata-rata 16 pembacaan untuk meredam noise ADC ESP32-S3
    long mvSum = 0;
    const int samples = 16;
    for (int i = 0; i < samples; i++) {
        mvSum += analogReadMilliVolts(PIN_MQ135_AO);
        delay(5);
    }
    float vAdc = (mvSum / (float)samples) / 1000.0f;
    float vOut = vAdc * VOLTAGE_DIVIDER_RATIO;

    if (vOut <= 0.05f) return 0.0f;
    if (vOut >= MQ135_VCC - 0.05f) vOut = MQ135_VCC - 0.05f;

    float rs = ((MQ135_VCC - vOut) / vOut) * MQ135_RL_KOHM;
    float ratio = rs / MQ135_R0_KOHM;
    if (ratio <= 0.01f) ratio = 0.01f;

    float ppm = NH3_CURVE_A * powf(ratio, NH3_CURVE_B);
    if (isnan(ppm) || isinf(ppm) || ppm < 0.0f) return 0.0f;
    if (ppm > 100.0f) ppm = 100.0f;
    return ppm;
}

// ======================== KOMUNIKASI FIREBASE RTDB ============================
String buildFirebaseUrl(const char* path) {
    String url = String(FIREBASE_DB_URL) + String(path) + ".json";
    if (strlen(FIREBASE_AUTH) > 0) {
        url += "?auth=" + String(FIREBASE_AUTH);
    }
    return url;
}

void fetchControlFromFirebase() {
    if (WiFi.status() != WL_CONNECTED) return;

    WiFiClientSecure client;
    client.setInsecure();
    HTTPClient http;
    http.setTimeout(3000);

    if (http.begin(client, buildFirebaseUrl("/kandang/control"))) {
        int code = http.GET();
        if (code == 200) {
            String payload = http.getString();
            if (payload != "null" && payload.length() > 2) {
                JsonDocument doc;
                DeserializationError err = deserializeJson(doc, payload);
                if (!err) {
                    const char* mode = doc["mode"] | "AUTO";
                    controlMode   = String(mode);
                    manualExhaust = doc["manual_exhaust"] | false;
                    manualIntake  = doc["manual_intake"]  | false;
                    manualLamp    = doc["manual_lampu"]   | false;
                }
            }
        }
        http.end();
    }
}

void pushTelemetryToFirebase(
    float tempC, float humPct, float nh3Ppm, float thi,
    int classId, const CoopControlAction& aiAction, bool warmupDone
) {
    if (WiFi.status() != WL_CONNECTED) return;

    JsonDocument doc;
    doc["suhu"]                = roundf(tempC * 100.0f) / 100.0f;
    doc["kelembapan"]          = roundf(humPct * 100.0f) / 100.0f;
    doc["amonia_ppm"]          = roundf(nh3Ppm * 100.0f) / 100.0f;
    doc["thi"]                 = roundf(thi * 100.0f) / 100.0f;
    doc["status_id"]           = classId;
    doc["kondisi_lingkungan"]  = aiAction.label;
    doc["emergency_alert"]     = aiAction.emergency_alert;
    doc["mode"]                = controlMode;
    doc["exhaust"]             = stateExhaust;
    doc["intake"]              = stateIntake;
    doc["lampu"]               = stateLamp;
    doc["mq135_ready"]         = warmupDone;
    doc["uptime_sec"]          = (unsigned long)(millis() / 1000);
    doc["device"]              = "ESP32-S3";

    String jsonBody;
    serializeJson(doc, jsonBody);

    WiFiClientSecure client;
    client.setInsecure();
    HTTPClient http;
    http.setTimeout(3000);

    // 1. Update /kandang/latest (PUT)
    if (http.begin(client, buildFirebaseUrl("/kandang/latest"))) {
        http.addHeader("Content-Type", "application/json");
        http.PUT(jsonBody);
        http.end();
    }

    // 2. Append ke /kandang/history tiap HISTORY_INTERVAL_MS (POST)
    if (millis() - lastHistoryPushMs >= HISTORY_INTERVAL_MS) {
        lastHistoryPushMs = millis();
        if (http.begin(client, buildFirebaseUrl("/kandang/history"))) {
            http.addHeader("Content-Type", "application/json");
            http.POST(jsonBody);
            http.end();
        }
    }
}

// ======================== SETUP & MAIN LOOP ===================================
void connectWiFiNonBlocking() {
    if (WiFi.status() == WL_CONNECTED) return;
    Serial.print("[WiFi] Menghubungkan ke ");
    Serial.println(WIFI_SSID);
    WiFi.mode(WIFI_STA);
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

    unsigned long start = millis();
    while (WiFi.status() != WL_CONNECTED && millis() - start < 8000) {
        delay(250);
        Serial.print(".");
    }
    if (WiFi.status() == WL_CONNECTED) {
        Serial.print("\n[WiFi] Terhubung! IP: ");
        Serial.println(WiFi.localIP());
    } else {
        Serial.println("\n[WiFi] Offline - Sistem tetap jalan otomatis dengan TinyML lokal!");
    }
}

void setup() {
    Serial.begin(115200);
    delay(500);
    bootTimeMs = millis();

    Serial.println("\n=== Sistem Deteksi Stres Ayam (ESP32-S3 + TinyML) ===");

    // Setup I2C SHT31 di GPIO 8 (SDA) & GPIO 9 (SCL)
    Wire.begin(PIN_SHT31_SDA, PIN_SHT31_SCL);
    if (sht31.begin(0x44)) {
        sht31Ready = true;
        Serial.println("[SHT31] Sensor ditemukan di alamat 0x44");
    } else if (sht31.begin(0x45)) {
        sht31Ready = true;
        Serial.println("[SHT31] Sensor ditemukan di alamat 0x45");
    } else {
        Serial.println("[SHT31] PERINGATAN: Sensor tidak terdeteksi! Cek kabel SDA=GPIO8, SCL=GPIO9.");
    }

    // Setup ADC MQ-135 di GPIO 4
    analogReadResolution(12);
    analogSetPinAttenuation(PIN_MQ135_AO, ADC_11db);

    // Setup Exhaust Fans (GPIO 10 & 11)
    if (EXHAUST_USE_PWM) {
        setupPwmPin(PIN_EXHAUST_1, 0);
        setupPwmPin(PIN_EXHAUST_2, 1);
    } else {
        pinMode(PIN_EXHAUST_1, OUTPUT);
        pinMode(PIN_EXHAUST_2, OUTPUT);
    }

    // Setup Air Intake Motor DC #1 & #2 (L298N / TB6612FNG)
    pinMode(PIN_MOTOR1_IN1, OUTPUT);
    pinMode(PIN_MOTOR1_IN2, OUTPUT);
    setupPwmPin(PIN_MOTOR1_ENA, 2);

    pinMode(PIN_MOTOR2_IN3, OUTPUT);
    pinMode(PIN_MOTOR2_IN4, OUTPUT);
    setupPwmPin(PIN_MOTOR2_ENB, 3);

    // Setup Lampu
    pinMode(PIN_LAMP, OUTPUT);

    // Kondisi awal: semua aktuator OFF
    setExhaustFans(false);
    setAirIntakeMotors(false);
    setLamp(false);

    connectWiFiNonBlocking();
}

void loop() {
    unsigned long now = millis();
    if (now - lastLoopMs < LOOP_INTERVAL_MS) {
        return;
    }
    lastLoopMs = now;

    // 1. Baca SHT31
    float tempC = 27.0f;
    float humPct = 60.0f;
    if (sht31Ready) {
        float t = sht31.readTemperature();
        float h = sht31.readHumidity();
        if (!isnan(t) && !isnan(h)) {
            tempC = t;
            humPct = h;
        } else {
            Serial.println("[SHT31] Gagal membaca nilai sensor!");
        }
    }

    // 2. Baca MQ-135 (tunggu pre-heating selesai untuk akurasi gas)
    bool warmupDone = (now - bootTimeMs) >= MQ135_WARMUP_MS;
    float nh3Ppm = warmupDone ? readMq135AmmoniaPpm() : 5.0f;
    float thi = compute_thi(tempC, humPct);

    // 3. Inferensi TinyML di ESP32-S3 (jalan 100% lokal / offline-capable)
    int classId = predict_stress_id(tempC, humPct, nh3Ppm);
    CoopControlAction aiAction = get_control_action(classId);

    // 4. Sinkronisasi perintah mode AUTO / MANUAL dari Firebase (jika Wi-Fi aktif)
    if (WiFi.status() == WL_CONNECTED) {
        fetchControlFromFirebase();
    } else {
        // Failsafe: jika internet/Wi-Fi putus, kembali ke mode AUTO (TinyML)
        controlMode = "AUTO";
    }

    // 5. Terapkan kontrol aktuator
    if (controlMode == "MANUAL") {
        setExhaustFans(manualExhaust, PWM_FULL_SPEED);
        setAirIntakeMotors(manualIntake, PWM_FULL_SPEED);
        setLamp(manualLamp);
    } else {
        // Mode AUTO (Edge AI TinyML)
        uint8_t intakeSpeed = (classId == 2) ? PWM_MED_SPEED : PWM_FULL_SPEED; // Stres Amonia: Intake sedang
        setExhaustFans(aiAction.exhaust_on, PWM_FULL_SPEED);
        setAirIntakeMotors(aiAction.intake_on, intakeSpeed);
        setLamp(aiAction.lamp_on);
    }

    // 6. Log ke Serial Monitor
    Serial.printf(
        "[%s] T=%.2fC | RH=%.1f%% | NH3=%.2fppm%s | THI=%.2f | AI=%s | EXH=%d INT=%d LMP=%d\n",
        controlMode.c_str(),
        tempC,
        humPct,
        nh3Ppm,
        warmupDone ? "" : "(warming)",
        thi,
        aiAction.label,
        stateExhaust ? 1 : 0,
        stateIntake ? 1 : 0,
        stateLamp ? 1 : 0
    );

    // 7. Kirim telemetri ke Firebase Realtime Database
    pushTelemetryToFirebase(tempC, humPct, nh3Ppm, thi, classId, aiAction, warmupDone);
}

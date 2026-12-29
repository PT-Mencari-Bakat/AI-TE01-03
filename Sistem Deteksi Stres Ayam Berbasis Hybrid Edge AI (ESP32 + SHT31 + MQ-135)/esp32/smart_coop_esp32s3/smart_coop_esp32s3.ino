/*
 * =============================================================================
 * Sistem Deteksi Stres Ayam (Hybrid Edge AI - TinyML)
 * Board   : ESP32-S3
 * Sensor  :
 *   - SHT31 (I2C)  : VCC=3V3, GND=GND, SDA=GPIO 8, SCL=GPIO 9
 *   - MQ135 (Gas)  : VCC=5V (VIN), GND=GND, AO=GPIO 4 (wajib pembagi tegangan!)
 * Aktuator:
 *   - Relay 4 CH (5V/GND):
 *       IN1 (Fan 1 - Exhaust 1)   -> GPIO 38
 *       IN2 (Fan 2 - Exhaust 2)   -> GPIO 39
 *       IN3 (Motor 1 - Intake 1)  -> GPIO 40
 *       IN4 (Motor 2 - Intake 2)  -> GPIO 41
 *   - Relay 1 CH (5V/GND):
 *       IN  (Tambahan - Lampu)    -> GPIO 42
 * Cloud   : Firebase Realtime Database (REST API HTTPS) <-> Web GUI (Vercel)
 *
 * Library Arduino IDE yang wajib di-install (Library Manager):
 *   1. Adafruit SHT31 Library (beserta dependensinya: Adafruit BusIO)
 *   2. ArduinoJson (versi 7.x)
 *
 * Catatan Board Arduino IDE:
 *   - Board: "ESP32S3 Dev Module"
 *   - USB CDC On Boot: "Enabled" (agar Serial Monitor tampil di port USB-C)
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

// Database URL Firebase RTDB (project: chiken-stress-monitoring)
const char* FIREBASE_DB_URL = "https://chiken-stress-monitoring-default-rtdb.asia-southeast1.firebasedatabase.app";

// Opsional: biarkan "" jika Realtime Database masih mode test (read/write true)
const char* FIREBASE_AUTH   = "";

// ======================== PEMETAAN PIN ESP32-S3 ===============================
// Sensor SHT31 (I2C)
#define PIN_SHT31_SDA       8
#define PIN_SHT31_SCL       9

// Sensor MQ-135 (Analog Out - ADC1_CH3, wajib voltage divider 5V -> 3.3V!)
#define PIN_MQ135_AO        4

// Relay 4 Channel
#define PIN_RELAY_FAN1      38  // IN1 - Exhaust Fan 1
#define PIN_RELAY_FAN2      39  // IN2 - Exhaust Fan 2
#define PIN_RELAY_MOTOR1    40  // IN3 - Air Intake Motor 1
#define PIN_RELAY_MOTOR2    41  // IN4 - Air Intake Motor 2

// Relay 1 Channel (Tambahan)
#define PIN_RELAY_LAMP      42  // IN  - Lampu Kandang

// ======================== KONFIGURASI LOGIKA RELAY ============================
// Mayoritas modul Relay 5V biru adalah Active-LOW (LOW = ON, HIGH = OFF).
// Jika nanti saat dites ternyata nyalanya terbalik, ubah true -> false.
#define RELAY_4CH_ACTIVE_LOW  true
#define RELAY_1CH_ACTIVE_LOW  true

// Jeda antar penyalaan koil relay (ms) untuk mencegah drop tegangan / brownout
#define RELAY_STAGGER_MS      150

// ======================== KALIBRASI MQ-135 (NH3) ==============================
// Pembagi tegangan di AO MQ-135:
//   - R_atas=1kΩ, R_bawah=2kΩ (atau 10kΩ & 20kΩ) -> ratio = (1+2)/2 = 1.50
//   - R_atas=10kΩ, R_bawah=10kΩ                  -> ratio = (10+10)/10 = 2.00
const float VOLTAGE_DIVIDER_RATIO = 1.50f;
const float MQ135_VCC             = 5.0f;
const float MQ135_RL_KOHM         = 10.0f;  // Resistor beban pada modul MQ-135
const float MQ135_R0_KOHM         = 76.63f; // Nilai R0 udara bersih (bisa dikalibrasi ulang)

// Kurva datasheet MQ-135 untuk NH3: ppm = a * (Rs/R0)^b
const float NH3_CURVE_A           = 102.2f;
const float NH3_CURVE_B           = -2.473f;

// Pre-heating MQ-135: disarankan 60000 ms (1 menit) untuk operasi asli,
// sementara diset 15000 ms (15 detik) agar cepat terlihat saat testing.
const unsigned long MQ135_WARMUP_MS       = 15000;
const unsigned long LOOP_INTERVAL_MS      = 3000;   // Baca sensor & update tiap 3 detik
const unsigned long HISTORY_INTERVAL_MS   = 30000;  // Simpan ke /history tiap 30 detik
const unsigned long WIFI_RETRY_INTERVAL   = 15000;  // Coba sambung ulang Wi-Fi tiap 15 detik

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
unsigned long lastWifiRetryMs   = 0;

// ======================== HELPER KONTROL RELAY ================================
void writeRelay(int pin, bool turnOn, bool activeLow) {
    if (activeLow) {
        digitalWrite(pin, turnOn ? LOW : HIGH);
    } else {
        digitalWrite(pin, turnOn ? HIGH : LOW);
    }
}

void initRelayPinSafe(int pin, bool activeLow) {
    // Set kondisi OFF dulu sebelum pinMode OUTPUT agar relay tidak "ceklek" saat boot
    writeRelay(pin, false, activeLow);
    pinMode(pin, OUTPUT);
    writeRelay(pin, false, activeLow);
}

void applyActuators(bool wantExhaust, bool wantIntake, bool wantLamp) {
    // Exhaust (IN1 = Fan 1, IN2 = Fan 2)
    if (wantExhaust != stateExhaust) {
        writeRelay(PIN_RELAY_FAN1, wantExhaust, RELAY_4CH_ACTIVE_LOW);
        if (wantExhaust) delay(RELAY_STAGGER_MS);
        writeRelay(PIN_RELAY_FAN2, wantExhaust, RELAY_4CH_ACTIVE_LOW);
        stateExhaust = wantExhaust;
        if (wantExhaust) delay(RELAY_STAGGER_MS);
    }

    // Air Intake (IN3 = Motor 1, IN4 = Motor 2)
    if (wantIntake != stateIntake) {
        writeRelay(PIN_RELAY_MOTOR1, wantIntake, RELAY_4CH_ACTIVE_LOW);
        if (wantIntake) delay(RELAY_STAGGER_MS);
        writeRelay(PIN_RELAY_MOTOR2, wantIntake, RELAY_4CH_ACTIVE_LOW);
        stateIntake = wantIntake;
        if (wantIntake) delay(RELAY_STAGGER_MS);
    }

    // Lampu (Relay 1 CH)
    if (wantLamp != stateLamp) {
        writeRelay(PIN_RELAY_LAMP, wantLamp, RELAY_1CH_ACTIVE_LOW);
        stateLamp = wantLamp;
    }
}

// ======================== BACA SENSOR MQ-135 ==================================
float readMq135AmmoniaPpm() {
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

bool isFirebaseConfigured() {
    return String(FIREBASE_DB_URL).indexOf("PROJECT_ID") == -1 && strlen(FIREBASE_DB_URL) > 15;
}

void fetchControlFromFirebase() {
    if (WiFi.status() != WL_CONNECTED || !isFirebaseConfigured()) return;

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
                if (!deserializeJson(doc, payload)) {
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
    if (WiFi.status() != WL_CONNECTED || !isFirebaseConfigured()) return;

    JsonDocument doc;
    doc["suhu"]               = roundf(tempC * 100.0f) / 100.0f;
    doc["kelembapan"]         = roundf(humPct * 100.0f) / 100.0f;
    doc["amonia_ppm"]         = roundf(nh3Ppm * 100.0f) / 100.0f;
    doc["thi"]                = roundf(thi * 100.0f) / 100.0f;
    doc["status_id"]          = classId;
    doc["kondisi_lingkungan"] = aiAction.label;
    doc["emergency_alert"]    = aiAction.emergency_alert;
    doc["mode"]               = controlMode;
    doc["exhaust"]            = stateExhaust;
    doc["intake"]             = stateIntake;
    doc["lampu"]              = stateLamp;
    doc["mq135_ready"]        = warmupDone;
    doc["uptime_sec"]         = (unsigned long)(millis() / 1000);
    doc["device"]             = "ESP32-S3";

    String jsonBody;
    serializeJson(doc, jsonBody);

    WiFiClientSecure client;
    client.setInsecure();
    HTTPClient http;
    http.setTimeout(3000);

    // 1. Update data terbaru (/kandang/latest)
    if (http.begin(client, buildFirebaseUrl("/kandang/latest"))) {
        http.addHeader("Content-Type", "application/json");
        int code = http.PUT(jsonBody);
        if (code != 200) {
            Serial.printf("[Firebase] PUT /latest gagal (HTTP %d)\n", code);
        }
        http.end();
    }

    // 2. Simpan histori tiap HISTORY_INTERVAL_MS (/kandang/history)
    if (millis() - lastHistoryPushMs >= HISTORY_INTERVAL_MS) {
        lastHistoryPushMs = millis();
        if (http.begin(client, buildFirebaseUrl("/kandang/history"))) {
            http.addHeader("Content-Type", "application/json");
            http.POST(jsonBody);
            http.end();
        }
    }
}

// ======================== KONEKSI WI-FI =======================================
void connectWiFiInitial() {
    if (String(WIFI_SSID) == "NAMA_WIFI_KAMU") {
        Serial.println("[WiFi] SSID belum diisi - berjalan dalam mode Offline Edge AI.");
        return;
    }
    Serial.printf("[WiFi] Menghubungkan ke %s", WIFI_SSID);
    WiFi.mode(WIFI_STA);
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

    unsigned long start = millis();
    while (WiFi.status() != WL_CONNECTED && millis() - start < 8000) {
        delay(250);
        Serial.print(".");
    }
    if (WiFi.status() == WL_CONNECTED) {
        Serial.printf("\n[WiFi] Terhubung! IP: %s\n", WiFi.localIP().toString().c_str());
    } else {
        Serial.println("\n[WiFi] Gagal terhubung - TinyML lokal tetap aktif!");
    }
}

void maintainWiFi() {
    if (WiFi.status() == WL_CONNECTED) return;
    if (String(WIFI_SSID) == "NAMA_WIFI_KAMU") return;
    if (millis() - lastWifiRetryMs >= WIFI_RETRY_INTERVAL) {
        lastWifiRetryMs = millis();
        Serial.println("[WiFi] Mencoba reconnect...");
        WiFi.disconnect();
        WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    }
}

// ======================== SETUP & MAIN LOOP ===================================
void setup() {
    Serial.begin(115200);
    delay(600);
    bootTimeMs = millis();

    Serial.println("\n=====================================================");
    Serial.println("  SmartCoop Edge AI - ESP32-S3 + SHT31 + MQ135");
    Serial.println("  Relay 4CH (GPIO 38-41) + Relay 1CH Lampu (GPIO 42)");
    Serial.println("=====================================================");

    // 1. Inisialisasi Relay dalam keadaan OFF (anti-glitch saat boot)
    initRelayPinSafe(PIN_RELAY_FAN1,   RELAY_4CH_ACTIVE_LOW);
    initRelayPinSafe(PIN_RELAY_FAN2,   RELAY_4CH_ACTIVE_LOW);
    initRelayPinSafe(PIN_RELAY_MOTOR1, RELAY_4CH_ACTIVE_LOW);
    initRelayPinSafe(PIN_RELAY_MOTOR2, RELAY_4CH_ACTIVE_LOW);
    initRelayPinSafe(PIN_RELAY_LAMP,   RELAY_1CH_ACTIVE_LOW);

    // 2. Inisialisasi SHT31 di I2C (SDA=GPIO 8, SCL=GPIO 9)
    Wire.begin(PIN_SHT31_SDA, PIN_SHT31_SCL);
    if (sht31.begin(0x44)) {
        sht31Ready = true;
        Serial.println("[SHT31] Sensor OK di alamat 0x44");
    } else if (sht31.begin(0x45)) {
        sht31Ready = true;
        Serial.println("[SHT31] Sensor OK di alamat 0x45");
    } else {
        Serial.println("[SHT31] ERROR: Tidak terdeteksi! Cek 3V3, GND, SDA=GPIO8, SCL=GPIO9.");
    }

    // 3. Inisialisasi ADC MQ-135 di GPIO 4 (ADC1_CH3)
    analogReadResolution(12);
    analogSetPinAttenuation(PIN_MQ135_AO, ADC_11db);

    // 4. Hubungkan Wi-Fi (jika gagal, TinyML lokal tetap jalan)
    connectWiFiInitial();
}

void loop() {
    maintainWiFi();

    unsigned long now = millis();
    if (now - lastLoopMs < LOOP_INTERVAL_MS) {
        return;
    }
    lastLoopMs = now;

    // 1. Baca sensor SHT31
    float tempC  = 27.0f;
    float humPct = 60.0f;
    if (sht31Ready) {
        float t = sht31.readTemperature();
        float h = sht31.readHumidity();
        if (!isnan(t) && !isnan(h)) {
            tempC  = t;
            humPct = h;
        } else {
            Serial.println("[SHT31] Gagal baca data (NaN)!");
        }
    }

    // 2. Baca sensor MQ-135 (tunggu warm-up selesai)
    bool warmupDone = (now - bootTimeMs) >= MQ135_WARMUP_MS;
    float nh3Ppm = warmupDone ? readMq135AmmoniaPpm() : 5.0f;
    float thi = compute_thi(tempC, humPct);

    // 3. Inferensi TinyML Decision Tree secara lokal di ESP32-S3 (model.h)
    int classId = predict_stress_id(tempC, humPct, nh3Ppm);
    CoopControlAction aiAction = get_control_action(classId);

    // 4. Cek perintah AUTO / MANUAL dari Firebase (failsafe ke AUTO jika offline)
    if (WiFi.status() == WL_CONNECTED) {
        fetchControlFromFirebase();
    } else {
        controlMode = "AUTO";
    }

    // 5. Eksekusi aktuator Relay 4CH + Relay 1CH
    if (controlMode == "MANUAL") {
        applyActuators(manualExhaust, manualIntake, manualLamp);
    } else {
        applyActuators(aiAction.exhaust_on, aiAction.intake_on, aiAction.lamp_on);
    }

    // 6. Tampilkan di Serial Monitor
    Serial.printf(
        "[%s] T=%.2fC | RH=%.1f%% | NH3=%.2fppm%s | THI=%.2f | AI=%s | EXH(38,39)=%d | INT(40,41)=%d | LMP(42)=%d\n",
        controlMode.c_str(),
        tempC,
        humPct,
        nh3Ppm,
        warmupDone ? "" : "(warmup)",
        thi,
        aiAction.label,
        stateExhaust ? 1 : 0,
        stateIntake  ? 1 : 0,
        stateLamp    ? 1 : 0
    );

    // 7. Kirim telemetri ke Firebase RTDB
    pushTelemetryToFirebase(tempC, humPct, nh3Ppm, thi, classId, aiAction, warmupDone);
}

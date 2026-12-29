# SmartCoop Edge AI — Sistem Deteksi Stres Ayam (AI + Embedded)

Sistem monitoring dan kontrol kandang ayam berbasis **Hybrid Edge AI (TinyML di ESP32-S3)** yang terintegrasi dengan **Firebase Realtime Database** dan **Web GUI (Vercel)**.

## Struktur Proyek
```text
├── esp32/
│   ├── model.h                         # Header C++ TinyML Decision Tree (4.71 KB, 41 nodes)
│   └── smart_coop_esp32s3/
│       ├── smart_coop_esp32s3.ino      # Firmware utama ESP32-S3 (Arduino IDE)
│       └── model.h                     # Copy header model untuk sketch Arduino
├── simulator/
│   └── simulate_esp32.py               # Simulator Python ESP32-S3 -> Firebase RTDB
├── web/                                # Web GUI (Root Directory untuk deploy Vercel)
│   ├── index.html
│   ├── styles.css
│   ├── app.js
│   ├── config.js                       # Isi firebaseConfig di sini (atau lewat UI Settings)
│   └── vercel.json
├── Datasheet/                          # Dataset mentah, gabungan (.xlsx), dan berlabel (.csv)
├── outputs/                            # Grafik hasil training, evaluasi overfitting & noise
├── train_tinyml.py                     # Script benchmark awal 5 algoritma
├── train_and_check_overfitting.py      # Evaluasi overfitting + noise + generator notebook
├── export_model_and_report.py          # Generator esp32/model.h & Laporan_Training_TinyML.docx
├── TinyML_Stress_Detection_Training.ipynb
├── Laporan_Training_TinyML.docx
└── firebase.database.rules.json
```

---

## 1. Setup Firebase Realtime Database
1. Buka [Firebase Console](https://console.firebase.google.com) → buat/pilih project.
2. Masuk **Build → Realtime Database → Create Database** → pilih region **Singapore (`asia-southeast1`)** → pilih **Start in test mode** (untuk tahap pengembangan).
3. Masuk **Project Settings (⚙️) → General → Your apps → Web (`</>`)** lalu salin `firebaseConfig`.
4. Tempel konfigurasi tersebut ke:
   - `web/config.js` (untuk permanen di repo), **atau** langsung masukkan dari tombol **⚙️ Pengaturan Firebase** di halaman Web GUI!
   - `esp32/smart_coop_esp32s3/smart_coop_esp32s3.ino` (`WIFI_SSID`, `WIFI_PASSWORD`, `FIREBASE_DB_URL`).

---

## 2. Deploy Web GUI ke Vercel lewat GitHub
1. Pastikan repo `PT-Mencari-Bakat/AI-TE01-03` sudah berisi folder proyek ini di branch `Manager`.
2. Buka [vercel.com/new](https://vercel.com/new) → **Import Git Repository** → pilih repo `PT-Mencari-Bakat/AI-TE01-03`.
3. **PENTING:** Pada bagian **Root Directory**, klik **Edit** dan pilih:
   `Sistem Deteksi Stres Ayam Berbasis Hybrid Edge AI (ESP32 + SHT31 + MQ-135)/web`
4. Framework Preset biarkan **Other** (static HTML/JS), lalu klik **Deploy**.
5. Selesai! Setiap kali ada commit baru ke branch `Manager`, Vercel akan otomatis men-deploy ulang Web GUI kamu.

---

## 3. Testing Tanpa Hardware (Simulator Python)
Jalankan simulator Python untuk mengirim data sensor + prediksi TinyML real-time ke Firebase:
```bash
# Dry-run lokal (tanpa Firebase)
python simulator/simulate_esp32.py --demo

# Live ke Firebase Realtime Database
python simulator/simulate_esp32.py --url https://PROJECT_ID-default-rtdb.asia-southeast1.firebasedatabase.app
```

---

## 4. Upload Firmware ke ESP32-S3 (Arduino IDE)
1. Install board **esp32 by Espressif Systems** di Boards Manager, lalu pilih **ESP32S3 Dev Module**.
2. Install library: **Adafruit SHT31 Library** dan **ArduinoJson (v7)**.
3. Buka `esp32/smart_coop_esp32s3/smart_coop_esp32s3.ino`, sesuaikan `WIFI_SSID`, `WIFI_PASSWORD`, dan `FIREBASE_DB_URL`, lalu klik **Upload**.

### Pemetaan Pin ESP32-S3
| Komponen | Pin Komponen | Pin ESP32-S3 | Keterangan |
| :--- | :--- | :--- | :--- |
| SHT31 | VCC / GND / SDA / SCL | `3V3 / GND / GPIO 8 / GPIO 9` | I2C 3.3V |
| MQ-135 | VCC / GND / AO | `5V (VIN) / GND / GPIO 4` | `ADC1_CH3` (wajib voltage divider 5V → 3.3V) |
| Relay 4 CH | IN1 (Fan 1) & IN2 (Fan 2) | `GPIO 38` & `GPIO 39` | Exhaust (2× Fan) |
| Relay 4 CH | IN3 (Motor 1) & IN4 (Motor 2) | `GPIO 40` & `GPIO 41` | Air Intake (2× Motor/Fan) |
| Relay 1 CH | IN (Tambahan) | `GPIO 42` | Lampu Kandang |
| Relay 4CH + 1CH | VCC / GND | `5V (VIN) / GND` | Gunakan adaptor 5V ≥ 2A agar stabil |

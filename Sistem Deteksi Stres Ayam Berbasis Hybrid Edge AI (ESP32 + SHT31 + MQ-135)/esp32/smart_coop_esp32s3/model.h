#ifndef CHICKEN_STRESS_MODEL_H
#define CHICKEN_STRESS_MODEL_H

// =============================================================================
// TinyML Decision Tree Model (max_depth=6, nodes=41)
// Sistem Deteksi Stres Ayam (ESP32 + SHT31 + MQ-135 + Relay 4-Channel)
// Generated automatically from Dataset_Training_Labeled.csv
//
// Input Features:
//   1. temp_c       : Suhu kandang (deg C) dari SHT31
//   2. humidity_pct : Kelembapan relatif (%) dari SHT31
//   3. ammonia_ppm  : Kadar gas amonia (ppm) dari MQ-135
//
// Output Class IDs:
//   0 = Dingin       -> Lampu ON, Exhaust OFF, Intake OFF
//   1 = Normal       -> Lampu OFF, Exhaust OFF, Intake OFF
//   2 = Stres Amonia -> Exhaust ON, Intake ON, Lampu OFF
//   3 = Heat Stress  -> Exhaust ON, Intake ON, Lampu OFF
//   4 = Bahaya       -> Exhaust ON, Intake ON, Lampu OFF + Alert Darurat
// =============================================================================

struct CoopControlAction {
    const char* label;
    bool exhaust_on;
    bool intake_on;
    bool lamp_on;
    bool emergency_alert;
};

inline float compute_thi(float temp_c, float humidity_pct) {
    // Hill et al. / Spikings THI Formula
    return temp_c - ((0.31f - 0.31f * (humidity_pct / 100.0f)) * (temp_c - 14.4f));
}

inline int predict_stress_id(float temp_c, float humidity_pct, float ammonia_ppm) {
    if (temp_c <= 29.235001f) {
        if (ammonia_ppm <= 19.960000f) {
            if (temp_c <= 22.349999f) {
                if (temp_c <= 22.150001f) {
                    if (temp_c <= 22.050000f) {
                        return 0; // Dingin
                    } else {
                        if (humidity_pct <= 52.900000f) {
                            return 0; // Dingin
                        } else {
                            return 1; // Normal
                        }
                    }
                } else {
                    if (humidity_pct <= 50.650000f) {
                        return 0; // Dingin
                    } else {
                        return 1; // Normal
                    }
                }
            } else {
                if (temp_c <= 29.150001f) {
                    if (temp_c <= 29.050000f) {
                        if (temp_c <= 22.550000f) {
                            return 1; // Normal
                        } else {
                            return 1; // Normal
                        }
                    } else {
                        if (humidity_pct <= 53.599998f) {
                            return 1; // Normal
                        } else {
                            return 3; // Heat Stress
                        }
                    }
                } else {
                    if (humidity_pct <= 52.400000f) {
                        return 1; // Normal
                    } else {
                        return 3; // Heat Stress
                    }
                }
            }
        } else {
            if (temp_c <= 28.255000f) {
                return 2; // Stres Amonia
            } else {
                return 4; // Bahaya
            }
        }
    } else {
        if (ammonia_ppm <= 18.820001f) {
            if (temp_c <= 29.450000f) {
                if (humidity_pct <= 50.150000f) {
                    if (ammonia_ppm <= 5.150000f) {
                        if (humidity_pct <= 48.800001f) {
                            return 1; // Normal
                        } else {
                            return 3; // Heat Stress
                        }
                    } else {
                        return 1; // Normal
                    }
                } else {
                    return 3; // Heat Stress
                }
            } else {
                if (humidity_pct <= 45.950001f) {
                    if (temp_c <= 29.550000f) {
                        return 1; // Normal
                    } else {
                        return 3; // Heat Stress
                    }
                } else {
                    return 3; // Heat Stress
                }
            }
        } else {
            return 4; // Bahaya
        }
    }
}

inline CoopControlAction get_control_action(int class_id) {
    switch (class_id) {
        case 0: return {"Dingin",       false, false, true,  false};
        case 1: return {"Normal",       false, false, false, false};
        case 2: return {"Stres Amonia", true,  true,  false, false};
        case 3: return {"Heat Stress",  true,  true,  false, false};
        case 4: return {"Bahaya",       true,  true,  false, true };
        default: return {"Unknown",     false, false, false, false};
    }
}

#endif // CHICKEN_STRESS_MODEL_H

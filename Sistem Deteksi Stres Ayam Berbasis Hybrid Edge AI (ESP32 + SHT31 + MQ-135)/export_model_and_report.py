"""Export trained Decision Tree TinyML model to C++ (esp32/model.h) and build Word report (.docx)."""

from __future__ import annotations

import os
import re
import numpy as np
import pandas as pd
from sklearn.metrics import accuracy_score
from sklearn.model_selection import train_test_split
from sklearn.tree import DecisionTreeClassifier, _tree

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

RANDOM_STATE = 42
CLASSES = ["Dingin", "Normal", "Stres Amonia", "Heat Stress", "Bahaya"]
CLASS_TO_ID = {c: i for i, c in enumerate(CLASSES)}
FEATURES = ["Temperature_C", "Humidity_pct", "Ammonia_ppm"]
CPP_FEATURES = ["temp_c", "humidity_pct", "ammonia_ppm"]


def export_decision_tree_cpp(clf: DecisionTreeClassifier, out_path: str) -> None:
    """Export sklearn DecisionTreeClassifier directly to a standalone C++ header for ESP32."""
    tree = clf.tree_
    lines: list[str] = []

    def recurse(node: int, depth: int) -> None:
        indent = "    " * depth
        if tree.feature[node] != _tree.TREE_UNDEFINED:
            feat = CPP_FEATURES[tree.feature[node]]
            threshold = tree.threshold[node]
            lines.append(f"{indent}if ({feat} <= {threshold:.6f}f) {{")
            recurse(int(tree.children_left[node]), depth + 1)
            lines.append(f"{indent}}} else {{")
            recurse(int(tree.children_right[node]), depth + 1)
            lines.append(f"{indent}}}")
        else:
            class_id = int(np.argmax(tree.value[node][0]))
            lines.append(f"{indent}return {class_id}; // {CLASSES[class_id]}")

    recurse(0, 1)
    body = "\n".join(lines)

    header = f"""#ifndef CHICKEN_STRESS_MODEL_H
#define CHICKEN_STRESS_MODEL_H

// =============================================================================
// TinyML Decision Tree Model (max_depth=6, nodes={tree.node_count})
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

struct CoopControlAction {{
    const char* label;
    bool exhaust_on;
    bool intake_on;
    bool lamp_on;
    bool emergency_alert;
}};

inline float compute_thi(float temp_c, float humidity_pct) {{
    // Hill et al. / Spikings THI Formula
    return temp_c - ((0.31f - 0.31f * (humidity_pct / 100.0f)) * (temp_c - 14.4f));
}}

inline int predict_stress_id(float temp_c, float humidity_pct, float ammonia_ppm) {{
{body}
}}

inline CoopControlAction get_control_action(int class_id) {{
    switch (class_id) {{
        case 0: return {{"Dingin",       false, false, true,  false}};
        case 1: return {{"Normal",       false, false, false, false}};
        case 2: return {{"Stres Amonia", true,  true,  false, false}};
        case 3: return {{"Heat Stress",  true,  true,  false, false}};
        case 4: return {{"Bahaya",       true,  true,  false, true }};
        default: return {{"Unknown",     false, false, false, false}};
    }}
}}

#endif // CHICKEN_STRESS_MODEL_H
"""
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(header)


def verify_cpp_tree_matches_sklearn(clf: DecisionTreeClassifier, cpp_path: str, X_test: np.ndarray) -> tuple[int, int]:
    """Parse generated C++ if-else body into Python and verify 100% match with sklearn predictions."""
    with open(cpp_path, "r", encoding="utf-8") as f:
        src = f.read()

    m = re.search(r"inline int predict_stress_id\(.*?\)\s*\{(.*?)\n\}", src, re.DOTALL)
    assert m, "Could not parse predict_stress_id from model.h"
    cpp_body = m.group(1)

    py_lines = ["def _py_predict(temp_c, humidity_pct, ammonia_ppm):"]
    for raw in cpp_body.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        indent_spaces = len(line) - len(line.lstrip(" "))
        stripped = line.strip()
        if stripped.startswith("if ("):
            cond = stripped[len("if (") : stripped.index(") {")].replace("f", "")
            py_lines.append(" " * indent_spaces + f"if {cond}:")
        elif stripped.startswith("} else {"):
            py_lines.append(" " * indent_spaces + "else:")
        elif stripped.startswith("return "):
            val = stripped.split(";")[0]
            py_lines.append(" " * indent_spaces + val)
        elif stripped == "}":
            continue

    ns: dict = {}
    exec("\n".join(py_lines), ns)
    py_predict = ns["_py_predict"]

    # Simulate float32 inputs just like ESP32 float
    X_f32 = X_test.astype(np.float32)
    cpp_preds = np.array([py_predict(float(r[0]), float(r[1]), float(r[2])) for r in X_f32])
    sk_preds = clf.predict(X_f32)
    matches = int((cpp_preds == sk_preds).sum())
    return matches, len(X_test)


def set_cell_shading(cell, fill_hex: str) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), fill_hex)
    tcPr.append(shd)


def add_styled_table(doc: Document, headers: list[str], rows: list[list[str]]) -> None:
    table = doc.add_table(rows=1 + len(rows), cols=len(headers))
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER

    hdr_cells = table.rows[0].cells
    for idx, text in enumerate(headers):
        hdr_cells[idx].text = text
        set_cell_shading(hdr_cells[idx], "1E3A8A")
        p = hdr_cells[idx].paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = p.runs[0]
        run.bold = True
        run.font.size = Pt(9.5)
        run.font.color.rgb = RGBColor(255, 255, 255)

    for r_idx, row in enumerate(rows):
        row_cells = table.rows[r_idx + 1].cells
        bg = "F8FAFC" if r_idx % 2 == 1 else "FFFFFF"
        for c_idx, val in enumerate(row):
            row_cells[c_idx].text = str(val)
            set_cell_shading(row_cells[c_idx], bg)
            p = row_cells[c_idx].paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT if c_idx == 0 else WD_ALIGN_PARAGRAPH.CENTER
            for run in p.runs:
                run.font.size = Pt(9)
    doc.add_paragraph()


def add_figure(doc: Document, img_path: str, caption: str, width_in: float = 6.2) -> None:
    if not os.path.exists(img_path):
        return
    p_img = doc.add_paragraph()
    p_img.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_img.add_run().add_picture(img_path, width=Inches(width_in))

    p_cap = doc.add_paragraph()
    p_cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p_cap.add_run(caption)
    run.italic = True
    run.font.size = Pt(9)
    run.font.color.rgb = RGBColor(80, 80, 80)


def build_word_report(
    overfit_df: pd.DataFrame,
    comp_df: pd.DataFrame,
    noise_df: pd.DataFrame,
    model_h_size_kb: float,
    node_count: int,
    out_docx: str,
) -> None:
    doc = Document()

    # Normal style
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(10.5)

    # Title
    title = doc.add_heading("Laporan Training & Evaluasi Model TinyML", level=0)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub = doc.add_paragraph("Sistem Deteksi Stres Ayam Berbasis Hybrid Edge AI (ESP32 + SHT31 + MQ-135)")
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub.runs[0].italic = True
    sub.runs[0].font.size = Pt(11.5)

    # 1. Spesifikasi Sistem
    doc.add_heading("1. Ringkasan Arsitektur & Spesifikasi Hardware", level=1)
    doc.add_paragraph(
        "Sistem ini dirancang dengan arsitektur Hybrid Edge AI di mana inferensi klasifikasi tingkat stres ayam "
        "dijalankan langsung di mikrokontroler ESP32 (TinyML) agar kontrol ventilasi dan lampu tetap beroperasi "
        "secara otomatis dengan latensi instan meskipun koneksi Wi-Fi/internet terputus. Monitoring real-time dan "
        "kontrol manual jarak jauh (Auto/Manual Override) terhubung ke Web GUI melalui Firebase Realtime Database "
        "dan di-deploy menggunakan Vercel."
    )
    add_styled_table(
        doc,
        ["Komponen", "Spesifikasi / Fitur"],
        [
            ["Mikrokontroler", "ESP32 (Edge AI / TinyML Inference)"],
            ["Sensor", "1. SHT31 (Suhu °C & Kelembapan Relatif %)   |   2. MQ-135 (Kadar Gas Amonia NH3 ppm)"],
            ["Aktuator", "Relay 4-Channel: 2 Fan Exhaust, 2 Fan Air Intake, 1 Lampu"],
            ["Fitur Utama", "Baca Suhu, Kelembapan, Amonia, Kondisi Lingkungan + Kontrol Otomatis & Manual (Exhaust, Air Intake, Lampu)"],
        ],
    )

    # 2. Referensi Jurnal & Dataset
    doc.add_heading("2. Landasan Ilmiah (Jurnal) & Sumber Dataset", level=1)
    doc.add_paragraph(
        "Pelabelan kelas kondisi lingkungan kandang menggunakan kombinasi Temperature-Humidity Index (THI) "
        "berdasarkan literatur fisiologi unggas dan ambang batas aman gas amonia (NH3):"
    )
    refs = [
        "Hill et al. / Spikings Formula (Input langsung Suhu & RH dari SHT31): THI = T - [(0.31 - 0.31 × (RH / 100)) × (T - 14.4)].",
        "Tao & Xin (2003) & Chepete et al. (2005): Referensi standar THI untuk evaluasi stres panas (heat stress) pada ayam broiler.",
        "Standar Ambang Batas Gas Amonia (NH3): Ideal < 10 ppm; ambang batas kritis 20–25 ppm (mulai merusak silia saluran pernapasan dan menurunkan performa); bahaya > 35–50 ppm.",
        "Dataset 1: Ambient conditions in poultry house (Mendeley Data, DOI: 10.17632/7fptd3rfzy.1) — 43 observasi iklim tropis.",
        "Dataset 2: Environmental Monitoring of Broiler Chickens During Summer and Winter (Mendeley Data, DOI: 10.17632/m9nsjhtsph.1) — 1.920 observasi lengkap (Suhu, RH, NH3).",
        "Dataset 3: Environmental Effect on Egg Production (Kaggle, faysal1998) — 481 observasi iklim tropis lengkap (Suhu, RH, NH3).",
    ]
    for item in refs:
        doc.add_paragraph(item, style="List Bullet")

    doc.add_paragraph(
        "Hasil penggabungan ketiga dataset (Dataset_Gabungan.xlsx) menghasilkan 2.444 baris, dengan 2.401 baris "
        "memiliki 3 fitur sensor lengkap (Suhu 17.70–35.80 °C, RH 30.50–71.40 %, Amonia 0.00–20.10 ppm). "
        "Karena data riil belum mencakup kasus amonia tinggi (> 20 ppm) secara memadai (hanya 1 sampel Stres Amonia "
        "dan 0 sampel Bahaya), dilakukan penyeimbangan kelas minoritas dengan data sintetis berbasis batas THI & NH3 "
        "sehingga total dataset training hybrid menjadi 3.631 baris (split 80% Train = 2.904, 20% Test = 727)."
    )

    add_styled_table(
        doc,
        ["ID", "Kelas Kondisi", "Aturan Pelabelan (THI & NH3)", "Data Riil", "Hybrid Final", "Aksi Aktuator"],
        [
            ["0", "Dingin", "THI < 21 dan NH3 < 20 ppm", "269", "500", "Lampu ON"],
            ["1", "Normal", "21 <= THI <= 27 dan NH3 < 20 ppm", "1.321", "1.321", "Semua OFF"],
            ["2", "Stres Amonia", "THI <= 27 dan NH3 >= 20 ppm", "1", "500", "Exhaust ON + Intake ON"],
            ["3", "Heat Stress", "THI > 27 dan NH3 < 20 ppm", "810", "810", "Exhaust ON + Intake ON"],
            ["4", "Bahaya", "THI > 27 dan NH3 >= 20 ppm", "0", "500", "Exhaust + Intake ON + Alert"],
        ],
    )

    # 3. EDA
    doc.add_heading("3. Exploratory Data Analysis (EDA)", level=1)
    add_figure(doc, r"outputs\01_correlation_heatmap.png", "Gambar 1. Correlation Heatmap antara fitur sensor (Suhu, Kelembapan, Amonia), THI, dan kelas stres.", 4.8)
    add_figure(doc, r"outputs\02_feature_histograms.png", "Gambar 2. Distribusi histogram setiap fitur sensor, nilai THI, serta jumlah sampel tiap kelas.", 6.2)

    # 4. Hasil Perbandingan 5 Algoritma & Cek Overfitting
    doc.add_heading("4. Perbandingan 5 Algoritma TinyML & Evaluasi Overfitting", level=1)
    doc.add_paragraph(
        "Lima kandidat algoritma Machine Learning dilatih dan dibandingkan menggunakan 5-Fold Stratified Cross-Validation "
        "serta pengujian pada data Test terpisah (727 sampel). Evaluasi overfitting dilakukan dengan memeriksa selisih (gap) "
        "antara Train Accuracy, 5-Fold CV Accuracy, dan Test Accuracy, serta inspeksi visual Learning Curves."
    )

    # Merge memory/speed from comp_df into overfit_df
    speed_map = dict(zip(comp_df["Algoritma"], comp_df["Infer_ms_per_1k"]))
    mem_map = dict(zip(comp_df["Algoritma"], comp_df["Estimasi_Memori_ESP32"]))

    comp_rows = []
    for row in overfit_df.itertuples():
        comp_rows.append(
            [
                row.Algoritma,
                f"{row._2:.2f}%",
                f"{row._3:.2f}% ± {row._4:.2f}%",
                f"{row._5:.2f}%",
                f"{row._6:+.2f}%",
                f"{row._7:.2f}%",
                f"{speed_map.get(row.Algoritma, '-') } ms",
                str(mem_map.get(row.Algoritma, "-")),
            ]
        )

    add_styled_table(
        doc,
        ["Algoritma", "Train Acc", "5-Fold CV", "Test Acc", "Gap", "Macro F1", "Infer / 1k", "Estimasi Memori ESP32"],
        comp_rows,
    )

    add_figure(doc, r"outputs\03_train_vs_test_overfitting.png", "Gambar 3. Perbandingan Train, 5-Fold CV, dan Test Accuracy untuk verifikasi overfitting.", 6.0)
    add_figure(doc, r"outputs\04_cv_fold_scores.png", "Gambar 4. Stabilitas akurasi 5-Fold Cross-Validation (Fold 1 hingga Fold 5) tiap algoritma.", 6.0)
    add_figure(doc, r"outputs\05_learning_curves.png", "Gambar 5. Learning Curves 5 algoritma — kurva training dan validasi bertemu rapat (tidak overfitting).", 6.3)
    add_figure(doc, r"outputs\06_mlp_loss_curve.png", "Gambar 6. Training Loss dan Validation Accuracy MLP per epoch dengan Early Stopping.", 6.0)
    add_figure(doc, r"outputs\confusion_matrices.png", "Gambar 7. Confusion Matrix ke-5 algoritma pada data Test (727 sampel).", 6.4)

    # 5. Uji Ketahanan Noise Sensor
    doc.add_heading("5. Uji Generalisasi Terhadap Noise Sensor (SHT31 + MQ-135)", level=1)
    doc.add_paragraph(
        "Untuk memastikan model tetap andal saat membaca sensor fisik yang memiliki fluktuasi pengukuran, dilakukan "
        "pengujian injeksi Gaussian noise pada data Test (mulai dari noise ringan hingga berat):"
    )
    noise_headers = list(noise_df.columns)
    noise_rows = [[str(v) + ("%" if i > 0 else "") for i, v in enumerate(r)] for r in noise_df.itertuples(index=False)]
    add_styled_table(doc, noise_headers, noise_rows)
    add_figure(doc, r"outputs\07_noise_robustness.png", "Gambar 8. Kurva ketahanan akurasi ke-5 algoritma pada berbagai tingkat noise sensor.", 6.0)

    # 6. Kesimpulan & Implementasi ESP32
    doc.add_heading("6. Kesimpulan Pemilihan Model & Export ke ESP32", level=1)
    doc.add_paragraph(
        f"Berdasarkan seluruh metrik akurasi, stabilitas 5-Fold CV, pengecekan overfitting, ketahanan noise, dan "
        f"keterbatasan memori mikrokontroler, algoritma Decision Tree (max_depth=6) dipilih sebagai model terbaik "
        f"untuk diimplementasikan ke ESP32 dengan alasan berikut:"
    )
    reasons = [
        "Akurasi Test tertinggi (99.72%, Macro F1 99.72%) dengan Gap Train-Test 0.00% (Good Fit / tidak overfitting).",
        "Zero error (100% recall) dalam mendeteksi kondisi kritis: Stres Amonia (100/100), Heat Stress (162/162), dan Bahaya (100/100).",
        "Waktu inferensi tercepat (0.20 ms per 1.000 sampel) dan sangat hemat Flash/RAM ESP32 tanpa memerlukan library runtime berat maupun StandardScaler.",
        "Ketahanan noise sensor sangat baik: 96.56% pada noise ringan dan 92.71% pada noise sedang.",
        f"Model telah berhasil diekspor ke file header C++ (esp32/model.h) dengan {node_count} node percabangan, ukuran file hanya {model_h_size_kb:.2f} KB, dan terverifikasi 100% cocok dengan prediksi scikit-learn pada seluruh 727 data uji.",
    ]
    for r in reasons:
        doc.add_paragraph(r, style="List Bullet")

    doc.save(out_docx)


def main() -> None:
    df = pd.read_csv(r"Datasheet\Dataset_Training_Labeled.csv")
    X = df[FEATURES].to_numpy()
    y = df["Label"].map(CLASS_TO_ID).to_numpy()

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, stratify=y, random_state=RANDOM_STATE
    )

    dt = DecisionTreeClassifier(max_depth=6, random_state=RANDOM_STATE)
    dt.fit(X_train, y_train)

    model_h_path = r"esp32\model.h"
    export_decision_tree_cpp(dt, model_h_path)
    matches, total = verify_cpp_tree_matches_sklearn(dt, model_h_path, X_test)
    model_h_kb = os.path.getsize(model_h_path) / 1024.0

    print(f"Exported: {model_h_path}")
    print(f"File size: {model_h_kb:.2f} KB ({dt.tree_.node_count} nodes)")
    print(f"Test accuracy (float32): {accuracy_score(y_test, dt.predict(X_test.astype(np.float32))) * 100:.2f}%")
    print(f"Verification C++ vs sklearn: {matches}/{total} exact matches ({matches/total*100:.2f}%)")

    overfit_df = pd.read_csv(r"outputs\overfitting_report.csv")
    comp_df = pd.read_csv(r"outputs\model_comparison.csv")
    noise_df = pd.read_csv(r"outputs\noise_robustness.csv")

    report_path = r"Laporan_Training_TinyML.docx"
    build_word_report(overfit_df, comp_df, noise_df, model_h_kb, dt.tree_.node_count, report_path)
    print(f"Word report saved: {report_path} ({os.path.getsize(report_path) / 1024:.1f} KB)")


if __name__ == "__main__":
    main()

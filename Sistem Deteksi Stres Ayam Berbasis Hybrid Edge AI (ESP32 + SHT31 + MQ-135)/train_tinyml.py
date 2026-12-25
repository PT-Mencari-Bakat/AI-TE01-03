"""Training and benchmarking TinyML-candidate classifiers for chicken coop stress detection."""

from __future__ import annotations

import os
import pickle
import time
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)
from sklearn.model_selection import StratifiedKFold, cross_val_score, train_test_split
from sklearn.neighbors import KNeighborsClassifier
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC
from sklearn.tree import DecisionTreeClassifier

RANDOM_STATE = 42
CLASSES = ["Dingin", "Normal", "Stres Amonia", "Heat Stress", "Bahaya"]
FEATURES = ["Temperature_C", "Humidity_pct", "Ammonia_ppm"]


def compute_thi(temp_c: np.ndarray | pd.Series, rh_pct: np.ndarray | pd.Series) -> np.ndarray:
    """Calculate THI using Hill et al. / Spikings formula for dry-bulb temp and RH."""
    return temp_c - ((0.31 - 0.31 * (rh_pct / 100.0)) * (temp_c - 14.4))


def assign_label(temp_c: float, rh_pct: float, nh3_ppm: float) -> str:
    """Assign 5-class stress label from THI and NH3 thresholds."""
    thi = float(compute_thi(temp_c, rh_pct))
    if nh3_ppm >= 20.0:
        return "Bahaya" if thi > 27.0 else "Stres Amonia"
    if thi < 21.0:
        return "Dingin"
    if thi <= 27.0:
        return "Normal"
    return "Heat Stress"


def generate_synthetic_samples(rng: np.random.Generator, target_class: str, n: int) -> pd.DataFrame:
    """Generate realistic synthetic samples for underrepresented classes within Indonesian climate bounds."""
    rows: list[dict[str, float | str]] = []
    while len(rows) < n:
        if target_class == "Dingin":
            t = rng.uniform(17.5, 22.0)
            rh = rng.uniform(55.0, 90.0)
            nh3 = rng.uniform(0.5, 18.0)
        elif target_class == "Stres Amonia":
            t = rng.uniform(21.0, 28.0)
            rh = rng.uniform(55.0, 88.0)
            nh3 = rng.uniform(20.0, 55.0)
        elif target_class == "Bahaya":
            t = rng.uniform(28.5, 37.5)
            rh = rng.uniform(55.0, 90.0)
            nh3 = rng.uniform(20.0, 60.0)
        elif target_class == "Normal":
            t = rng.uniform(22.0, 28.0)
            rh = rng.uniform(50.0, 80.0)
            nh3 = rng.uniform(0.5, 18.5)
        else:  # Heat Stress
            t = rng.uniform(28.5, 38.0)
            rh = rng.uniform(50.0, 90.0)
            nh3 = rng.uniform(0.5, 18.5)

        if assign_label(t, rh, nh3) == target_class:
            rows.append(
                {
                    "Source": f"Synthetic_{target_class.replace(' ', '_')}",
                    "Temperature_C": round(float(t), 2),
                    "Humidity_pct": round(float(rh), 2),
                    "Ammonia_ppm": round(float(nh3), 2),
                    "THI": round(float(compute_thi(t, rh)), 2),
                    "Label": target_class,
                }
            )
    return pd.DataFrame(rows)


def build_dataset(excel_path: str, out_csv: str) -> pd.DataFrame:
    """Load merged real dataset, label it, and balance missing/scarce classes."""
    df = pd.read_excel(excel_path, sheet_name="Merged_Data")
    df_real = df.dropna(subset=FEATURES).copy()
    df_real["THI"] = compute_thi(df_real["Temperature_C"], df_real["Humidity_pct"]).round(2)
    df_real["Label"] = [
        assign_label(t, h, a)
        for t, h, a in zip(df_real["Temperature_C"], df_real["Humidity_pct"], df_real["Ammonia_ppm"])
    ]

    print("=== Distribusi Data Riil (2.401 baris) ===")
    print(df_real["Label"].value_counts().reindex(CLASSES, fill_value=0).to_string())

    rng = np.random.default_rng(RANDOM_STATE)
    target_per_class = 500
    parts = [df_real[["Source", *FEATURES, "THI", "Label"]]]
    counts = df_real["Label"].value_counts().to_dict()

    for cls in CLASSES:
        deficit = max(0, target_per_class - counts.get(cls, 0))
        if deficit > 0:
            parts.append(generate_synthetic_samples(rng, cls, deficit))

    df_final = pd.concat(parts, ignore_index=True)
    df_final.to_csv(out_csv, index=False)
    print(f"\n=== Distribusi Dataset Hybrid Final ({len(df_final)} baris) ===")
    print(df_final["Label"].value_counts().reindex(CLASSES, fill_value=0).to_string())
    return df_final


def estimate_esp32_footprint(name: str, model) -> str:
    """Estimate TinyML memory suitability and serialized size."""
    raw_kb = len(pickle.dumps(model)) / 1024.0
    if name == "Decision Tree":
        nodes = model.tree_.node_count
        return f"~{max(1.5, nodes * 0.08):.1f} KB (C++ if-else, {nodes} nodes)"
    if name == "Random Forest":
        nodes = sum(est.tree_.node_count for est in model.estimators_)
        return f"~{nodes * 0.08:.1f} KB (C++ micromlgen, {nodes} nodes)"
    if name == "SVM (RBF)":
        sv = model.named_steps["svc"].support_vectors_.shape[0]
        return f"~{sv * 0.025:.1f} KB ({sv} support vectors)"
    if name == "KNN (k=5)":
        return f"~{raw_kb:.1f} KB (simpan seluruh data train — berat di ESP32)"
    if name == "MLP (Neural Net)":
        coefs = model.named_steps["mlpclassifier"].coefs_
        params = sum(c.size for c in coefs) + sum(b.size for b in model.named_steps["mlpclassifier"].intercepts_)
        return f"~{max(2.0, params * 4 / 1024):.1f} KB ({params} params, TFLite Micro)"
    return f"~{raw_kb:.1f} KB"


def main() -> None:
    os.makedirs("outputs", exist_ok=True)
    df = build_dataset(r"Datasheet\Dataset_Gabungan.xlsx", r"Datasheet\Dataset_Training_Labeled.csv")

    X = df[FEATURES].to_numpy()
    y = df["Label"].to_numpy()

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, stratify=y, random_state=RANDOM_STATE
    )

    models = {
        "Decision Tree": DecisionTreeClassifier(max_depth=6, random_state=RANDOM_STATE),
        "Random Forest": RandomForestClassifier(n_estimators=15, max_depth=6, random_state=RANDOM_STATE),
        "SVM (RBF)": make_pipeline(StandardScaler(), SVC(kernel="rbf", C=10.0, random_state=RANDOM_STATE)),
        "KNN (k=5)": make_pipeline(StandardScaler(), KNeighborsClassifier(n_neighbors=5)),
        "MLP (Neural Net)": make_pipeline(
            StandardScaler(),
            MLPClassifier(hidden_layer_sizes=(16, 8), max_iter=600, random_state=RANDOM_STATE),
        ),
    }

    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=RANDOM_STATE)
    results = []
    cms = {}

    for name, model in models.items():
        cv_scores = cross_val_score(model, X_train, y_train, cv=cv, scoring="accuracy")
        model.fit(X_train, y_train)

        t0 = time.perf_counter()
        for _ in range(10):
            y_pred = model.predict(X_test)
        infer_ms_per_1k = ((time.perf_counter() - t0) / 10.0) / len(X_test) * 1000.0 * 1000.0

        results.append(
            {
                "Algoritma": name,
                "Test_Accuracy_%": round(accuracy_score(y_test, y_pred) * 100, 2),
                "CV_Accuracy_%": f"{cv_scores.mean() * 100:.2f} ± {cv_scores.std() * 100:.2f}",
                "Precision_%": round(precision_score(y_test, y_pred, average="macro", zero_division=0) * 100, 2),
                "Recall_%": round(recall_score(y_test, y_pred, average="macro", zero_division=0) * 100, 2),
                "F1_Score_%": round(f1_score(y_test, y_pred, average="macro", zero_division=0) * 100, 2),
                "Infer_ms_per_1k": round(infer_ms_per_1k, 2),
                "Estimasi_Memori_ESP32": estimate_esp32_footprint(name, model),
            }
        )
        cms[name] = confusion_matrix(y_test, y_pred, labels=CLASSES)

    res_df = pd.DataFrame(results).sort_values(by=["F1_Score_%", "Test_Accuracy_%"], ascending=False)
    res_df.to_csv(r"outputs\model_comparison.csv", index=False)

    print("\n=== Hasil Perbandingan Model ===")
    print(res_df.to_string(index=False))

    # Plot Confusion Matrices
    fig, axes = plt.subplots(1, len(models), figsize=(22, 4.5))
    for ax, (name, cm) in zip(axes, cms.items()):
        im = ax.imshow(cm, cmap="Blues")
        ax.set_title(name, fontsize=11, fontweight="bold")
        ax.set_xticks(range(len(CLASSES)))
        ax.set_yticks(range(len(CLASSES)))
        ax.set_xticklabels(CLASSES, rotation=35, ha="right", fontsize=8)
        ax.set_yticklabels(CLASSES, fontsize=8)
        ax.set_xlabel("Prediksi", fontsize=9)
        if ax is axes[0]:
            ax.set_ylabel("Aktual", fontsize=9)
        thresh = cm.max() / 2.0
        for i in range(cm.shape[0]):
            for j in range(cm.shape[1]):
                ax.text(
                    j,
                    i,
                    str(cm[i, j]),
                    ha="center",
                    va="center",
                    color="white" if cm[i, j] > thresh else "black",
                    fontsize=8,
                )
    plt.tight_layout()
    plt.savefig(r"outputs\confusion_matrices.png", dpi=160, bbox_inches="tight")
    plt.close()

    # Plot Comparison Bar Chart
    fig, ax = plt.subplots(figsize=(9, 4.5))
    x = np.arange(len(res_df))
    w = 0.35
    ax.bar(x - w / 2, res_df["Test_Accuracy_%"], width=w, label="Test Accuracy (%)", color="#2563eb")
    ax.bar(x + w / 2, res_df["F1_Score_%"], width=w, label="Macro F1-Score (%)", color="#10b981")
    ax.set_xticks(x)
    ax.set_xticklabels(res_df["Algoritma"], fontsize=9)
    ax.set_ylim(min(80, float(res_df["F1_Score_%"].min()) - 5), 101)
    ax.set_ylabel("Skor (%)")
    ax.set_title("Perbandingan Performa 5 Algoritma TinyML (Klasifikasi Stres Ayam)")
    ax.legend()
    ax.grid(axis="y", linestyle="--", alpha=0.4)
    for idx, row in enumerate(res_df.itertuples()):
        ax.text(idx - w / 2, row._2 + 0.3, f"{row._2:.1f}", ha="center", fontsize=8)
        ax.text(idx + w / 2, row._6 + 0.3, f"{row._6:.1f}", ha="center", fontsize=8)
    plt.tight_layout()
    plt.savefig(r"outputs\model_comparison_chart.png", dpi=160, bbox_inches="tight")
    plt.close()


if __name__ == "__main__":
    main()

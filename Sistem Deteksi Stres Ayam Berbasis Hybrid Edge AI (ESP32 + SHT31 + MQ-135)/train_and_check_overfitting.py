"""Complete TinyML training, Kaggle-style EDA, overfitting checks, and noise robustness evaluation."""

from __future__ import annotations

import base64
import json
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
from sklearn.model_selection import (
    StratifiedKFold,
    cross_val_score,
    learning_curve,
    train_test_split,
)
from sklearn.neighbors import KNeighborsClassifier
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC
from sklearn.tree import DecisionTreeClassifier

RANDOM_STATE = 42
CLASSES = ["Dingin", "Normal", "Stres Amonia", "Heat Stress", "Bahaya"]
CLASS_TO_ID = {c: i for i, c in enumerate(CLASSES)}
FEATURES = ["Temperature_C", "Humidity_pct", "Ammonia_ppm"]


def get_models() -> dict:
    return {
        "Decision Tree": DecisionTreeClassifier(max_depth=6, random_state=RANDOM_STATE),
        "Random Forest": RandomForestClassifier(n_estimators=15, max_depth=6, random_state=RANDOM_STATE),
        "SVM (RBF)": make_pipeline(StandardScaler(), SVC(kernel="rbf", C=10.0, random_state=RANDOM_STATE)),
        "KNN (k=5)": make_pipeline(StandardScaler(), KNeighborsClassifier(n_neighbors=5)),
        "MLP (Neural Net)": make_pipeline(
            StandardScaler(),
            MLPClassifier(
                hidden_layer_sizes=(16, 8),
                max_iter=600,
                early_stopping=True,
                validation_fraction=0.15,
                n_iter_no_change=25,
                random_state=RANDOM_STATE,
            ),
        ),
    }


def plot_correlation_heatmap(df: pd.DataFrame, out_path: str) -> None:
    corr_df = df[["Temperature_C", "Humidity_pct", "Ammonia_ppm", "THI"]].copy()
    corr_df["Label_ID"] = df["Label"].map(CLASS_TO_ID)
    corr = corr_df.corr()

    fig, ax = plt.subplots(figsize=(7, 5.5))
    im = ax.imshow(corr, cmap="coolwarm", vmin=-1, vmax=1)
    plt.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
    labels = list(corr.columns)
    ax.set_xticks(range(len(labels)))
    ax.set_yticks(range(len(labels)))
    ax.set_xticklabels(labels, rotation=30, ha="right")
    ax.set_yticklabels(labels)
    ax.set_title("Correlation Heatmap (Fitur Sensor, THI, dan Kelas Stres)", fontweight="bold")
    for i in range(len(labels)):
        for j in range(len(labels)):
            val = corr.iloc[i, j]
            ax.text(
                j,
                i,
                f"{val:.2f}",
                ha="center",
                va="center",
                color="white" if abs(val) > 0.55 else "black",
                fontsize=10,
                fontweight="bold",
            )
    plt.tight_layout()
    plt.savefig(out_path, dpi=160, bbox_inches="tight")
    plt.close()


def plot_feature_histograms(df: pd.DataFrame, out_path: str) -> None:
    fig, axes = plt.subplots(2, 3, figsize=(14, 8))
    cols = ["Temperature_C", "Humidity_pct", "Ammonia_ppm", "THI"]
    colors = ["#ef4444", "#3b82f6", "#f59e0b", "#8b5cf6"]

    for ax, col, color in zip(axes.flat[:4], cols, colors):
        ax.hist(df[col], bins=25, color=color, edgecolor="white", alpha=0.85)
        ax.set_title(f"Distribusi {col}", fontweight="bold")
        ax.set_xlabel(col)
        ax.set_ylabel("Frekuensi")
        ax.grid(axis="y", linestyle="--", alpha=0.4)

    # Class distribution bar chart
    ax_cls = axes.flat[4]
    counts = df["Label"].value_counts().reindex(CLASSES)
    bars = ax_cls.bar(CLASSES, counts.values, color=["#38bdf8", "#22c55e", "#eab308", "#f97316", "#dc2626"])
    ax_cls.set_title("Distribusi Kelas Label", fontweight="bold")
    ax_cls.set_ylabel("Jumlah Sampel")
    ax_cls.tick_params(axis="x", rotation=25)
    ax_cls.grid(axis="y", linestyle="--", alpha=0.4)
    for b in bars:
        ax_cls.text(b.get_x() + b.get_width() / 2, b.get_height() + 15, f"{int(b.get_height())}", ha="center", fontsize=9)

    axes.flat[5].axis("off")
    plt.suptitle("Exploratory Data Analysis (EDA) - Dataset Stres Ayam", fontsize=14, fontweight="bold")
    plt.tight_layout()
    plt.savefig(out_path, dpi=160, bbox_inches="tight")
    plt.close()


def plot_train_vs_test_gap(res_df: pd.DataFrame, out_path: str) -> None:
    fig, ax = plt.subplots(figsize=(10, 5))
    x = np.arange(len(res_df))
    w = 0.25
    b1 = ax.bar(x - w, res_df["Train_Acc_%"], width=w, label="Train Accuracy (%)", color="#6366f1")
    b2 = ax.bar(x, res_df["CV_Mean_%"], width=w, label="5-Fold CV Mean (%)", color="#10b981")
    b3 = ax.bar(x + w, res_df["Test_Acc_%"], width=w, label="Test Accuracy (%)", color="#f59e0b")

    ax.set_xticks(x)
    ax.set_xticklabels(res_df["Algoritma"], fontsize=10)
    ax.set_ylim(94, 101.2)
    ax.set_ylabel("Accuracy (%)")
    ax.set_title("Cek Overfitting: Train vs 5-Fold CV vs Test Accuracy", fontweight="bold", pad=28)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, 1.11), ncol=3, frameon=False)
    ax.grid(axis="y", linestyle="--", alpha=0.4)

    for bars in (b1, b2, b3):
        for b in bars:
            ax.text(
                b.get_x() + b.get_width() / 2,
                b.get_height() + 0.12,
                f"{b.get_height():.2f}",
                ha="center",
                fontsize=8,
            )

    plt.tight_layout()
    plt.savefig(out_path, dpi=160, bbox_inches="tight")
    plt.close()


def plot_cv_fold_scores(cv_dict: dict[str, np.ndarray], out_path: str) -> None:
    fig, ax = plt.subplots(figsize=(9, 4.8))
    folds = np.arange(1, 6)
    markers = ["o", "s", "^", "D", "v"]
    for (name, scores), m in zip(cv_dict.items(), markers):
        ax.plot(folds, scores * 100.0, marker=m, linewidth=2, label=f"{name} (avg={scores.mean()*100:.2f}%)")
    ax.set_xticks(folds)
    ax.set_xticklabels([f"Fold {i}" for i in folds])
    ax.set_ylim(95, 100.3)
    ax.set_xlabel("CV Iteration (Fold Number)")
    ax.set_ylabel("Accuracy (%)")
    ax.set_title("5-Fold Cross-Validation Scores per Algoritma (Gaya Kaggle)", fontweight="bold")
    ax.legend(loc="upper left", bbox_to_anchor=(1.02, 1.0), frameon=True, fontsize=9)
    ax.grid(True, linestyle="--", alpha=0.45)
    plt.tight_layout()
    plt.savefig(out_path, dpi=160, bbox_inches="tight")
    plt.close()


def plot_learning_curves(X_train: np.ndarray, y_train: np.ndarray, out_path: str) -> None:
    models = get_models()
    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=RANDOM_STATE)
    train_sizes_grid = np.linspace(0.1, 1.0, 8)

    fig, axes = plt.subplots(2, 3, figsize=(16, 9))
    for ax, (name, model) in zip(axes.flat, models.items()):
        sizes, train_scores, val_scores = learning_curve(
            model,
            X_train,
            y_train,
            cv=cv,
            scoring="accuracy",
            train_sizes=train_sizes_grid,
            n_jobs=-1,
        )
        tr_mean, tr_std = train_scores.mean(axis=1) * 100, train_scores.std(axis=1) * 100
        va_mean, va_std = val_scores.mean(axis=1) * 100, val_scores.std(axis=1) * 100

        ax.plot(sizes, tr_mean, "o-", color="#2563eb", label="Training Score")
        ax.fill_between(sizes, tr_mean - tr_std, tr_mean + tr_std, alpha=0.15, color="#2563eb")
        ax.plot(sizes, va_mean, "s-", color="#f97316", label="Validation Score (5-Fold CV)")
        ax.fill_between(sizes, va_mean - va_std, va_mean + va_std, alpha=0.15, color="#f97316")

        gap = tr_mean[-1] - va_mean[-1]
        ax.set_title(f"{name}\n(Final Gap = {gap:+.2f}%)", fontweight="bold", fontsize=11)
        ax.set_xlabel("Jumlah Data Training")
        ax.set_ylabel("Accuracy (%)")
        ax.set_ylim(85, 101)
        ax.grid(True, linestyle="--", alpha=0.4)
        ax.legend(loc="lower right", fontsize=8)

    axes.flat[5].axis("off")
    plt.suptitle("Learning Curves (Deteksi Overfitting / Underfitting)", fontsize=14, fontweight="bold")
    plt.tight_layout()
    plt.savefig(out_path, dpi=160, bbox_inches="tight")
    plt.close()


def plot_mlp_loss_curve(mlp_pipeline, out_path: str) -> None:
    mlp = mlp_pipeline.named_steps["mlpclassifier"]
    epochs = np.arange(1, len(mlp.loss_curve_) + 1)

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 4.2))
    ax1.plot(epochs, mlp.loss_curve_, color="#ef4444", linewidth=2, label="Training Loss")
    ax1.set_title("MLP Training Loss per Epoch", fontweight="bold")
    ax1.set_xlabel("Epoch")
    ax1.set_ylabel("Log Loss")
    ax1.grid(True, linestyle="--", alpha=0.4)
    ax1.legend()

    if hasattr(mlp, "validation_scores_") and mlp.validation_scores_:
        val_acc = np.array(mlp.validation_scores_) * 100.0
        ax2.plot(np.arange(1, len(val_acc) + 1), val_acc, color="#10b981", linewidth=2, label="Validation Accuracy (%)")
        ax2.set_title("MLP Validation Accuracy per Epoch (Early Stopping)", fontweight="bold")
        ax2.set_xlabel("Epoch")
        ax2.set_ylabel("Validation Accuracy (%)")
        ax2.grid(True, linestyle="--", alpha=0.4)
        ax2.legend(loc="lower right")
    else:
        ax2.axis("off")

    plt.tight_layout()
    plt.savefig(out_path, dpi=160, bbox_inches="tight")
    plt.close()


def plot_confusion_matrices(
    fitted_models: dict, X_test: np.ndarray, y_test: np.ndarray, out_path: str
) -> None:
    fig, axes = plt.subplots(1, len(fitted_models), figsize=(22, 4.5))
    for ax, (name, model) in zip(axes, fitted_models.items()):
        cm = confusion_matrix(y_test, model.predict(X_test), labels=list(range(len(CLASSES))))
        ax.imshow(cm, cmap="Blues")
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
    plt.savefig(out_path, dpi=160, bbox_inches="tight")
    plt.close()


def plot_noise_robustness(
    fitted_models: dict, X_test: np.ndarray, y_test: np.ndarray, out_path: str
) -> pd.DataFrame:
    """Simulate real SHT31 + MQ135 sensor noise levels on the test set."""
    rng = np.random.default_rng(RANDOM_STATE)
    # Noise levels: (label, std_temp_C, std_rh_pct, std_nh3_ppm)
    scenarios = [
        ("Clean (0x)", 0.0, 0.0, 0.0),
        ("Ringan\n(±0.3°C, ±2%RH, ±1ppm)", 0.3, 2.0, 1.0),
        ("Sedang\n(±0.5°C, ±3%RH, ±2ppm)", 0.5, 3.0, 2.0),
        ("Berat\n(±1.0°C, ±5%RH, ±4ppm)", 1.0, 5.0, 4.0),
    ]
    rows = []
    for scen_label, st, sh, sa in scenarios:
        X_noisy = X_test.copy()
        if st > 0:
            X_noisy[:, 0] += rng.normal(0, st, size=len(X_test))
            X_noisy[:, 1] = np.clip(X_noisy[:, 1] + rng.normal(0, sh, size=len(X_test)), 0, 100)
            X_noisy[:, 2] = np.clip(X_noisy[:, 2] + rng.normal(0, sa, size=len(X_test)), 0, 100)
        row = {"Skenario": scen_label.replace("\n", " ")}
        for name, model in fitted_models.items():
            row[name] = round(accuracy_score(y_test, model.predict(X_noisy)) * 100.0, 2)
        rows.append(row)

    noise_df = pd.DataFrame(rows)
    fig, ax = plt.subplots(figsize=(10, 4.8))
    x = np.arange(len(scenarios))
    markers = ["o", "s", "^", "D", "v"]
    for name, m in zip(fitted_models.keys(), markers):
        ax.plot(x, noise_df[name], marker=m, linewidth=2, label=name)
    ax.set_xticks(x)
    ax.set_xticklabels([s[0] for s in scenarios], fontsize=9)
    ax.set_ylim(75, 101)
    ax.set_ylabel("Test Accuracy (%)")
    ax.set_title("Uji Ketahanan Terhadap Noise Sensor (Simulasi SHT31 + MQ-135)", fontweight="bold")
    ax.legend(loc="lower left")
    ax.grid(True, linestyle="--", alpha=0.45)
    plt.tight_layout()
    plt.savefig(out_path, dpi=160, bbox_inches="tight")
    plt.close()
    return noise_df


def build_executed_notebook(
    df: pd.DataFrame,
    res_df: pd.DataFrame,
    noise_df: pd.DataFrame,
    out_ipynb: str,
) -> None:
    """Create a Kaggle-style Jupyter Notebook (.ipynb) with code, outputs, and embedded PNG plots."""

    def md_cell(text: str) -> dict:
        return {"cell_type": "markdown", "metadata": {}, "source": [line + "\n" for line in text.splitlines()]}

    def code_cell(code: str, text_output: str | None = None, image_path: str | None = None, exec_count: int = 1) -> dict:
        outputs = []
        if text_output:
            outputs.append(
                {
                    "name": "stdout",
                    "output_type": "stream",
                    "text": [line + "\n" for line in text_output.splitlines()],
                }
            )
        if image_path and os.path.exists(image_path):
            with open(image_path, "rb") as f:
                b64 = base64.b64encode(f.read()).decode("ascii")
            outputs.append(
                {
                    "data": {"image/png": b64, "text/plain": [f"<Figure: {os.path.basename(image_path)}>"]},
                    "metadata": {},
                    "output_type": "display_data",
                }
            )
        return {
            "cell_type": "code",
            "execution_count": exec_count,
            "metadata": {},
            "outputs": outputs,
            "source": [line + "\n" for line in code.splitlines()],
        }

    cells = [
        md_cell(
            "# Sistem Deteksi Stres Ayam (TinyML - AI + Embedded)\n"
            "Notebook evaluasi lengkap gaya Kaggle: EDA, Correlation Heatmap, Histogram, Komparasi 5 Algoritma TinyML, "
            "**Cek Overfitting (Train vs CV vs Test & Learning Curves)**, **Loss Curve MLP**, dan **Uji Noise Sensor**."
        ),
        code_cell(
            "import pandas as pd\n"
            "df = pd.read_csv('Datasheet/Dataset_Training_Labeled.csv')\n"
            "print('Shape:', df.shape)\n"
            "print(df.head())\n"
            "print('\\nDistribusi Kelas:\\n', df['Label'].value_counts())",
            text_output=(
                f"Shape: {df.shape}\n"
                + df.head().to_string()
                + "\n\nDistribusi Kelas:\n"
                + df["Label"].value_counts().reindex(CLASSES).to_string()
            ),
            exec_count=1,
        ),
        md_cell("## 1. Exploratory Data Analysis (EDA): Correlation Heatmap & Histograms"),
        code_cell(
            "# Correlation Heatmap antara Suhu, Kelembapan, Amonia, THI, dan Kelas Stres\n"
            "# (Dihasilkan otomatis oleh train_and_check_overfitting.py)",
            image_path=r"outputs\01_correlation_heatmap.png",
            exec_count=2,
        ),
        code_cell(
            "# Distribusi Histogram Fitur dan Kelas\n"
            "# (Dihasilkan otomatis oleh train_and_check_overfitting.py)",
            image_path=r"outputs\02_feature_histograms.png",
            exec_count=3,
        ),
        md_cell("## 2. Komparasi 5 Algoritma & Deteksi Overfitting (Train vs 5-Fold CV vs Test)"),
        code_cell(
            "res_df = pd.read_csv('outputs/overfitting_report.csv')\n"
            "print(res_df.to_string(index=False))",
            text_output=res_df.to_string(index=False),
            image_path=r"outputs\03_train_vs_test_overfitting.png",
            exec_count=4,
        ),
        md_cell("## 3. 5-Fold Cross-Validation Scores per Fold (Gaya Notebook Kaggle)"),
        code_cell(
            "# Plot skor akurasi di setiap Fold (Fold 1 - Fold 5) untuk memantau stabilitas model",
            image_path=r"outputs\04_cv_fold_scores.png",
            exec_count=5,
        ),
        md_cell("## 4. Learning Curves (Bukti Visual Tidak Overfitting / Underfitting)"),
        code_cell(
            "# Bandingkan kurva Training Score vs Validation Score seiring bertambahnya data",
            image_path=r"outputs\05_learning_curves.png",
            exec_count=6,
        ),
        md_cell("## 5. MLP Loss Curve & Validation Accuracy per Epoch"),
        code_cell(
            "# Memastikan kurva loss turun halus dan tidak memantul naik (early stopping)",
            image_path=r"outputs\06_mlp_loss_curve.png",
            exec_count=7,
        ),
        md_cell("## 6. Confusion Matrices & Uji Ketahanan Terhadap Noise Sensor (SHT31 + MQ-135)"),
        code_cell(
            "# Confusion Matrix pada Data Test (727 sampel)",
            image_path=r"outputs\confusion_matrices.png",
            exec_count=8,
        ),
        code_cell(
            "noise_df = pd.read_csv('outputs/noise_robustness.csv')\n"
            "print(noise_df.to_string(index=False))",
            text_output=noise_df.to_string(index=False),
            image_path=r"outputs\07_noise_robustness.png",
            exec_count=9,
        ),
    ]

    nb = {
        "cells": cells,
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python", "version": "3.11"},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }
    with open(out_ipynb, "w", encoding="utf-8") as f:
        json.dump(nb, f, indent=2)


def main() -> None:
    os.makedirs("outputs", exist_ok=True)
    df = pd.read_csv(r"Datasheet\Dataset_Training_Labeled.csv")

    plot_correlation_heatmap(df, r"outputs\01_correlation_heatmap.png")
    plot_feature_histograms(df, r"outputs\02_feature_histograms.png")

    X = df[FEATURES].to_numpy()
    y = df["Label"].map(CLASS_TO_ID).to_numpy()
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, stratify=y, random_state=RANDOM_STATE
    )

    models = get_models()
    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=RANDOM_STATE)

    rows = []
    cv_dict = {}
    fitted_models = {}

    for name, model in models.items():
        cv_scores = cross_val_score(model, X_train, y_train, cv=cv, scoring="accuracy")
        cv_dict[name] = cv_scores

        model.fit(X_train, y_train)
        fitted_models[name] = model

        train_acc = accuracy_score(y_train, model.predict(X_train)) * 100.0
        y_pred = model.predict(X_test)
        test_acc = accuracy_score(y_test, y_pred) * 100.0
        cv_mean = cv_scores.mean() * 100.0
        cv_std = cv_scores.std() * 100.0
        gap_train_test = train_acc - test_acc

        if abs(gap_train_test) <= 1.0 and cv_std <= 1.0:
            status = "Good Fit (Tidak Overfit)"
        elif gap_train_test > 2.5:
            status = "Indikasi Overfitting"
        else:
            status = "Good Fit (Gap Sangat Kecil)"

        rows.append(
            {
                "Algoritma": name,
                "Train_Acc_%": round(train_acc, 2),
                "CV_Mean_%": round(cv_mean, 2),
                "CV_Std_%": round(cv_std, 2),
                "Test_Acc_%": round(test_acc, 2),
                "Gap_Train_Test_%": round(gap_train_test, 2),
                "Macro_F1_%": round(f1_score(y_test, y_pred, average="macro") * 100.0, 2),
                "Status_Fit": status,
            }
        )

    res_df = pd.DataFrame(rows).sort_values(by="Test_Acc_%", ascending=False)
    res_df.to_csv(r"outputs\overfitting_report.csv", index=False)

    print("=== Laporan Cek Overfitting (Train vs 5-Fold CV vs Test) ===")
    print(res_df.to_string(index=False))

    plot_train_vs_test_gap(res_df, r"outputs\03_train_vs_test_overfitting.png")
    plot_cv_fold_scores(cv_dict, r"outputs\04_cv_fold_scores.png")
    plot_learning_curves(X_train, y_train, r"outputs\05_learning_curves.png")
    plot_mlp_loss_curve(fitted_models["MLP (Neural Net)"], r"outputs\06_mlp_loss_curve.png")
    plot_confusion_matrices(fitted_models, X_test, y_test, r"outputs\confusion_matrices.png")

    noise_df = plot_noise_robustness(fitted_models, X_test, y_test, r"outputs\07_noise_robustness.png")
    noise_df.to_csv(r"outputs\noise_robustness.csv", index=False)

    print("\n=== Uji Ketahanan Terhadap Noise Sensor (Accuracy %) ===")
    print(noise_df.to_string(index=False))

    build_executed_notebook(df, res_df, noise_df, r"TinyML_Stress_Detection_Training.ipynb")
    print("\nNotebook tersimpan di: TinyML_Stress_Detection_Training.ipynb")


if __name__ == "__main__":
    main()

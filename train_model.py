"""
===============================================================================
File        : train_model.py
Project     : Smart Predictive Maintenance System for Industrial Motors
Author      : Ahmed Diaa Rabia Lashin
Role        : Third-Year Electronics & Communications Engineering Student
Institution : Al-Azhar University, Faculty of Engineering, Cairo, Egypt
Academic Yr : 2026-2027 (December 2026)
Platform    : Python 3 (NumPy, scikit-learn, joblib)
Description : Generates/loads motor telemetry data, trains a Random Forest
              fault classifier (4 classes) and an Isolation Forest anomaly
              detector, evaluates accuracy, and exports serialized .joblib
              models for real-time inference in pdm_hub.py.
===============================================================================

Train Random Forest (Fault Classification) + Isolation Forest (Anomaly Detection)
for Smart Predictive Maintenance of Industrial Motors.

Classes:
  0: Normal
  1: Overload          (High current, slight temp rise, moderate RPM droop)
  2: Overheating       (High temperature, normal/moderate current)
  3: Mechanical Fault  (High vibration, fluctuating RPM/current)
"""

import numpy as np
import joblib
from sklearn.ensemble import RandomForestClassifier, IsolationForest
from sklearn.model_selection import train_test_split
from sklearn.metrics import classification_report, accuracy_score

FEATURES = ["temp_c", "current_a", "vibration_mms", "rpm"]
CLASS_NAMES = {
    0: "Normal",
    1: "Overload",
    2: "Overheating",
    3: "Mechanical Fault",
}


def generate_dataset(samples_per_class: int = 1000, seed: int = 42):
    rng = np.random.default_rng(seed)

    # 0: Normal
    normal = np.column_stack([
        rng.normal(42.0, 5.5, samples_per_class),    # temp_c
        rng.normal(6.5, 1.5, samples_per_class),     # current_a
        rng.normal(1.6, 0.5, samples_per_class),     # vibration_mms
        rng.normal(1480.0, 110.0, samples_per_class) # rpm
    ])

    # 1: Overload (High current, moderate temp rise, lower RPM)
    overload = np.column_stack([
        rng.normal(58.0, 7.0, samples_per_class),
        rng.normal(13.8, 2.0, samples_per_class),
        rng.normal(2.6, 0.7, samples_per_class),
        rng.normal(1180.0, 130.0, samples_per_class)
    ])

    # 2: Overheating (Very high temp, normal-to-elevated current)
    overheating = np.column_stack([
        rng.normal(78.0, 8.0, samples_per_class),
        rng.normal(8.2, 1.8, samples_per_class),
        rng.normal(2.2, 0.6, samples_per_class),
        rng.normal(1390.0, 120.0, samples_per_class)
    ])

    # 3: Mechanical Fault (High vibration, unstable RPM)
    mechanical = np.column_stack([
        rng.normal(52.0, 7.0, samples_per_class),
        rng.normal(8.8, 2.1, samples_per_class),
        rng.normal(6.2, 1.3, samples_per_class),
        rng.normal(1290.0, 220.0, samples_per_class)
    ])

    X = np.vstack([normal, overload, overheating, mechanical])
    # Clamp to realistic sensor ranges
    X[:, 0] = np.clip(X[:, 0], 10.0, 130.0)
    X[:, 1] = np.clip(X[:, 1], 0.0, 20.0)
    X[:, 2] = np.clip(X[:, 2], 0.0, 10.0)
    X[:, 3] = np.clip(X[:, 3], 0.0, 1800.0)

    y = np.concatenate([
        np.full(samples_per_class, 0),
        np.full(samples_per_class, 1),
        np.full(samples_per_class, 2),
        np.full(samples_per_class, 3),
    ])
    return X, y


def main():
    X, y = generate_dataset(samples_per_class=1000, seed=42)
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, random_state=42, stratify=y
    )

    # 1. Fault Classifier (Random Forest)
    rf = RandomForestClassifier(
        n_estimators=150,
        max_depth=12,
        random_state=42,
        n_jobs=-1,
    )
    rf.fit(X_train, y_train)
    y_pred = rf.predict(X_test)
    acc = accuracy_score(y_test, y_pred)

    print(f"Random Forest Test Accuracy: {acc * 100:.2f}%")
    print(classification_report(
        y_test, y_pred,
        target_names=[CLASS_NAMES[i] for i in range(4)]
    ))

    # 2. Anomaly Detector (Isolation Forest trained on Normal operation only)
    X_normal_train = X_train[y_train == 0]
    iforest = IsolationForest(
        n_estimators=150,
        contamination=0.03,
        random_state=42,
    )
    iforest.fit(X_normal_train)

    # Save models
    joblib.dump(rf, "motor_rf_model.joblib")
    joblib.dump(iforest, "motor_iforest.joblib")
    print("Saved: motor_rf_model.joblib & motor_iforest.joblib")


if __name__ == "__main__":
    main()
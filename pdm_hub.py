"""
===============================================================================
File        : pdm_hub.py
Project     : Smart Predictive Maintenance System for Industrial Motors
Author      : Ahmed Diaa Rabia Lashin
Role        : Third-Year Electronics & Communications Engineering Student
Institution : Al-Azhar University, Faculty of Engineering, Cairo, Egypt
Academic Yr : 2026-2027 (December 2026)
Platform    : Python 3 (pyserial, scikit-learn, UDP, firebase-admin, openpyxl)
Description : Central edge hub bridging Proteus/Arduino serial telemetry
              (COM1 @ 9600), real-time ML inference, LabVIEW SCADA (UDP 5005
              TX / 5006 RX), Firebase Realtime Database & remote E-STOP/RESET
              commands (/motor/command), and local Excel fault archival.
===============================================================================

Smart Predictive Maintenance Hub (Python)
Bridges:
  Proteus/Arduino (Serial) <-> AI Models (scikit-learn) <-> LabVIEW (UDP)
  <-> Firebase (RTDB Live + Remote E-STOP/RESET Commands + Firestore + FCM)
  <-> Local Excel Log (fault_history.xlsx)

Usage:
  1. Install deps:         pip install -r requirements.txt
  2. Train models first:   python train_model.py
  3. Test without Proteus: python pdm_hub.py --demo
  4. Run with Proteus:     python pdm_hub.py --port COM1 --baud 9600
"""

import argparse
import csv
import os
import random
import socket
import sys
import threading
import time
from datetime import datetime

import joblib
import numpy as np

try:
    import serial
except ImportError:
    serial = None

try:
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment
    OPENPYXL_AVAILABLE = True
except ImportError:
    OPENPYXL_AVAILABLE = False

try:
    import firebase_admin
    from firebase_admin import credentials, db, firestore, messaging
    FIREBASE_AVAILABLE = True
except ImportError:
    FIREBASE_AVAILABLE = False

CLASS_NAMES = {
    0: "Normal",
    1: "Overload",
    2: "Overheating",
    3: "Mechanical Fault",
}

# UDP Config for LabVIEW
LV_TX_HOST = "127.0.0.1"
LV_TX_PORT = 5005
LV_RX_HOST = "127.0.0.1"
LV_RX_PORT = 5006

# Firebase Config
FIREBASE_CRED_PATH = "serviceAccountKey.json"
FIREBASE_DB_URL = "https://smart-in-test-mode-default-rtdb.firebaseio.com/"

# Local Excel / CSV Logging Config
EXCEL_LOG_PATH = "fault_history.xlsx"
CSV_FALLBACK_PATH = "fault_history.csv"
FAULT_LOG_COOLDOWN_SEC = 10.0

LOG_HEADERS = [
    "Timestamp",
    "Fault Type",
    "Temp (C)",
    "Current (A)",
    "Vibration (mm/s)",
    "RPM",
    "Fan",
    "E-Stop",
    "Confidence (%)",
    "Anomaly",
]


class ExcelFaultLogger:
    """Logs motor faults to fault_history.xlsx (with safe CSV fallback if open/missing openpyxl)."""

    def __init__(self, xlsx_path: str = EXCEL_LOG_PATH, csv_path: str = CSV_FALLBACK_PATH):
        self.xlsx_path = xlsx_path
        self.csv_path = csv_path
        self.last_log_ts = 0.0
        self.last_fault_label = "Normal"

        if OPENPYXL_AVAILABLE:
            self._ensure_workbook()
            print(f"[Excel] Fault logger ready -> {self.xlsx_path}")
        else:
            print(f"[Excel] 'openpyxl' not installed -> logging to {self.csv_path} instead.")

    def _ensure_workbook(self):
        if os.path.exists(self.xlsx_path):
            return
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Fault History"
        ws.append(LOG_HEADERS)

        header_fill = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True)
        for col_idx, _ in enumerate(LOG_HEADERS, start=1):
            cell = ws.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")

        col_widths = [20, 18, 11, 13, 17, 9, 7, 9, 15, 10]
        for idx, width in enumerate(col_widths, start=1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(idx)].width = width

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = "A1:J1"
        wb.save(self.xlsx_path)

    def _append_csv(self, row: list):
        file_exists = os.path.exists(self.csv_path)
        with open(self.csv_path, "a", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            if not file_exists:
                writer.writerow(LOG_HEADERS)
            writer.writerow(row)

    def log_if_fault(self, payload: dict):
        is_danger = (payload["fault_id"] != 0) or (payload["estop"] == 1)
        if not is_danger:
            self.last_fault_label = "Normal"
            return

        now = time.time()
        label = payload["fault_label"]
        state_changed = (label != self.last_fault_label)
        if not state_changed and (now - self.last_log_ts < FAULT_LOG_COOLDOWN_SEC):
            return

        self.last_log_ts = now
        self.last_fault_label = label

        ts_local = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        row = [
            ts_local,
            label,
            payload["temp_c"],
            payload["current_a"],
            payload["vibration_mms"],
            payload["rpm"],
            "ON" if payload["fan"] else "OFF",
            "YES" if payload["estop"] else "NO",
            round(payload["confidence"] * 100.0, 1),
            "YES" if payload["anomaly"] else "NO",
        ]

        if OPENPYXL_AVAILABLE:
            try:
                self._ensure_workbook()
                wb = openpyxl.load_workbook(self.xlsx_path)
                ws = wb.active
                ws.append(row)
                ws.auto_filter.ref = f"A1:J{ws.max_row}"
                wb.save(self.xlsx_path)
                print(f"[Excel] Saved fault: {label} @ {ts_local}")
                return
            except PermissionError:
                print(f"[Excel] Close '{self.xlsx_path}' in Excel! Saving temporarily to {self.csv_path}.")
            except Exception as exc:
                print(f"[Excel] Save error ({exc}) -> saving to {self.csv_path}.")

        try:
            self._append_csv(row)
            print(f"[CSV] Saved fault: {label} @ {ts_local}")
        except Exception as exc:
            print(f"[CSV] Error: {exc}")


class FirebaseClient:
    def __init__(self, cred_path: str, db_url: str):
        self.enabled = False
        self.fs = None
        self.firestore_ok = True
        self.rtdb_ref = None
        self.cmd_ref = None
        self.last_fault_log_ts = 0.0
        self.last_logged_fault = 0

        if not FIREBASE_AVAILABLE:
            print("[Firebase] firebase-admin not installed -> running offline mode.")
            return
        if not os.path.exists(cred_path):
            print(f"[Firebase] '{cred_path}' not found -> running offline mode.")
            return
        if "YOUR-PROJECT-ID" in db_url:
            print("[Firebase] Update FIREBASE_DB_URL before enabling cloud sync -> offline mode.")
            return

        try:
            cred = credentials.Certificate(cred_path)
            firebase_admin.initialize_app(cred, {"databaseURL": db_url})
            self.rtdb_ref = db.reference("motor/live")
            self.cmd_ref = db.reference("motor/command")
            self.fs = firestore.client()
            self.enabled = True
            print("[Firebase] Connected to Realtime Database & Firestore.")
        except Exception as exc:
            print(f"[Firebase] Init failed ({exc}) -> running offline mode.")

    def push_live(self, payload: dict):
        if not self.enabled:
            return
        try:
            self.rtdb_ref.set(payload)
        except Exception as exc:
            print(f"[Firebase RTDB] Error: {exc}")

    def poll_command(self):
        """Returns 'ESTOP', 'RESET', or None, and clears the command once consumed."""
        if not self.enabled:
            return None
        try:
            data = self.cmd_ref.get()
            if isinstance(data, dict):
                action = str(data.get("action", "")).strip().upper()
                if action in ("ESTOP", "RESET"):
                    self.cmd_ref.delete()
                    return action
        except Exception as exc:
            print(f"[Firebase CMD] Read error: {exc}")
        return None

    def log_fault_and_alert(self, payload: dict):
        if not self.enabled:
            return
        fault_id = payload["fault_id"]
        is_danger = (fault_id != 0) or (payload["estop"] == 1)
        if not is_danger:
            self.last_logged_fault = 0
            return

        now = time.time()
        state_changed = (fault_id != self.last_logged_fault)
        if not state_changed and (now - self.last_fault_log_ts < FAULT_LOG_COOLDOWN_SEC):
            return

        self.last_fault_log_ts = now
        self.last_logged_fault = fault_id

        if self.firestore_ok:
            try:
                self.fs.collection("fault_history").add({
                    **payload,
                    "created_at": firestore.SERVER_TIMESTAMP,
                })
            except Exception as exc:
                msg = str(exc)
                if "has not been used" in msg or "SERVICE_DISABLED" in msg:
                    self.firestore_ok = False
                    print("[Firestore] API disabled in Firebase Console -> skipping cloud log (RTDB & Excel still active).")
                else:
                    print(f"[Firestore] Log error: {exc}")

        try:
            msg = messaging.Message(
                notification=messaging.Notification(
                    title=f"Motor Alert: {payload['fault_label']}",
                    body=(
                        f"T={payload['temp_c']}C | I={payload['current_a']}A | "
                        f"Vib={payload['vibration_mms']}mm/s | RPM={payload['rpm']}"
                    ),
                ),
                topic="motor_alerts",
            )
            messaging.send(msg)
        except Exception as exc:
            print(f"[FCM] Alert skipped: {exc}")


class DemoSensorStream:
    """Cycles through Normal, Overload, Overheating, and Mechanical Fault every 8s."""
    def __init__(self):
        self.start = time.time()
        self.estop = 0

    def write(self, data: bytes):
        cmd = data.decode(errors="ignore").strip().upper()
        if cmd == "E":
            self.estop = 1
        elif cmd == "R":
            self.estop = 0

    def readline(self) -> bytes:
        time.sleep(0.5)
        phase = int((time.time() - self.start) // 8) % 4
        if self.estop:
            return b"48.0,0.0,0.2,0,1,1\n"
        if phase == 0:
            t, i, v, rpm, fan = 42.0, 6.4, 1.5, 1490, 0
        elif phase == 1:
            t, i, v, rpm, fan = 60.0, 14.2, 2.7, 1170, 1
        elif phase == 2:
            t, i, v, rpm, fan = 79.5, 8.3, 2.1, 1380, 1
        else:
            t, i, v, rpm, fan = 53.0, 8.9, 6.6, 1260, 0

        t += random.uniform(-1.5, 1.5)
        i += random.uniform(-0.4, 0.4)
        v += random.uniform(-0.2, 0.2)
        rpm += random.randint(-25, 25)
        return f"{t:.1f},{i:.1f},{v:.1f},{max(0, rpm)},{fan},0\n".encode()


def load_models():
    if not os.path.exists("motor_rf_model.joblib") or not os.path.exists("motor_iforest.joblib"):
        print("Models not found. Run 'python train_model.py' first.")
        sys.exit(1)
    return joblib.load("motor_rf_model.joblib"), joblib.load("motor_iforest.joblib")


def udp_command_listener(ser_conn, stop_event: threading.Event):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((LV_RX_HOST, LV_RX_PORT))
    sock.settimeout(0.5)
    print(f"[UDP RX] Listening for LabVIEW commands on {LV_RX_HOST}:{LV_RX_PORT}")

    while not stop_event.is_set():
        try:
            data, _ = sock.recvfrom(256)
        except socket.timeout:
            continue
        cmd = data.decode(errors="ignore").strip().upper()
        if cmd == "ESTOP":
            print("[CMD] Emergency Stop triggered from LabVIEW!")
            ser_conn.write(b"E")
        elif cmd == "RESET":
            print("[CMD] Reset triggered from LabVIEW.")
            ser_conn.write(b"R")
    sock.close()


def firebase_command_listener(fb: FirebaseClient, ser_conn, stop_event: threading.Event):
    """Polls Firebase RTDB /motor/command for remote E-STOP / RESET buttons."""
    if not fb.enabled:
        return
    print("[Firebase CMD] Listening for remote E-STOP / RESET on /motor/command")
    while not stop_event.is_set():
        action = fb.poll_command()
        if action == "ESTOP":
            print("[Firebase CMD] Emergency Stop triggered from Web Dashboard!")
            try:
                ser_conn.write(b"E")
            except Exception as exc:
                print(f"[Serial Write] Error: {exc}")
        elif action == "RESET":
            print("[Firebase CMD] Reset triggered from Web Dashboard.")
            try:
                ser_conn.write(b"R")
            except Exception as exc:
                print(f"[Serial Write] Error: {exc}")
        time.sleep(0.6)


def main():
    parser = argparse.ArgumentParser(description="Smart Motor Predictive Maintenance Hub")
    parser.add_argument("--port", default="COM1", help="Serial port connected to Proteus COMPIM")
    parser.add_argument("--baud", type=int, default=9600, help="Serial baud rate")
    parser.add_argument("--demo", action="store_true", help="Run with simulated motor sensor stream")
    parser.add_argument("--db-url", default=FIREBASE_DB_URL, help="Firebase Realtime Database URL")
    parser.add_argument("--cred", default=FIREBASE_CRED_PATH, help="Firebase service account JSON path")
    parser.add_argument("--excel", default=EXCEL_LOG_PATH, help="Excel output path for fault history")
    args = parser.parse_args()

    rf, iforest = load_models()
    fb = FirebaseClient(args.cred, args.db_url)
    excel_logger = ExcelFaultLogger(xlsx_path=args.excel)

    if args.demo:
        print("[Serial] Running in DEMO simulation mode.")
        ser = DemoSensorStream()
    else:
        if serial is None:
            print("pyserial not installed. Run: pip install -r requirements.txt")
            sys.exit(1)
        ser = serial.Serial(args.port, args.baud, timeout=1.0)
        print(f"[Serial] Connected to {args.port} @ {args.baud} baud")

    udp_tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    stop_event = threading.Event()
    rx_thread = threading.Thread(target=udp_command_listener, args=(ser, stop_event), daemon=True)
    rx_thread.start()
    fb_cmd_thread = threading.Thread(target=firebase_command_listener, args=(fb, ser, stop_event), daemon=True)
    fb_cmd_thread.start()

    print(f"[UDP TX] Streaming to LabVIEW on {LV_TX_HOST}:{LV_TX_PORT} ... Press Ctrl+C to stop.")
    try:
        while True:
            raw = ser.readline().decode(errors="ignore").strip()
            if not raw:
                continue
            parts = raw.split(",")
            if len(parts) != 6:
                continue

            try:
                temp_c = float(parts[0])
                current_a = float(parts[1])
                vib_mms = float(parts[2])
                rpm = int(float(parts[3]))
                fan = int(parts[4])
                estop = int(parts[5])
            except ValueError:
                continue

            sample = np.array([[temp_c, current_a, vib_mms, float(rpm)]])
            probs = rf.predict_proba(sample)[0]
            fault_id = int(np.argmax(probs))
            confidence = float(probs[fault_id])
            fault_label = "E-STOP" if estop else CLASS_NAMES[fault_id]
            anomaly = 1 if (iforest.predict(sample)[0] == -1 or estop == 1) else 0

            if not args.demo and estop == 0:
                try:
                    ser.write(f"W{fault_id}".encode())
                except Exception:
                    pass

            lv_line = (
                f"{temp_c:.1f},{current_a:.1f},{vib_mms:.1f},{rpm},"
                f"{fan},{estop},{fault_id},{fault_label},{confidence:.2f},{anomaly}"
            )
            udp_tx.sendto(lv_line.encode(), (LV_TX_HOST, LV_TX_PORT))

            payload = {
                "temp_c": round(temp_c, 1),
                "current_a": round(current_a, 1),
                "vibration_mms": round(vib_mms, 1),
                "rpm": rpm,
                "fan": fan,
                "estop": estop,
                "fault_id": fault_id,
                "fault_label": fault_label,
                "confidence": round(confidence, 2),
                "anomaly": anomaly,
                "timestamp": datetime.now().isoformat(timespec="seconds"),
            }

            fb.push_live(payload)
            fb.log_fault_and_alert(payload)
            excel_logger.log_if_fault(payload)

            print(
                f"T={temp_c:4.1f}C | I={current_a:4.1f}A | V={vib_mms:3.1f}mm/s | "
                f"RPM={rpm:4d} | Fan={fan} | {fault_label:<16} ({confidence*100:5.1f}%) | "
                f"Anom={anomaly}"
            )
    except KeyboardInterrupt:
        print("\nStopping Smart Motor Hub...")
    finally:
        stop_event.set()
        udp_tx.close()
        if not args.demo and hasattr(ser, "close"):
            ser.close()


if __name__ == "__main__":
    main()
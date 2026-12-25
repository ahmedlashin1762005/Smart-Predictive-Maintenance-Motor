# Smart Predictive Maintenance System for Industrial Motors

An end-to-end **Smart Predictive Maintenance (PdM)** platform for industrial motors that integrates **Proteus 9 hardware simulation**, **Arduino Uno fail-safe control**, **scikit-learn machine learning diagnostics**, **LabVIEW SCADA**, **Firebase Realtime Database IoT monitoring & remote control**, and **local Excel fault archival**.

**Live Web Dashboard:** https://stunning-panda-15462b.netlify.app/

## System Overview

The system combines five coordinated layers in a closed-loop architecture:

| Layer | Component | Role |
| :--- | :--- | :--- |
| **1. Embedded & Hardware** | `Smart.pdsprj` + `arduino_motor_pdm.ino` | Reads LM35 temperature, current, vibration, and speed; enforces local relay fail-safe trips; updates 16×2 LCD; exchanges UART frames (`COM2` @ `9600` baud). |
| **2. Edge AI & Hub** | `train_model.py` + `pdm_hub.py` | Classifies motor health with **Random Forest** (`Normal`, `Overload`, `Overheating`, `Mechanical Fault`) and detects anomalies with **Isolation Forest**. Bridges Serial, UDP, Firebase, and Excel. |
| **3. Local SCADA** | `Predective.vi` (LabVIEW) | Displays live gauges, fault classification, confidence %, status LEDs, 3 waveform charts (`temp`, `Current`, `RPM`), and local `E-Stop` / `Reset` controls. |
| **4. Cloud IoT Dashboard** | `motor_pdm_dashboard.html` | Hosted on Netlify (`index.html`). Polls `/motor/live.json` every `1000 ms`, plots live trends, logs fault history, supports Demo Mode, and sends remote `E-STOP` / `RESET` commands to `/motor/command.json`. |
| **5. Fault Archival** | `fault_history.xlsx` | Automatically saves timestamped fault events with sensor snapshots, confidence, fan state, and anomaly flag (with automatic CSV fallback `fault_history.csv` if Excel locks the file). |

## Repository Structure

```text
Smart-Predictive-Maintenance/
├── arduino_motor_pdm.ino               # Arduino Uno firmware (Proteus 9 + COMPIM)
├── train_model.py                      # Trains Random Forest & Isolation Forest models
├── pdm_hub.py                          # Python Serial <-> AI <-> LabVIEW <-> Firebase <-> Excel hub
├── requirements.txt                    # Python dependencies
├── motor_pdm_dashboard.html            # IoT web dashboard (deploy as index.html on Netlify)
├── Smart.pdsprj                        # Proteus 9 Professional schematic project
├── Predective.vi                       # LabVIEW SCADA front panel & block diagram
├── Smart_Motor_PdM_Project_Report.docx # Full technical project report (English, B&W)
├── Smart_Motor_PdM_Presentation.pptx   # 13-slide presentation deck
├── .gitignore                          # Protects private keys & temporary files
└── README.md                           # Project documentation
```

> **Security Note:** Never commit `serviceAccountKey.json` (your Firebase Admin private key) to a public repository. It is intentionally excluded via `.gitignore`.

## Hardware Pinout (`arduino_motor_pdm.ino`)

| Arduino Pin | Component | Function / Range |
| :--- | :--- | :--- |
| `D0 / D1` | `COMPIM` (`P1`) & Virtual Terminal | UART Serial RX / TX (`9600`, `8N1`) |
| `D2` | Local E-Stop Push Button | Active-LOW hardware stop (`INPUT_PULLUP`) |
| `D3` | `L293D EN1` (Pin 1) | PWM motor speed control (`0–255` → `0–1800 RPM`) |
| `D4 – D7` | `LM016L` LCD (`D4–D7`) | 4-bit parallel data bus |
| `D8 / D9` | `LM016L` LCD (`RS / EN`) | Register select and enable |
| `D10` | Cooling Fan Relay (`RL2`) | `5V` relay via `2N2222` + `1kΩ` + `1N4007` (ON `≥55°C`, OFF `≤48°C`) |
| `D11` | Main Motor Relay (`RL1`) | Cuts `+12V` to `L293D VS` (Pin 8) on trip or E-Stop |
| `D12` | Buzzer (`BUZ1`) + Red LED (`D3`) | Alarm output (`220Ω` series resistor) |
| `D13` | Green LED (`D4`) | Normal running indicator (`220Ω` series resistor) |
| `A0` | `LM35` (`U1`) | Temperature sensor (`10 mV/°C`, `0–150°C`) |
| `A1` | Potentiometer (`I`) | Load current (`0.0–20.0 A`) |
| `A2` | Potentiometer (`V`) | Vibration (`0.0–10.0 mm/s RMS`) |
| `A3` | Potentiometer (`RPM`) | Speed setpoint (`0–100%` PWM) |

### Protection Thresholds & Reset Reference Mode

- **Autonomous Local Critical Trip:** `T ≥ 85.0°C`, `I ≥ 16.0 A`, or `V ≥ 7.5 mm/s` immediately cuts relay `D11`, forces `PWM = 0`, turns on the alarm (`D12`), and engages the cooling fan (`D10`).
- **Reset Reference Mode (Simulation):** Pressing `RESET` (while `D2` is released) restores safe baseline values (`35.0°C`, `5.0 A`, `1.5 mm/s`, `PWM = 170` ≈ `1135 RPM`, LCD `REF OK`). Moving any potentiometer or temperature sensor in Proteus by more than `25` ADC counts (~`2.5%`) automatically returns the controller to live hardware readings.

## Communication Protocols

| Interface | Port / Path | Format |
| :--- | :--- | :--- |
| Arduino → Python | `COM2 → COM1` (`9600` baud, every `500 ms`) | `T,I,V,RPM,FAN,ESTOP\n` |
| Python → Arduino | `COM1 → COM2` (`9600` baud) | `E` (E-Stop), `R` (Reset), `W0`–`W3` (AI status) |
| Python → LabVIEW | UDP `127.0.0.1:5005` | `T,I,V,RPM,FAN,ESTOP,FAULT_ID,FAULT_LABEL,CONFIDENCE,ANOMALY` |
| LabVIEW → Python | UDP `127.0.0.1:5006` | `ESTOP` or `RESET` |
| Python → Firebase | HTTPS `/motor/live` | JSON telemetry payload |
| Dashboard → Firebase | HTTP `PUT /motor/command.json` | `{ "action": "ESTOP" \| "RESET", "ts": <epoch_ms> }` |

## Installation & How to Run Locally

### 1. Clone the Repository

```bash
git clone https://github.com/<YOUR-USERNAME>/<YOUR-REPO-NAME>.git
cd <YOUR-REPO-NAME>
```

### 2. Install Python Dependencies

Python `3.10+` is recommended.

```bash
pip install -r requirements.txt
```

### 3. Train the Machine Learning Models

This generates `motor_rf_model.joblib` and `motor_iforest.joblib` in the project directory:

```bash
python train_model.py
```

### 4. Configure Firebase (Optional for Cloud Sync & Remote Buttons)

1. Open your **Firebase Console** → **Realtime Database** → create a database (test mode for local prototyping) and copy its root URL (e.g., `https://<project-id>-default-rtdb.firebaseio.com/`).
2. Go to **Project Settings → Service accounts → Generate new private key**, save the downloaded file as **`serviceAccountKey.json`** inside the project folder (do not push it to GitHub).
3. Update `FIREBASE_DB_URL` in `pdm_hub.py` and the default URL in `motor_pdm_dashboard.html` if you use your own Firebase project.

*(If `serviceAccountKey.json` is not present, `pdm_hub.py` automatically runs in offline mode while still supporting Proteus, LabVIEW, and Excel logging.)*

### 5. Set Up Virtual Serial Ports (Required for Proteus)

Create a linked virtual serial port pair (**`COM1 ↔ COM2`**) using a tool such as **Virtual Serial Port Driver (VSPD)** or **com0com**:
- `COM2` is assigned to `COMPIM` (`P1`) inside Proteus (`9600` baud).
- `COM1` is opened by `pdm_hub.py` (`9600` baud).

### 6. Flash the Arduino Firmware in Proteus

1. Open `arduino_motor_pdm.ino` in **Arduino IDE**.
2. Select **Tools → Board → Arduino Uno**.
3. Click **Sketch → Export Compiled Binary** to generate the `.hex` file.
4. Open `Smart.pdsprj` in **Proteus 9 Professional**, double-click the Arduino Uno (`ARD1`), select the generated `.hex` file as the **Program File**, and click **Play** to start the simulation.

### 7. Run the Python Edge Hub

- **With Proteus connected:**
  ```bash
  python pdm_hub.py --port COM1 --baud 9600
  ```
- **Without Proteus (Demo simulation mode):**
  ```bash
  python pdm_hub.py --demo
  ```

Expected startup messages:
```text
[Firebase] Connected to Realtime Database & Firestore.
[Excel] Fault logger ready -> fault_history.xlsx
[Serial] Connected to COM1 @ 9600 baud
[UDP RX] Listening for LabVIEW commands on 127.0.0.1:5006
[Firebase CMD] Listening for remote E-STOP / RESET on /motor/command
[UDP TX] Streaming to LabVIEW on 127.0.0.1:5005 ... Press Ctrl+C to stop.
```

### 8. Run LabVIEW SCADA

Open **`Predective.vi`** in **LabVIEW** and click the **Run** arrow. Telemetry gauges and waveform charts will begin updating immediately via UDP port `5005`.

### 9. Open or Deploy the Web Dashboard

- **Run locally:** Open `motor_pdm_dashboard.html` directly in any modern browser.
- **Deploy publicly (Netlify Drop):** Rename a copy of `motor_pdm_dashboard.html` to **`index.html`**, place it in a folder, and drag that folder onto **app.netlify.com/drop**.

## Key Troubleshooting Lessons

- **Proteus `RL2` duplicate reference:** Always place a fresh `RELAY` from the device library instead of copy-pasting wired relays.
- **`COMPIM` blank terminal:** Swap `Pin 2 (RXD)` and `Pin 3 (TXD)` if Arduino TX fights `COMPIM` RXD.
- **LabVIEW `Error 60` / `Error 1`:** Place `UDP Open (5005)` outside the `While Loop`, and route `connection ID` through the right loop border tunnel to `UDP Close`.
- **Firebase `Value must not be None.`:** In `firebase-admin`, clear a Realtime Database node using `cmd_ref.delete()`, not `cmd_ref.set(None)`.
- **Excel file locked:** Close `fault_history.xlsx` while editing; otherwise the logger safely redirects events to `fault_history.csv`.

## Author

- **Name:** Ahmed Diaa Rabia Lashin
- **Academic Level:** Third-Year Undergraduate Student (2026–2027)
- **Department:** Electronics and Communications Engineering Department
- **University:** Al-Azhar University, Faculty of Engineering, Cairo, Egypt

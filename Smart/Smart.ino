/*
 * ============================================================================
 * File        : arduino_motor_pdm.ino
 * Project     : Smart Predictive Maintenance System for Industrial Motors
 * Author      : Ahmed Diaa Rabia Lashin
 * Role        : Third-Year Electronics & Communications Engineering Student
 * Institution : Al-Azhar University, Faculty of Engineering, Cairo, Egypt
 * Academic Yr : 2026-2027 (December 2026)
 * Platform    : Arduino Uno R3 (Proteus 9 Professional + COMPIM @ 9600 baud)
 * Description : Reads LM35 temperature, current, vibration, and speed sensors;
 *               controls cooling fan hysteresis (D10), main motor relay (D11),
 *               alarm/status LEDs, 16x2 LCD, fail-safe trip, latching E-Stop,
 *               Reset Reference Mode, and UART CSV protocol with Python hub.
 * ============================================================================
 * Hardware: Proteus 8/9 + COMPIM (9600 baud)
 *
 * Pinout (No Conflicts):
 *   D0, D1  : Serial RX/TX -> COMPIM (9600, 8N1)
 *   D2      : Local E-STOP Button (INPUT_PULLUP, active LOW)
 *   D3      : Motor PWM Speed Control (to L293D EN1 or MOSFET Gate)
 *   D4..D7  : LCD 16x2 Data (D4, D5, D6, D7)
 *   D8      : LCD RS
 *   D9      : LCD EN
 *   D10     : Cooling Fan Relay (HIGH = ON)
 *   D11     : Main Motor Relay (HIGH = Motor Enabled, LOW = Cut Off)
 *   D12     : Alarm Buzzer + Red LED (HIGH = Alarm)
 *   D13     : Normal / Running Green LED
 *   A0      : LM35 Temperature Sensor (0-150 C -> Vout = 10 mV/C)
 *   A1      : Potentiometer - Current / Load (0.0 - 20.0 A)
 *   A2      : Potentiometer - Vibration (0.0 - 10.0 mm/s RMS)
 *   A3      : Potentiometer - Speed Setpoint (0 - 100% PWM -> 0 - 1800 RPM)
 *
 * Serial Protocol (PC <-> Arduino):
 *   TX (every 500 ms): T,I,V,RPM,FAN,ESTOP\n
 *     Example: 42.5,6.8,1.9,1420,0,0
 *   RX commands:
 *     E  -> Emergency Stop (Latching)
 *     R  -> Reset Emergency Stop & return to safe Reference Values
 *     W0 -> AI Status: NORMAL
 *     W1 -> AI Status: OVERLOAD
 *     W2 -> AI Status: OVERHEAT
 *     W3 -> AI Status: MECH FLT
 */

#include <LiquidCrystal.h>

// LCD Pins: RS, EN, D4, D5, D6, D7
LiquidCrystal lcd(8, 9, 4, 5, 6, 7);

// I/O Pins
const int PIN_LM35        = A0;
const int PIN_CURRENT_POT = A1;
const int PIN_VIB_POT     = A2;
const int PIN_SPEED_POT   = A3;

const int PIN_ESTOP_BTN   = 2;
const int PIN_MOTOR_PWM   = 3;
const int PIN_FAN_RELAY   = 10;
const int PIN_MOTOR_RELAY = 11;
const int PIN_ALARM       = 12;
const int PIN_OK_LED      = 13;

// Safety Thresholds (Local hardware fail-safe)
const float TEMP_FAN_ON   = 55.0;   // Turn cooling fan ON
const float TEMP_FAN_OFF  = 48.0;   // Hysteresis turn OFF
const float TEMP_CRITICAL = 85.0;   // Auto trip relay
const float CURR_CRITICAL = 16.0;   // Auto trip relay
const float VIB_CRITICAL  = 7.5;    // Auto trip relay

// Safe Reference Values used when RESET is triggered (for Proteus simulation)
// Exits automatically back to live sensors as soon as you move any pot / LM35.
const float REF_TEMP_C    = 35.0;   // Safe baseline temperature (C)
const float REF_CURR_A    = 5.0;    // Safe baseline current (A)
const float REF_VIB_MMS   = 1.5;    // Safe baseline vibration (mm/s)
const int   REF_PWM_DUTY  = 170;    // ~1135 RPM under 5A load
const float POT_MOVE_TOL  = 25.0;   // ADC delta (~2.5%) to return to live readings

// State Variables
bool estopLatched       = false;
bool fanState           = false;
bool useResetRef        = false;
bool pendingRefSnapshot = false;
float refSnapTemp = 0, refSnapCurr = 0, refSnapVib = 0, refSnapSpd = 0;

int  aiStatus     = 0;              // 0=Normal, 1=Overload, 2=Overheat, 3=Mech Fault
unsigned long lastSendMs = 0;
const unsigned long SEND_INTERVAL_MS = 500;

void setup() {
  Serial.begin(9600);

  pinMode(PIN_ESTOP_BTN, INPUT_PULLUP);
  pinMode(PIN_MOTOR_PWM, OUTPUT);
  pinMode(PIN_FAN_RELAY, OUTPUT);
  pinMode(PIN_MOTOR_RELAY, OUTPUT);
  pinMode(PIN_ALARM, OUTPUT);
  pinMode(PIN_OK_LED, OUTPUT);

  digitalWrite(PIN_FAN_RELAY, LOW);
  digitalWrite(PIN_MOTOR_RELAY, HIGH);
  digitalWrite(PIN_ALARM, LOW);
  digitalWrite(PIN_OK_LED, HIGH);

  lcd.begin(16, 2);
  lcd.clear();
  lcd.setCursor(0, 0);
  lcd.print("Motor PdM Ready");
  lcd.setCursor(0, 1);
  lcd.print("Init Sensors...");
  delay(800);
  lcd.clear();
}

void handleSerialCommands() {
  while (Serial.available() > 0) {
    char cmd = Serial.read();
    if (cmd == 'E' || cmd == 'e') {
      estopLatched = true;
      useResetRef = false;
      pendingRefSnapshot = false;
    } else if (cmd == 'R' || cmd == 'r') {
      // Allow reset only if local E-stop button is released
      if (digitalRead(PIN_ESTOP_BTN) == HIGH) {
        estopLatched = false;
        aiStatus = 0;
        fanState = false;
        useResetRef = true;
        pendingRefSnapshot = true;
      }
    } else if (cmd == 'W' || cmd == 'w') {
      // Wait briefly for single digit '0'..'3'
      unsigned long t0 = millis();
      while (!Serial.available() && (millis() - t0 < 20)) {}
      if (Serial.available()) {
        char st = Serial.read();
        if (st >= '0' && st <= '3') {
          aiStatus = st - '0';
        }
      }
    }
  }
}

const char* statusText(int code) {
  if (estopLatched) return "ESTOP!! ";
  if (useResetRef)  return "REF OK  ";
  switch (code) {
    case 1: return "OVERLOAD";
    case 2: return "OVERHEAT";
    case 3: return "MECH FLT";
    default: return "NORMAL  ";
  }
}

void loop() {
  // 1. Check incoming commands from Python / LabVIEW / Firebase
  handleSerialCommands();

  // 2. Check hardware E-STOP button (active LOW)
  if (digitalRead(PIN_ESTOP_BTN) == LOW) {
    estopLatched = true;
    useResetRef = false;
    pendingRefSnapshot = false;
  }

  // 3. Read Sensors (averaged for stability)
  long sumTemp = 0, sumCurr = 0, sumVib = 0, sumSpd = 0;
  for (int i = 0; i < 8; i++) {
    sumTemp += analogRead(PIN_LM35);
    sumCurr += analogRead(PIN_CURRENT_POT);
    sumVib  += analogRead(PIN_VIB_POT);
    sumSpd  += analogRead(PIN_SPEED_POT);
  }
  float adcTemp = sumTemp / 8.0;
  float adcCurr = sumCurr / 8.0;
  float adcVib  = sumVib  / 8.0;
  float adcSpd  = sumSpd  / 8.0;

  // Capture sensor positions right when RESET was pressed
  if (pendingRefSnapshot) {
    refSnapTemp = adcTemp;
    refSnapCurr = adcCurr;
    refSnapVib  = adcVib;
    refSnapSpd  = adcSpd;
    pendingRefSnapshot = false;
  }

  // Auto-exit reference override if user adjusts any knob / temperature in Proteus
  if (useResetRef) {
    bool moved = (abs(adcTemp - refSnapTemp) > POT_MOVE_TOL) ||
                 (abs(adcCurr - refSnapCurr) > POT_MOVE_TOL) ||
                 (abs(adcVib  - refSnapVib)  > POT_MOVE_TOL) ||
                 (abs(adcSpd  - refSnapSpd)  > POT_MOVE_TOL);
    if (moved) {
      useResetRef = false;
    }
  }

  // Convert ADC to physical units (or apply safe reference values)
  float tempC, currentA, vibMmS;
  int pwmDuty;
  if (useResetRef) {
    tempC    = REF_TEMP_C;
    currentA = REF_CURR_A;
    vibMmS   = REF_VIB_MMS;
    pwmDuty  = REF_PWM_DUTY;
  } else {
    // LM35: 10 mV/C with 5V reference -> (adc * 5.0 / 1023.0) * 100.0
    tempC    = (adcTemp * 500.0) / 1023.0;
    currentA = (adcCurr * 20.0)  / 1023.0;   // 0 - 20 A
    vibMmS   = (adcVib  * 10.0)  / 1023.0;   // 0 - 10 mm/s RMS
    pwmDuty  = (int)((adcSpd * 255.0) / 1023.0);
  }

  // Realistic RPM model: proportional to PWM, drops slightly under high load
  float rpm = 0.0;
  if (!estopLatched) {
    float loadDroop = (currentA / 20.0) * 260.0;
    rpm = (pwmDuty / 255.0) * 1800.0 - loadDroop;
    if (rpm < 0.0) rpm = 0.0;
  }

  // 4. Local Cooling Fan Control with Hysteresis
  if (tempC >= TEMP_FAN_ON || aiStatus == 2) {
    fanState = true;
  } else if (tempC <= TEMP_FAN_OFF && aiStatus != 2) {
    fanState = false;
  }

  // 5. Local Fail-Safe Trip Check
  bool criticalFault = (tempC >= TEMP_CRITICAL) ||
                       (currentA >= CURR_CRITICAL) ||
                       (vibMmS >= VIB_CRITICAL);

  if (estopLatched) {
    digitalWrite(PIN_MOTOR_RELAY, LOW);
    analogWrite(PIN_MOTOR_PWM, 0);
    digitalWrite(PIN_ALARM, HIGH);
    digitalWrite(PIN_OK_LED, LOW);
    digitalWrite(PIN_FAN_RELAY, fanState ? HIGH : LOW);
  } else if (criticalFault) {
    // Immediate safety warning & cut motor if severe
    digitalWrite(PIN_MOTOR_RELAY, LOW);
    analogWrite(PIN_MOTOR_PWM, 0);
    digitalWrite(PIN_ALARM, HIGH);
    digitalWrite(PIN_OK_LED, LOW);
    digitalWrite(PIN_FAN_RELAY, HIGH);
    fanState = true;
  } else {
    digitalWrite(PIN_MOTOR_RELAY, HIGH);
    analogWrite(PIN_MOTOR_PWM, pwmDuty);
    digitalWrite(PIN_FAN_RELAY, fanState ? HIGH : LOW);
    bool warning = (aiStatus != 0);
    digitalWrite(PIN_ALARM, warning ? HIGH : LOW);
    digitalWrite(PIN_OK_LED, warning ? LOW : HIGH);
  }

  // 6. Send CSV telemetry & refresh LCD every 500 ms
  unsigned long now = millis();
  if (now - lastSendMs >= SEND_INTERVAL_MS) {
    lastSendMs = now;

    // Serial CSV: T,I,V,RPM,FAN,ESTOP
    Serial.print(tempC, 1);    Serial.print(',');
    Serial.print(currentA, 1); Serial.print(',');
    Serial.print(vibMmS, 1);   Serial.print(',');
    Serial.print((int)rpm);    Serial.print(',');
    Serial.print(fanState ? 1 : 0); Serial.print(',');
    Serial.println((estopLatched || criticalFault) ? 1 : 0);

    // LCD Row 0: Temperature & Current
    lcd.setCursor(0, 0);
    lcd.print("T:");
    lcd.print(tempC, 1);
    lcd.print("C I:");
    lcd.print(currentA, 1);
    lcd.print("A  ");

    // LCD Row 1: Vibration & AI Status
    lcd.setCursor(0, 1);
    lcd.print("V:");
    lcd.print(vibMmS, 1);
    lcd.print(" ");
    lcd.print(statusText(aiStatus));
  }
}
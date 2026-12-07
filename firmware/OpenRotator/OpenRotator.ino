/*
  Open Rotator Controller - firmware
  ---------------------------------------------------------------------------
  Az/El satellite antenna rotator controller for an ESP32 DevKit
  (ESP32-WROOM-32), two NEMA 17 steppers on STEP/DIR drivers (TMC2209) and
  two AS5600 magnetic encoders on the OUTPUT axes.

  Links (all active at the same time):
    USB serial, 9600 baud ........ Yaesu GS-232 subset
    Bluetooth Classic SPP ........ Yaesu GS-232 subset (Windows COM port)
    TCP port 4533, WiFi/Ethernet . Hamlib rotctld text protocol
  Lines starting with '$' are setup/diagnostic commands on every link.

  Build: Arduino IDE 2.x, "esp32 by Espressif" core 3.x, board "ESP32 Dev
  Module", Partition Scheme "Minimal SPIFFS (1.9MB APP with OTA/190KB SPIFFS)"
  (arduino-cli: esp32:esp32:esp32:PartitionScheme=min_spiffs).
  No third-party libraries.

  1.2.1 (2026-12-06)
   - $ENC: what each AS5600 says for itself, whatever enc_check is, for placing
     the magnets: the raw angle, the status byte (20 = magnet detected,
     10 = too weak, 08 = too strong; a good one reads 20), the gain the chip
     had to use (0 to 128 on 3.3 V: about the middle is right, 128 means the
     field is too weak, 0 too strong) and the field's magnitude. One line:
       ENC AZ raw=123.40 st=20 agc=61 mag=1830 EL raw=...
     An encoder that does not answer on its bus reads raw=ERR.
   - Firmware update over Bluetooth: the pieces are 256 bytes there (1024 on
     the other links; "OK FW chunk=n" says which). The Bluetooth library keeps
     512 incoming bytes and drops the rest, so with 1.2.0 a 1024-byte piece
     never arrived whole and the update gave up ("nothing arrived").

  1.2.0 (2026-12-05)
   - Bluetooth and WiFi are back in the build. Ethernet stays out (no W5500
     is fitted, and the build with all three went silent on the wired board).
     If the two radios together are too much: $WIFI OFF or $BT OFF, then $REBOOT.
   - On WiFi the controller also answers to its name, e.g. rotator-c4fc.local
     (mDNS), so it can be found on a router's network without knowing the
     address the router gave it. $NET shows whether it has joined and its address.
     A router name with spaces goes in double quotes: $WIFI STA "my network" password.
   - Firmware update over any link: "$FW size md5", then the program image in
     1024-byte pieces, each answered with OK and the count so far. It works the
     same on USB, Bluetooth and the TCP port. The motors are released first,
     the image is checked against its MD5, and only then does the controller
     restart into it; a failed or interrupted update leaves the running
     firmware in place. It needs the partition scheme with two program slots
     (see Build), so the first load of this version has to be over USB.
     NOTE: anyone who can reach the TCP port can update the firmware, as they
     can already turn the antenna: change the WiFi password from the default.
   - enc_check can now name one axis: 0 = ignore both encoders, 1 = use both
     (normal), 2 = azimuth only, 3 = elevation only. For a rotator with one
     axis finished: the other axis has no encoder faults and runs on its
     step count. As with 0, any value but 1 means the calibration is not
     remembered over a power-up.

  1.1.1 (2026-11-27)
   - Azimuth travel (az_min / az_max) may now be less than a full turn, for
     bench work and half-built mechanics. A target outside the travel goes to
     the nearest end instead of being driven to regardless.
   - A jog before calibration is limited to the width of the travel
     (it was a fixed 720 degrees on both axes).
   - New setting enc_check (default 1). Set to 0 for bench work with no
     encoders or no magnets fitted: the encoders are ignored, so there are no
     encoder or stall faults and no corrections from them. Position is then
     only the step count, calibration just declares where the antenna is, and
     it must be done again after every power-up. Changing the setting clears
     the calibration.
   - Encoder fault timing: one failed read no longer latches the fault at
     once (an unsigned subtraction went negative); it now takes a second of
     continuous failure, as intended. A missing magnet still counts as a
     failure for as long as it is missing.
*/
#include <Arduino.h>
#include <Wire.h>
#include <SPI.h>
#include <WiFi.h>
#include <ETH.h>
#include <Preferences.h>
#include <BluetoothSerial.h>
#include <Update.h>
#include <ESPmDNS.h>

#define FW_NAME    "OpenRotator"
#define FW_VERSION "1.2.1"

// ---------------------------------------------------------------- features
// 2026-11-26: all three off for first light on the simplified build. Bringing up
// Bluetooth Classic, a WiFi AP and the W5500 together is heavy on heap and on the
// 3V3 rail, and ETH.begin() ran even with no W5500 fitted.
// 2026-12-05: Bluetooth and WiFi back on, at the user's word, now that the rotator
// turns on the USB link. Ethernet stays off.
#define USE_BLUETOOTH 1   // set 0 to leave Bluetooth out of the build
#define USE_WIFI      1   // set 0 to leave WiFi out of the build
#define USE_ETHERNET  0   // set 0 if no W5500 module will ever be fitted

// -------------------------------------------------------------------- pins
#define PIN_AZ_STEP  25
#define PIN_AZ_DIR   26
#define PIN_EL_STEP  27
#define PIN_EL_DIR   14
#define PIN_DRV_EN   13   // both drivers, LOW = enabled (10k pull-up to 3V3)
#define PIN_AZ_SDA   21   // AS5600 azimuth   (I2C bus 0)
#define PIN_AZ_SCL   22
#define PIN_EL_SDA   32   // AS5600 elevation (I2C bus 1)
#define PIN_EL_SCL   33
#define PIN_ETH_SCK  18   // W5500 (optional)
#define PIN_ETH_MISO 19
#define PIN_ETH_MOSI 23
#define PIN_ETH_CS    5
#define PIN_ETH_INT   4
#define PIN_ETH_RST  16
#define PIN_BATT     34   // battery / (100k + 22k) divider, ADC input only
#define PIN_LED       2   // on-board LED

#define BATT_DIVIDER  ((100.0f + 22.0f) / 22.0f)
#define AS5600_ADDR   0x36
#define ROTCTLD_PORT  4533
#define TICK_HZ       20000u      // step-generator interrupt rate
#define MAX_TCP       3
#define FW_CHUNK      1024u       // firmware update: bytes per piece
#define FW_CHUNK_BT   256u        // ... over Bluetooth, whose receive queue holds 512 bytes and drops the rest
#define FW_TIMEOUT_MS 10000u      // firmware update: give up after this long with nothing arriving

// How azimuth targets are planned (see planAz)
#define REPLAN_IDLE_MS    10000u  // no target for this long => next one is a new slew
#define REPLAN_JUMP_DEG   45.0f   // a jump this big ...
#define REPLAN_JUMP_EL    45.0f   // ... below this elevation is also a new slew
#define STALL_MS          400u
#define RESYNC_DEG        1.5f
#define RESYNC_MS         500u
#define CHECKPOINT_DEG    20.0f

// ---------------------------------------------------------------- settings
// Every setting is stored in flash and can be changed with "$SET name value".
// For the pairs, the azimuth entry is first and elevation second.
enum {
  P_AZ_SPD, P_EL_SPD,      // motor steps per degree of antenna movement
  P_AZ_MDIR, P_EL_MDIR,    // motor direction, +1 or -1
  P_AZ_EDIR, P_EL_EDIR,    // encoder direction, +1 or -1
  P_AZ_ZERO, P_EL_ZERO,    // encoder reading at north / level (set by calibration)
  P_AZ_VMAX, P_EL_VMAX,    // top speed, degrees per second
  P_AZ_MIN, P_AZ_MAX,      // azimuth travel, degrees (unwrapped)
  P_EL_MIN, P_EL_MAX,      // elevation travel, degrees
  P_ACCEL,                 // degrees per second squared
  P_JOG_V,                 // jog speed, degrees per second
  P_STALL_DEG,             // encoder-vs-steps error that counts as a stall
  P_TIMEOUT_S,             // stop if no command arrives for this long
  P_BATT_MIN,              // volts; below this motion is inhibited (0 = no check)
  P_CAL,                   // bit0 azimuth calibrated, bit1 elevation calibrated
  P_ENC_CHECK,             // 1 = use both encoders (normal); 0 = ignore both; 2 = azimuth only; 3 = elevation only
  P_COUNT
};
struct Param { const char *name; float def; float val; };
static Param P[P_COUNT] = {
  // steps per degree = 200 steps x 8 microsteps x gear ratio / 360.
  // v0.1 printed parts: azimuth 72:12 = 6:1, elevation 60:12 = 5:1.
  {"az_spd", 26.6667f, 0}, {"el_spd", 22.2222f, 0},
  {"az_mdir", 1, 0},       {"el_mdir", 1, 0},
  {"az_edir", 1, 0},       {"el_edir", 1, 0},
  {"az_zero", 0, 0},       {"el_zero", 0, 0},
  {"az_vmax", 30, 0},      {"el_vmax", 15, 0},
  {"az_min", -180, 0},     {"az_max", 540, 0},
  {"el_min", 0, 0},        {"el_max", 90, 0},
  {"accel", 60, 0},
  {"jog_v", 6, 0},
  {"stall_deg", 4, 0},
  {"timeout_s", 5, 0},
  {"batt_min", 10.0f, 0},
  {"cal", 0, 0},
  {"enc_check", 1, 0},
};

// ------------------------------------------------------------------- state
enum { AZ = 0, EL = 1 };
enum Fault { F_NONE, F_STALL_AZ, F_STALL_EL, F_ENC_AZ, F_ENC_EL };
static const char *const FAULT_NAME[] = {"NONE", "STALL_AZ", "STALL_EL", "ENC_AZ", "ENC_EL"};

struct Axis {
  uint8_t stepPin, dirPin;
  volatile int32_t pos;     // motor steps from north / level
  volatile int32_t rate;    // signed steps per second, read by the interrupt
  uint32_t phase;           // interrupt only
  int32_t  tgt;             // target, steps
  float    v;               // present speed, steps per second
  float    vmaxNow;         // speed limit of the present move, steps per second
  int8_t   dirOut;          // direction now on the DIR pin
  float    encDeg;          // last encoder angle, zero offset applied
  bool     encOk;
  uint32_t encBadMs;        // when the encoder first failed to read
  uint32_t errMs;           // when encoder and steps first disagreed (0 = agree)
};
static Axis ax[2];

static Preferences prefs;
static hw_timer_t *stepTimer = nullptr;
static Fault    fault = F_NONE;
static bool     inhibit = false;      // battery too low / no motor power
static bool     motorsOff = false;    // drivers released by $MOTORS OFF
static bool     timedOut = false;
static float    battV = 0;
static uint32_t lowBattMs = 0;
static uint32_t lastCmdMs = 0, lastTargetMs = 0;
static float    azCheckpoint = 0;
static uint8_t  cfgWifi = 1;          // 0 off, 1 access point, 2 join a network
static uint8_t  cfgBt = 1;
static uint8_t  cfgEth = 1;           // 0 off, 1 fixed 169.254.45.33, 2 DHCP
static char     cfgSsid[33] = "", cfgPass[65] = "";
static char     devName[20];
static bool     netUp = false, staFallbackDone = false;

static TwoWire *const encBus[2] = {&Wire, &Wire1};
static WiFiServer server(ROTCTLD_PORT);
static WiFiClient tcpClient[MAX_TCP];
#if USE_BLUETOOTH
static BluetoothSerial SerialBT;
#endif

enum Proto { PROTO_GS232, PROTO_ROTCTLD };
struct Channel { Stream *io; Proto proto; char buf[128]; uint8_t len; bool closeReq; };   // $WIFI STA can be long
static Channel chUsb, chBt, chTcp[MAX_TCP];

// ----------------------------------------------------------------- helpers
static float wrap360(float d) { d = fmodf(d, 360.0f); if (d < 0) d += 360.0f; return d; }
static float wrap180(float d) { return wrap360(d + 180.0f) - 180.0f; }
static float spd(int i)       { return P[P_AZ_SPD + i].val; }
static float posDeg(int i)    { return (float)ax[i].pos / spd(i); }
static float tgtDeg(int i)    { return (float)ax[i].tgt / spd(i); }
static bool  axisMoving(int i){ return ax[i].rate != 0 || ax[i].tgt != ax[i].pos; }
static bool  anyMoving()      { return axisMoving(AZ) || axisMoving(EL); }
static bool  calibrated()     { return ((int)P[P_CAL].val & 3) == 3; }
static bool  encChecked()     { return P[P_ENC_CHECK].val != 0; }   // at least one encoder is used
static bool  encAll()         { return (int)P[P_ENC_CHECK].val == 1; }
static bool  encOn(int i)     { int m = (int)P[P_ENC_CHECK].val; return m == 1 || m == 2 + i; }

static void saveParam(int i) { prefs.putFloat(P[i].name, P[i].val); }
static void loadParams() {
  for (int i = 0; i < P_COUNT; i++) P[i].val = prefs.getFloat(P[i].name, P[i].def);
  for (int i = 0; i < 2; i++) {            // guard against nonsense in flash
    if (spd(i) < 1.0f) P[P_AZ_SPD + i].val = P[P_AZ_SPD + i].def;
    if (P[P_AZ_MDIR + i].val >= 0) P[P_AZ_MDIR + i].val = 1; else P[P_AZ_MDIR + i].val = -1;
    if (P[P_AZ_EDIR + i].val >= 0) P[P_AZ_EDIR + i].val = 1; else P[P_AZ_EDIR + i].val = -1;
  }
  if (!(P[P_AZ_MAX].val > P[P_AZ_MIN].val)) { P[P_AZ_MIN].val = -180; P[P_AZ_MAX].val = 540; }
  if (!(P[P_EL_MAX].val > P[P_EL_MIN].val)) { P[P_EL_MIN].val = 0; P[P_EL_MAX].val = 90; }
  if (P[P_ACCEL].val < 1.0f) P[P_ACCEL].val = P[P_ACCEL].def;
  {
    int m = (int)lroundf(P[P_ENC_CHECK].val);
    P[P_ENC_CHECK].val = (float)((m >= 0 && m <= 3) ? m : 1);
  }
}

// ---------------------------------------------------- step pulse generator
// Runs 20 000 times a second. Each axis adds its speed to an accumulator and
// emits one step every time the accumulator overflows.
void ARDUINO_ISR_ATTR onStepTick() {
  digitalWrite(ax[AZ].stepPin, LOW);
  digitalWrite(ax[EL].stepPin, LOW);
  for (int i = 0; i < 2; i++) {
    Axis &a = ax[i];
    int32_t r = a.rate;
    if (r == 0) continue;
    a.phase += (uint32_t)(r > 0 ? r : -r);
    if (a.phase >= TICK_HZ) {
      a.phase -= TICK_HZ;
      digitalWrite(a.stepPin, HIGH);
      a.pos = a.pos + (r > 0 ? 1 : -1);
    }
  }
}

static void setRate(int i, int32_t r) {
  Axis &a = ax[i];
  if (r >  (int32_t)(TICK_HZ / 2)) r =  (int32_t)(TICK_HZ / 2);
  if (r < -(int32_t)(TICK_HZ / 2)) r = -(int32_t)(TICK_HZ / 2);
  int8_t d = r > 0 ? 1 : (r < 0 ? -1 : 0);
  if (d != 0 && d != a.dirOut) {
    // Change direction with the step output idle; the new speed is applied
    // on the next control pass, which gives the driver its DIR set-up time.
    a.rate = 0;
    digitalWrite(a.dirPin, (d * P[P_AZ_MDIR + i].val > 0) ? HIGH : LOW);
    a.dirOut = d;
    return;
  }
  a.rate = r;
}

static void hardStop(int i) {
  Axis &a = ax[i];
  a.rate = 0; a.v = 0; a.tgt = a.pos;
}

// Decelerate to a stop from the present speed.
static void softStop(int i) {
  Axis &a = ax[i];
  float acc = 0.8f * P[P_ACCEL].val * spd(i);
  float dist = a.v * a.v / (2.0f * acc);
  a.tgt = a.pos + (int32_t)lroundf(a.v >= 0 ? dist : -dist);
}
static void stopAll() { softStop(AZ); softStop(EL); }

static void raiseFault(Fault f) {
  if (fault != F_NONE) return;
  fault = f;
  hardStop(AZ); hardStop(EL);
}

// Trapezoidal speed profile toward the target, called every few ms.
static void controlAxis(int i, float dt) {
  Axis &a = ax[i];
  float acc = P[P_ACCEL].val * spd(i);
  int32_t err = a.tgt - a.pos;
  float vdes = 0;
  if (err != 0) {
    float vs = sqrtf(2.0f * 0.8f * acc * fabsf((float)err));
    if (vs > a.vmaxNow) vs = a.vmaxNow;
    vdes = err > 0 ? vs : -vs;
  }
  float dv = acc * dt, d = vdes - a.v;
  if (d > dv) d = dv;
  if (d < -dv) d = -dv;
  a.v += d;
  if (err == 0 && fabsf(a.v) <= sqrtf(4.0f * acc)) a.v = 0;   // close enough: stop dead
  setRate(i, (int32_t)lroundf(a.v));
}

// ---------------------------------------------------------------- encoders
static bool as5600Read(TwoWire &w, uint8_t reg, uint8_t n, uint16_t &out) {
  w.beginTransmission(AS5600_ADDR);
  w.write(reg);
  if (w.endTransmission(false) != 0) return false;
  if (w.requestFrom((int)AS5600_ADDR, (int)n) != n) return false;
  uint16_t v = 0;
  for (uint8_t k = 0; k < n; k++) v = (uint16_t)((v << 8) | (uint8_t)w.read());
  out = v;
  return true;
}

// Raw encoder angle in degrees with the direction setting applied (no zero).
static bool encRawDeg(int i, float &deg) {
  uint16_t raw;
  if (!as5600Read(*encBus[i], 0x0C, 2, raw)) return false;
  deg = P[P_AZ_EDIR + i].val * (float)(raw & 0x0FFF) * (360.0f / 4096.0f);
  return true;
}

static bool encRead(int i) {
  Axis &a = ax[i];
  float raw;
  uint16_t st = 0;
  bool ok = encRawDeg(i, raw);
  static uint8_t statusDiv[2] = {0, 0};
  static bool magnetOk[2] = {true, true};
  if (ok && ++statusDiv[i] >= 25) {          // twice a second: is the magnet there?
    statusDiv[i] = 0;
    magnetOk[i] = as5600Read(*encBus[i], 0x0B, 1, st) && (st & 0x20);
  }
  ok = ok && magnetOk[i];                    // no magnet: the angle is noise until it is back
  if (!ok) {
    if (a.encOk) { a.encOk = false; a.encBadMs = millis(); }
    return false;
  }
  a.encOk = true;
  float d = wrap360(raw - P[P_AZ_ZERO + i].val);
  a.encDeg = (i == EL) ? wrap180(d) : d;
  return true;
}

// Encoder angle minus the angle the step count says we are at.
static float encError(int i) {
  if (i == AZ) return wrap180(ax[AZ].encDeg - wrap360(posDeg(AZ)));
  return wrap180(ax[EL].encDeg - posDeg(EL));
}

static void encoderTask(uint32_t now) {
  if (!encChecked()) { ax[AZ].errMs = 0; ax[EL].errMs = 0; return; }   // bench: encoders ignored
  for (int i = 0; i < 2; i++) {
    Axis &a = ax[i];
    if (!encOn(i)) { a.errMs = 0; continue; }   // this axis runs on its step count
    if (!encRead(i)) {
      // encBadMs is taken after `now`, so the difference can be -1: compare signed.
      if ((int32_t)(now - a.encBadMs) > 1000) raiseFault(i == AZ ? F_ENC_AZ : F_ENC_EL);
      continue;
    }
    float e = encError(i);
    bool moving = axisMoving(i);
    float limit = moving ? P[P_STALL_DEG].val : RESYNC_DEG;
    if (fabsf(e) <= limit) { a.errMs = 0; continue; }
    if (a.errMs == 0) { a.errMs = now ? now : 1; continue; }
    if (moving) {
      // The motor is being stepped but the antenna is not following.
      if (now - a.errMs > STALL_MS) {
        raiseFault(i == AZ ? F_STALL_AZ : F_STALL_EL);
        a.pos = a.pos + (int32_t)lroundf(e * spd(i));   // report where the antenna really is
        a.tgt = a.pos;
        a.errMs = 0;
      }
    } else if (now - a.errMs > RESYNC_MS || motorsOff) {
      // Stopped and the antenna is not where the step count says (pushed by
      // hand, or the motors are released): believe the encoder.
      a.pos = a.pos + (int32_t)lroundf(e * spd(i));
      a.tgt = a.pos;
      a.errMs = 0;
    }
  }
}

// Remember roughly where azimuth is, so that after a power cycle we know
// which turn of the cable wrap we are on.
static void checkpointTask() {
  float u = posDeg(AZ);
  bool slow = fabsf(ax[AZ].v) < 0.25f * P[P_AZ_VMAX].val * spd(AZ);
  if (slow && fabsf(u - azCheckpoint) > CHECKPOINT_DEG) {
    azCheckpoint = u;
    prefs.putFloat("az_chk", u);
  }
}

static void syncFromEncoders() {
  if (!encChecked()) return;                 // bench: the step count is all there is
  for (int i = 0; i < 2; i++) {
    if (!encOn(i)) continue;
    bool ok = false;
    for (int tries = 0; tries < 20 && !ok; tries++) { ok = encRead(i); if (!ok) delay(20); }
    if (!ok) { ax[i].encBadMs = millis(); continue; }   // encoderTask raises the fault
    float deg = ax[i].encDeg;
    if (i == AZ) {
      float best = deg, bestErr = 1e9f;
      for (int k = -2; k <= 2; k++) {
        float c = deg + 360.0f * k;
        if (c < P[P_AZ_MIN].val - 10 || c > P[P_AZ_MAX].val + 10) continue;
        float e = fabsf(c - azCheckpoint);
        if (e < bestErr) { bestErr = e; best = c; }
      }
      deg = best;
    }
    ax[i].pos = (int32_t)lroundf(deg * spd(i));
    ax[i].tgt = ax[i].pos;
    ax[i].v = 0; ax[i].rate = 0; ax[i].errMs = 0;
  }
}

// ------------------------------------------------------------ motion setup
enum { GO_OK = 0, GO_BADARG, GO_NOTCAL, GO_FAULT, GO_INHIBIT, GO_MOTORSOFF };
static const char *const GO_TEXT[] = {"OK", "bad value", "not calibrated - run $NORTH and $LEVEL",
                                      "fault latched - see $STAT, then $CLEAR",
                                      "no motor power / battery low", "motors are off - $MOTORS ON"};
static int motionBlocked() {
  if (fault != F_NONE) return GO_FAULT;
  if (inhibit) return GO_INHIBIT;
  if (motorsOff) return GO_MOTORSOFF;
  return GO_OK;
}

// Choose which of az-360 / az / az+360 to drive to.
//  * While tracking, take the one nearest the present target: the antenna
//    follows a satellite straight through north instead of spinning 360.
//  * At the start of a new slew, take the one nearest mid-travel: every pass
//    starts on the centre turn with at least 180 degrees free either way,
//    which also unwinds the cable from the previous pass.
static float planAz(float azCmd, float elCmd, uint32_t now) {
  float base = wrap360(azCmd);
  float ref = tgtDeg(AZ);
  float lo = P[P_AZ_MIN].val, hi = P[P_AZ_MAX].val;
  bool fresh = (now - lastTargetMs > REPLAN_IDLE_MS) ||
               (fabsf(wrap180(base - ref)) > REPLAN_JUMP_DEG && elCmd < REPLAN_JUMP_EL);
  float want = fresh ? 0.5f * (lo + hi) : ref;
  float best = base, bestErr = 1e9f;
  bool found = false;
  for (int k = -2; k <= 2; k++) {
    float c = base + 360.0f * k;
    if (c < lo || c > hi) continue;
    float e = fabsf(c - want);
    if (e < bestErr) { bestErr = e; best = c; found = true; }
  }
  if (!found) {
    // The bearing is outside the travel on every turn (the travel is less than a
    // full circle): go to whichever end of the travel is nearest to it.
    for (int k = -2; k <= 2; k++) {
      float c = base + 360.0f * k;
      float cl = c < lo ? lo : (c > hi ? hi : c);
      float e = fabsf(c - cl);
      if (e < bestErr) { bestErr = e; best = cl; }
    }
  }
  return best;
}

static int goTo(bool setAz, float azCmd, bool setEl, float elCmd) {
  int b = motionBlocked();
  if (b) return b;
  if (!calibrated()) return GO_NOTCAL;
  if ((setAz && !(azCmd >= -360.0f && azCmd <= 720.0f)) ||
      (setEl && !(elCmd >= -90.0f && elCmd <= 180.0f))) return GO_BADARG;
  uint32_t now = millis();
  if (setEl) {
    if (elCmd < P[P_EL_MIN].val) elCmd = P[P_EL_MIN].val;      // soft limits
    if (elCmd > P[P_EL_MAX].val) elCmd = P[P_EL_MAX].val;
    ax[EL].vmaxNow = P[P_EL_VMAX].val * spd(EL);
    ax[EL].tgt = (int32_t)lroundf(elCmd * spd(EL));
  }
  if (setAz) {
    float az = planAz(azCmd, setEl ? elCmd : tgtDeg(EL), now);
    ax[AZ].vmaxNow = P[P_AZ_VMAX].val * spd(AZ);
    ax[AZ].tgt = (int32_t)lroundf(az * spd(AZ));
  }
  lastTargetMs = now;
  timedOut = false;
  return GO_OK;
}

// Slow manual move until stopped, a soft limit, or the command timeout.
static int jog(int i, int dir) {
  int b = motionBlocked();
  if (b) return b;
  Axis &a = ax[i];
  a.vmaxNow = P[P_JOG_V].val * spd(i);
  bool cal = ((int)P[P_CAL].val >> i) & 1;
  if (cal) {
    float lim = (i == AZ) ? (dir > 0 ? P[P_AZ_MAX].val : P[P_AZ_MIN].val)
                          : (dir > 0 ? P[P_EL_MAX].val : P[P_EL_MIN].val);
    a.tgt = (int32_t)lroundf(lim * spd(i));
  } else {
    // Not calibrated, so the limits cannot be placed: go no further than their width.
    float width = (i == AZ) ? P[P_AZ_MAX].val - P[P_AZ_MIN].val : P[P_EL_MAX].val - P[P_EL_MIN].val;
    a.tgt = a.pos + dir * (int32_t)lroundf(width * spd(i));
  }
  timedOut = false;
  return GO_OK;
}

// ------------------------------------------------------------------- links
static void out(Channel &ch, const char *s) { ch.io->print(s); }

static void startRadios() {
  uint64_t mac = ESP.getEfuseMac();
  snprintf(devName, sizeof devName, "Rotator-%02X%02X",
           (unsigned)((mac >> 32) & 0xFF), (unsigned)((mac >> 40) & 0xFF));
#if USE_ETHERNET
  if (cfgEth) {
    SPI.begin(PIN_ETH_SCK, PIN_ETH_MISO, PIN_ETH_MOSI);
    if (ETH.begin(ETH_PHY_W5500, 1, PIN_ETH_CS, PIN_ETH_INT, PIN_ETH_RST, SPI)) {
      // 169.254.x.x is what Windows gives itself on a cable with no DHCP
      // server, so a laptop plugged straight in can reach us with no setup.
      if (cfgEth == 1) ETH.config(IPAddress(169, 254, 45, 33), IPAddress(0, 0, 0, 0), IPAddress(255, 255, 0, 0));
      netUp = true;
    }
  }
#endif
#if USE_WIFI
  if (cfgWifi == 2 && cfgSsid[0]) {
    WiFi.mode(WIFI_STA);
    WiFi.begin(cfgSsid, cfgPass);
    netUp = true;
  } else if (cfgWifi) {
    WiFi.mode(WIFI_AP);
    WiFi.softAP(devName, strlen(cfgPass) >= 8 ? cfgPass : "12345678");
    netUp = true;
  }
#endif
  if (netUp) { server.begin(); server.setNoDelay(true); }
#if USE_WIFI
  // "rotator-xxxx.local": found by name on a router's network, whatever address it was given
  if (netUp && MDNS.begin(devName)) MDNS.addService("rotctld", "tcp", ROTCTLD_PORT);
#endif
#if USE_BLUETOOTH
  if (cfgBt) SerialBT.begin(devName);
#endif
}

static void printNet(Channel &ch) {
  char b[160];
#if USE_WIFI
  snprintf(b, sizeof b, "WIFI mode=%d ap=%s ip=%s sta_ip=%s joined=%d ssid=%s\r\n", cfgWifi, devName,
           WiFi.softAPIP().toString().c_str(), WiFi.localIP().toString().c_str(),
           (int)(WiFi.status() == WL_CONNECTED), cfgSsid);
  out(ch, b);
#endif
#if USE_ETHERNET
  snprintf(b, sizeof b, "ETH mode=%d link=%d ip=%s\r\n", cfgEth, (int)ETH.linkUp(),
           ETH.localIP().toString().c_str());
  out(ch, b);
#endif
  snprintf(b, sizeof b, "BT %s name=%s  rotctld port %d\r\n", cfgBt ? "on" : "off", devName, ROTCTLD_PORT);
  out(ch, b);
}

// --------------------------------------------------------- firmware update
// "$FW size md5": take a new program image over the link the command came in on.
// The sender waits for each OK before sending the next piece, so nothing depends
// on the link's own buffering. Blocks until done; the motors are released first.
static void firmwareUpdate(Channel &ch, char *arg) {
  char b[96];
  static uint8_t buf[FW_CHUNK];
  char *md5 = arg ? strchr(arg, ' ') : nullptr;
  if (md5) { *md5++ = 0; while (*md5 == ' ') md5++; }
  uint32_t size = arg ? strtoul(arg, nullptr, 10) : 0;
  if (!md5 || strlen(md5) != 32 || size < 100000u) { out(ch, "ERR usage: $FW size md5\r\n"); return; }
  hardStop(AZ); hardStop(EL);
  motorsOff = true;
  digitalWrite(PIN_DRV_EN, HIGH);
  if (!Update.begin(size)) {
    snprintf(b, sizeof b, "ERR cannot start: %s\r\n", Update.errorString());
    out(ch, b);
    return;
  }
  Update.setMD5(md5);
  uint32_t chunk = FW_CHUNK;
#if USE_BLUETOOTH
  if (&ch == &chBt) chunk = FW_CHUNK_BT;
#endif
  snprintf(b, sizeof b, "OK FW chunk=%u\r\n", (unsigned)chunk);
  out(ch, b);
  uint32_t got = 0;
  while (got < size) {
    uint32_t want = size - got < chunk ? size - got : chunk, have = 0, t0 = millis();
    while (have < want) {
      int n = ch.io->available();
      if (n > 0) {
        if ((uint32_t)n > want - have) n = (int)(want - have);
        int r = (int)ch.io->readBytes(buf + have, n);
        // a line feed left over from the command line is not part of the image (which starts 0xE9)
        if (got == 0 && have == 0 && r > 0 && buf[0] == '\n') { r--; memmove(buf, buf + 1, r); }
        if (r > 0) { have += (uint32_t)r; t0 = millis(); }
      } else if (millis() - t0 > FW_TIMEOUT_MS) {
        Update.abort();
        out(ch, "ERR nothing arrived - update abandoned\r\n");
        return;
      } else delay(1);
    }
    bool image = got != 0 || buf[0] == 0xE9;
    if (!image || Update.write(buf, want) != want) {
      snprintf(b, sizeof b, "ERR %s - update abandoned\r\n", image ? Update.errorString() : "not a program image");
      Update.abort();
      out(ch, b);
      return;
    }
    got += want;
    digitalWrite(PIN_LED, (got / 1024u) & 1);
    snprintf(b, sizeof b, "OK %u\r\n", (unsigned)got);
    out(ch, b);
  }
  if (!Update.end(true)) {
    snprintf(b, sizeof b, "ERR %s - update abandoned\r\n", Update.errorString());
    out(ch, b);
    return;
  }
  out(ch, "OK FW done - rebooting\r\n");
  ch.io->flush();
  delay(800);
  ESP.restart();
}

// ---------------------------------------------------------- '$' commands
static void printStat(Channel &ch) {
  char b[260];
  const char *state = fault != F_NONE ? "FAULT" : inhibit ? "NOPOWER" : motorsOff ? "MOTORSOFF"
                    : anyMoving() ? "MOVING" : timedOut ? "TIMEOUT" : "IDLE";
  snprintf(b, sizeof b,
           "STATE=%s FAULT=%s CAL=%d AZ=%.1f AZU=%.1f EL=%.1f TAZ=%.1f TEL=%.1f "
           "ENCAZ=%.1f ENCEL=%.1f BATT=%.1fV VER=%s\r\n",
           state, FAULT_NAME[fault], (int)P[P_CAL].val, wrap360(posDeg(AZ)), posDeg(AZ), posDeg(EL),
           tgtDeg(AZ), tgtDeg(EL), ax[AZ].encDeg, ax[EL].encDeg, battV, FW_VERSION);
  out(ch, b);
}

// "This is where the antenna is pointing now": store the encoder zero.
static bool calibrateAxis(int i, float here) {
  if (axisMoving(i)) return false;
  float raw = 0;
  bool enc = encOn(i);
  if (enc && !encRawDeg(i, raw)) return false;
  if (i == AZ) here = wrap360(here);
  if (enc) {                                 // bench (no encoders): only the step count is set
    P[P_AZ_ZERO + i].val = wrap360(raw - here);
    saveParam(P_AZ_ZERO + i);
  }
  P[P_CAL].val = (float)((int)P[P_CAL].val | (1 << i));
  saveParam(P_CAL);
  ax[i].pos = (int32_t)lroundf(here * spd(i));
  ax[i].tgt = ax[i].pos;
  ax[i].errMs = 0;
  if (enc) encRead(i);
  if (i == AZ) { azCheckpoint = here; prefs.putFloat("az_chk", here); }
  return true;
}

static void handleExt(Channel &ch, char *line) {
  char b[120];
  char *arg = strchr(line, ' ');
  char *eq = strchr(line, '=');
  if (arg) { *arg++ = 0; while (*arg == ' ') arg++; }
  for (char *p = line; *p && p != eq; p++) *p = (char)toupper((unsigned char)*p);

  if (!strcmp(line, "$STAT")) { printStat(ch); return; }
  if (!strcmp(line, "$VER"))  { out(ch, FW_NAME " " FW_VERSION "\r\n"); return; }
  if (!strcmp(line, "$NET"))  { printNet(ch); return; }
  if (!strcmp(line, "$HELP")) {
    out(ch, "$STAT $VER $NET $ENC $GET $SET name value $DEFAULTS $NORTH $AZ=deg $LEVEL $EL=deg\r\n"
            "$MOTORS ON|OFF $CLEAR $WIFI OFF|AP [pass]|STA ssid pass $BT ON|OFF\r\n"
            "$ETH OFF|STATIC|DHCP $REBOOT $FW size md5   GS-232: C C2 B Waaa eee Maaa S A E R L U D\r\n");
    return;
  }
  if (!strcmp(line, "$ENC")) {
    // Straight from the chips, with no zero, no direction and no magnet rule applied.
    int n = snprintf(b, sizeof b, "ENC");
    for (int i = 0; i < 2; i++) {
      uint16_t raw = 0, st = 0, agc = 0, mag = 0;
      TwoWire &w = *encBus[i];
      bool ok = as5600Read(w, 0x0C, 2, raw) && as5600Read(w, 0x0B, 1, st) &&
                as5600Read(w, 0x1A, 1, agc) && as5600Read(w, 0x1B, 2, mag);
      if (ok) n += snprintf(b + n, sizeof b - n, " %s raw=%.2f st=%02X agc=%u mag=%u", i == AZ ? "AZ" : "EL",
                            (double)((raw & 0x0FFF) * (360.0f / 4096.0f)), (unsigned)(st & 0x38),
                            (unsigned)agc, (unsigned)(mag & 0x0FFF));
      else n += snprintf(b + n, sizeof b - n, " %s raw=ERR", i == AZ ? "AZ" : "EL");
    }
    snprintf(b + n, sizeof b - n, "\r\n");
    out(ch, b);
    return;
  }
  if (!strcmp(line, "$GET")) {
    for (int i = 0; i < P_COUNT; i++) {
      snprintf(b, sizeof b, "%s=%g\r\n", P[i].name, (double)P[i].val);
      out(ch, b);
    }
    return;
  }
  if (!strcmp(line, "$SET") && arg) {
    char *val = strchr(arg, ' ');
    if (val) {
      *val++ = 0;
      for (int i = 0; i < P_COUNT; i++) {
        if (strcmp(arg, P[i].name)) continue;
        if (anyMoving()) { out(ch, "ERR stop first\r\n"); return; }
        P[i].val = strtof(val, nullptr);
        saveParam(i);
        if (i == P_ENC_CHECK) {            // with or without encoders: the old calibration means nothing now
          P[P_CAL].val = 0;
          saveParam(P_CAL);
        }
        loadParams();                      // re-apply the sanity checks
        if (!encAll()) P[P_CAL].val = 0;
        // A changed scale or direction makes the step count meaningless.
        hardStop(AZ); hardStop(EL);
        ax[AZ].dirOut = 0; ax[EL].dirOut = 0;
        syncFromEncoders();
        snprintf(b, sizeof b, "OK %s=%g\r\n", P[i].name, (double)P[i].val);
        out(ch, b);
        return;
      }
    }
    out(ch, "ERR usage: $SET name value ($GET lists names)\r\n");
    return;
  }
  if (!strcmp(line, "$DEFAULTS")) { prefs.clear(); out(ch, "OK rebooting\r\n"); delay(200); ESP.restart(); return; }
  if (!strcmp(line, "$REBOOT"))   { out(ch, "OK rebooting\r\n"); delay(200); ESP.restart(); return; }
  if (!strcmp(line, "$FW")) { firmwareUpdate(ch, arg); return; }
  if (!strcmp(line, "$CLEAR")) {
    fault = F_NONE;
    ax[AZ].encBadMs = ax[EL].encBadMs = millis();
    ax[AZ].encOk = ax[EL].encOk = true;
    syncFromEncoders();
    out(ch, "OK\r\n");
    return;
  }
  if (!strcmp(line, "$MOTORS") && arg) {
    bool on = !strcasecmp(arg, "ON");
    if (!on && strcasecmp(arg, "OFF")) { out(ch, "ERR usage: $MOTORS ON|OFF\r\n"); return; }
    hardStop(AZ); hardStop(EL);
    motorsOff = !on;
    digitalWrite(PIN_DRV_EN, motorsOff ? HIGH : LOW);
    out(ch, "OK\r\n");
    return;
  }
  if (!strcmp(line, "$NORTH") || !strcmp(line, "$LEVEL") || (eq && (!strncmp(line, "$AZ=", 4) || !strncmp(line, "$EL=", 4)))) {
    int i = (line[1] == 'N' || line[1] == 'A') ? AZ : EL;
    float here = eq ? strtof(eq + 1, nullptr) : 0.0f;
    if (!(here >= -360.0f && here <= 360.0f)) { out(ch, "ERR bad value\r\n"); return; }
    if (calibrateAxis(i, here)) { snprintf(b, sizeof b, "OK %s=%.1f\r\n", i == AZ ? "AZ" : "EL", (double)here); out(ch, b); }
    else out(ch, "ERR axis moving or encoder not answering\r\n");
    return;
  }
  if (!strcmp(line, "$WIFI") && arg) {
    char *a2 = strchr(arg, ' ');
    if (a2) { *a2++ = 0; while (*a2 == ' ') a2++; }
    if (!strcasecmp(arg, "OFF")) cfgWifi = 0;
    else if (!strcasecmp(arg, "AP")) {
      if (a2 && strlen(a2) < 8) { out(ch, "ERR password needs 8+ characters\r\n"); return; }
      cfgWifi = 1;
      if (a2) { strlcpy(cfgPass, a2, sizeof cfgPass); prefs.putString("pass", cfgPass); }
    } else if (!strcasecmp(arg, "STA") && a2) {
      char *pw;
      if (*a2 == '"') {                      // "name with spaces" password
        a2++;
        pw = strchr(a2, '"');
        if (!pw) { out(ch, "ERR usage: $WIFI OFF | AP [password] | STA ssid password\r\n"); return; }
        *pw++ = 0;
        while (*pw == ' ') pw++;
        if (!*pw) pw = nullptr;
      } else {
        pw = strchr(a2, ' ');
        if (pw) *pw++ = 0;
      }
      cfgWifi = 2;
      strlcpy(cfgSsid, a2, sizeof cfgSsid);
      strlcpy(cfgPass, pw ? pw : "", sizeof cfgPass);
      prefs.putString("ssid", cfgSsid);
      prefs.putString("pass", cfgPass);
    } else { out(ch, "ERR usage: $WIFI OFF | AP [password] | STA ssid password\r\n"); return; }
    prefs.putUChar("wifi", cfgWifi);
    out(ch, "OK - $REBOOT to apply\r\n");
    return;
  }
  if (!strcmp(line, "$BT") && arg) {
    cfgBt = !strcasecmp(arg, "ON");
    prefs.putUChar("bt", cfgBt);
    out(ch, "OK - $REBOOT to apply\r\n");
    return;
  }
  if (!strcmp(line, "$ETH") && arg) {
    if (!strcasecmp(arg, "OFF")) cfgEth = 0;
    else if (!strcasecmp(arg, "STATIC")) cfgEth = 1;
    else if (!strcasecmp(arg, "DHCP")) cfgEth = 2;
    else { out(ch, "ERR usage: $ETH OFF|STATIC|DHCP\r\n"); return; }
    prefs.putUChar("eth", cfgEth);
    out(ch, "OK - $REBOOT to apply\r\n");
    return;
  }
  out(ch, "ERR unknown - try $HELP\r\n");
}

// ---------------------------------------------------- Yaesu GS-232 subset
static int gsDeg(float d, int maxv) {
  int v = (int)lroundf(d);
  if (v < 0) v = 0;
  if (v > maxv) v = maxv;
  return v;
}

static void handleGs232(Channel &ch, char *line) {
  char b[40];
  for (char *p = line; *p; p++) *p = (char)toupper((unsigned char)*p);
  int az = (int)lroundf(wrap360(posDeg(AZ))) % 360;
  int el = gsDeg(posDeg(EL), 180);
  int rc = GO_OK;
  if (!strcmp(line, "C2"))     { snprintf(b, sizeof b, "AZ=%03d EL=%03d\r\n", az, el); out(ch, b); return; }
  else if (!strcmp(line, "C")) { snprintf(b, sizeof b, "AZ=%03d\r\n", az); out(ch, b); return; }
  else if (!strcmp(line, "B")) { snprintf(b, sizeof b, "EL=%03d\r\n", el); out(ch, b); return; }
  else if (line[0] == 'W') {
    int a, e;
    rc = (sscanf(line + 1, "%d %d", &a, &e) == 2 && a >= 0 && a <= 450 && e >= 0 && e <= 180)
           ? goTo(true, (float)a, true, (float)e) : GO_BADARG;
  } else if (line[0] == 'M') {
    int a;
    rc = (sscanf(line + 1, "%d", &a) == 1 && a >= 0 && a <= 450) ? goTo(true, (float)a, false, 0) : GO_BADARG;
  }
  else if (!strcmp(line, "S")) stopAll();
  else if (!strcmp(line, "A")) softStop(AZ);
  else if (!strcmp(line, "E")) softStop(EL);
  else if (!strcmp(line, "R")) rc = jog(AZ, +1);
  else if (!strcmp(line, "L")) rc = jog(AZ, -1);
  else if (!strcmp(line, "U")) rc = jog(EL, +1);
  else if (!strcmp(line, "D")) rc = jog(EL, -1);
  else rc = GO_BADARG;
  if (rc != GO_OK) out(ch, "?>\r\n");      // what a GS-232 answers to a command it rejects
}

// ------------------------------------------------- Hamlib rotctld subset
static void handleRotctld(Channel &ch, char *line) {
  char b[48];
  if (!strcmp(line, "p") || !strcmp(line, "\\get_pos")) {
    snprintf(b, sizeof b, "%.2f\n%.2f\n", (double)wrap360(posDeg(AZ)), (double)posDeg(EL));
    out(ch, b);
    return;
  }
  const char *args = nullptr;
  if (line[0] == 'P' && (line[1] == ' ' || line[1] == 0)) args = line + 1;
  else if (!strncmp(line, "\\set_pos", 8)) args = line + 8;
  if (args) {
    char *e1, *e2;
    float a = strtof(args, &e1);
    float e = strtof(e1, &e2);
    int rc = (e1 == args || e2 == e1) ? GO_BADARG : goTo(true, a, true, e);
    out(ch, rc == GO_OK ? "RPRT 0\n" : rc == GO_BADARG ? "RPRT -1\n" : "RPRT -9\n");
    return;
  }
  if (!strcmp(line, "S") || !strcmp(line, "\\stop")) { stopAll(); out(ch, "RPRT 0\n"); return; }
  if (!strcmp(line, "_") || !strcmp(line, "\\get_info")) { out(ch, FW_NAME " " FW_VERSION "\n"); return; }
  if (!strcmp(line, "q") || !strcmp(line, "Q")) { ch.closeReq = true; return; }
  out(ch, "RPRT -1\n");
}

static void handleLine(Channel &ch, char *line) {
  while (*line == ' ') line++;
  size_t n = strlen(line);
  while (n && line[n - 1] == ' ') line[--n] = 0;
  if (!n) return;
  lastCmdMs = millis();
  if (line[0] == '$') handleExt(ch, line);
  else if (ch.proto == PROTO_GS232) handleGs232(ch, line);
  else handleRotctld(ch, line);
}

static void pollChannel(Channel &ch) {
  int budget = 128;
  while (budget-- > 0 && ch.io->available() > 0) {
    int c = ch.io->read();
    if (c < 0) break;
    if (c == '\r' || c == '\n') {
      ch.buf[ch.len] = 0;
      if (ch.len) handleLine(ch, ch.buf);
      ch.len = 0;
    } else if (c >= 32 && c < 127) {
      if (ch.len < sizeof(ch.buf) - 1) ch.buf[ch.len++] = (char)c;
    }
  }
}

static void networkTask(uint32_t now) {
  if (!netUp) return;
#if USE_WIFI
  // Asked to join a network that is not there: fall back to our own access
  // point so the rotator is never unreachable in the field.
  if (cfgWifi == 2 && !staFallbackDone && now > 15000 && WiFi.status() != WL_CONNECTED) {
    staFallbackDone = true;
    WiFi.mode(WIFI_AP);
    WiFi.softAP(devName, strlen(cfgPass) >= 8 ? cfgPass : "12345678");
  }
#endif
  WiFiClient nc = server.accept();
  if (nc) {
    int slot = -1;
    for (int i = 0; i < MAX_TCP; i++) if (!tcpClient[i].connected()) { slot = i; break; }
    if (slot < 0) nc.stop();
    else {
      tcpClient[slot].stop();
      tcpClient[slot] = nc;
      tcpClient[slot].setNoDelay(true);
      chTcp[slot].len = 0;
      chTcp[slot].closeReq = false;
    }
  }
  for (int i = 0; i < MAX_TCP; i++) {
    if (!tcpClient[i].connected()) continue;
    pollChannel(chTcp[i]);
    if (chTcp[i].closeReq) { tcpClient[i].stop(); chTcp[i].closeReq = false; }
  }
}

// ----------------------------------------------------------------- battery
static void batteryTask(uint32_t now) {
  float v = analogReadMilliVolts(PIN_BATT) * 0.001f * BATT_DIVIDER;
  battV = (battV == 0) ? v : battV + 0.2f * (v - battV);
  float minV = P[P_BATT_MIN].val;
  if (minV <= 0) { inhibit = false; return; }
  if (battV < minV) {
    if (lowBattMs == 0) lowBattMs = now ? now : 1;
    if (!inhibit && now - lowBattMs > 3000) { inhibit = true; hardStop(AZ); hardStop(EL); }
  } else if (battV > minV + 0.3f) {
    lowBattMs = 0;
    if (inhibit) { inhibit = false; syncFromEncoders(); }
  }
}

// -------------------------------------------------------------------- main
void setup() {
  pinMode(PIN_DRV_EN, OUTPUT);
  digitalWrite(PIN_DRV_EN, HIGH);            // motors off until we know where we are
  ax[AZ].stepPin = PIN_AZ_STEP; ax[AZ].dirPin = PIN_AZ_DIR;
  ax[EL].stepPin = PIN_EL_STEP; ax[EL].dirPin = PIN_EL_DIR;
  for (int i = 0; i < 2; i++) {
    pinMode(ax[i].stepPin, OUTPUT); digitalWrite(ax[i].stepPin, LOW);
    pinMode(ax[i].dirPin, OUTPUT);  digitalWrite(ax[i].dirPin, LOW);
    ax[i].dirOut = 0; ax[i].rate = 0; ax[i].v = 0; ax[i].phase = 0;
    ax[i].encOk = true; ax[i].errMs = 0;
  }
  pinMode(PIN_LED, OUTPUT);
  Serial.begin(9600);

  prefs.begin("rotator", false);
  loadParams();
  if (!encAll()) P[P_CAL].val = 0;           // an axis without its encoder: nothing remembers where it is
  azCheckpoint = prefs.getFloat("az_chk", 0.0f);
  cfgWifi = prefs.getUChar("wifi", 1);
  cfgBt   = prefs.getUChar("bt", 1);
  cfgEth  = prefs.getUChar("eth", 1);
  prefs.getString("ssid", cfgSsid, sizeof cfgSsid);
  prefs.getString("pass", cfgPass, sizeof cfgPass);

  Wire.begin(PIN_AZ_SDA, PIN_AZ_SCL, 100000);
  Wire1.begin(PIN_EL_SDA, PIN_EL_SCL, 100000);
  Wire.setTimeOut(10);
  Wire1.setTimeOut(10);
  syncFromEncoders();                        // absolute encoders: no homing move

  chUsb.io = &Serial; chUsb.proto = PROTO_GS232; chUsb.len = 0; chUsb.closeReq = false;
#if USE_BLUETOOTH
  chBt.io = &SerialBT; chBt.proto = PROTO_GS232; chBt.len = 0; chBt.closeReq = false;
#endif
  for (int i = 0; i < MAX_TCP; i++) {
    chTcp[i].io = &tcpClient[i]; chTcp[i].proto = PROTO_ROTCTLD; chTcp[i].len = 0; chTcp[i].closeReq = false;
  }
  startRadios();

  stepTimer = timerBegin(1000000);           // 1 MHz timer base
  timerAttachInterrupt(stepTimer, &onStepTick);
  timerAlarm(stepTimer, 1000000 / TICK_HZ, true, 0);

  motorsOff = false;
  digitalWrite(PIN_DRV_EN, LOW);
  lastCmdMs = millis();
  lastTargetMs = lastCmdMs - REPLAN_IDLE_MS - 1;   // first target counts as a new slew
}

void loop() {
  static uint32_t tCtl = 0, tEnc = 0, tSlow = 0;
  uint32_t nowUs = micros(), now = millis();

  if (nowUs - tCtl >= 5000) {                // motion profile, 200 times a second
    float dt = (nowUs - tCtl) * 1e-6f;
    if (dt > 0.02f) dt = 0.02f;
    tCtl = nowUs;
    if (fault == F_NONE && !inhibit && !motorsOff) { controlAxis(AZ, dt); controlAxis(EL, dt); }
  }
  if (now - tEnc >= 20) { tEnc = now; encoderTask(now); }
  if (now - tSlow >= 500) {
    tSlow = now;
    batteryTask(now);
    checkpointTask();
  }

  // Command timeout: the PC polls twice a second, so silence means the link
  // or the program has gone. Stop rather than run on unsupervised.
  if (anyMoving() && now - lastCmdMs > (uint32_t)(P[P_TIMEOUT_S].val * 1000.0f)) {
    stopAll();
    timedOut = true;
    lastCmdMs = now;
  }

  pollChannel(chUsb);
#if USE_BLUETOOTH
  if (cfgBt) pollChannel(chBt);
#endif
  networkTask(now);

  // LED: on = ready, slow blink = moving, fast blink = fault or no motor power
  bool bad = fault != F_NONE || inhibit;
  digitalWrite(PIN_LED, bad ? ((now / 100) & 1) : anyMoving() ? ((now / 500) & 1) : HIGH);
}

/*
  Open Rotator Controller - firmware 2.x, for the V2 CARRIER BOARD (rev C)
  ---------------------------------------------------------------------------
  Az/El satellite antenna rotator controller for an ESP32-WROOM-32 dev board,
  two NEMA 17 steppers on TMC2209 STEP/DIR drivers (1/8 step, set on the board)
  and two MT6701 magnetic encoders on the OUTPUT axes, with a GPS receiver, an
  IMU for the magnetic heading of the base, a battery monitor and one RGB LED.

  THIS IS NOT THE FIRMWARE FOR THE V1 BUILD (AS5600 encoders, no carrier
  board): that is firmware/OpenRotator/OpenRotator.ino, versions 1.x. The two
  must not be swapped: the pins and the encoders differ. The first number of
  the version says which board a firmware is for.

  2.0.0 (2026-12-06) WAS WRITTEN BEFORE THE BOARD EXISTED. It compiles; not one
  line of it has run on hardware. firmware/OpenRotatorV2/BENCH_TEST.md is the
  list to work through when the board arrives, and says what is unproven.

  Links (all active at the same time), as in 1.x:
    USB serial, 9600 baud ........ Yaesu GS-232 subset
    Bluetooth Classic SPP ........ Yaesu GS-232 subset (Windows COM port)
    TCP port 4533, WiFi .......... Hamlib rotctld text protocol
  and new:
    TCP port 4534, WiFi .......... telemetry: one JSON line a second, and
                                   JSON commands for the settings
  Lines starting with '$' are setup/diagnostic commands on the first three.
  NOTHING IS EVER SENT ON THE GS-232 OR ROTCTLD LINKS THAT WAS NOT ASKED FOR.
  The same telemetry line can be asked for on any of them with $TLM (that is
  how a program on USB or Bluetooth gets it: port 4534 only exists on WiFi).

  Build: arduino-cli or Arduino IDE 2.x, "esp32 by Espressif" core 3.x (3.3.13
  was used), board "ESP32 Dev Module", Partition Scheme "Minimal SPIFFS (1.9MB
  APP with OTA/190KB SPIFFS)":
      arduino-cli compile --fqbn esp32:esp32:esp32:PartitionScheme=min_spiffs firmware/OpenRotatorV2
  Nothing has to be installed besides the core. The one outside library, the
  SparkFun BNO08x library 1.0.6 (MIT; it contains CEVA / Hillcrest's SH-2
  driver, Apache 2.0), is kept in src/bno08x with one line changed: its
  "I2C address found" print to the USB serial port is taken out.

  What each part is read with, and why:
    MT6701 encoders ... a few lines here (two registers). No library.
    INA226 ............ a few lines here (TI data sheet SBOS547). No library.
    GPS (ATGM336H) .... an NMEA reader here (GGA and RMC, any talker). No library.
    WS2812B LED ....... rgbLedWrite() of the ESP32 core (RMT peripheral: it does
                        not switch interrupts off, so the step pulses are untouched).
    BNO080 / BNO085 ... the SparkFun library above: SH-2 is too large to write
                        afresh. Its begin() takes the address, the TwoWire bus,
                        and the INT and RST pins.
  Second I2C bus: the elevation MT6701 and the INA226 are on Wire1 and are read
  by the code in this file, which names the bus in every call. The IMU is on
  bus 0 (Wire) and its library is handed that bus.

  How it is put together (this is what differs most from 1.x inside):
    - step pulses: a 20 kHz timer interrupt, as before;
    - motionTask: the speed profile and the command timeout, every 5 ms, in a
      task of its own above the main loop, so nothing the main loop waits for
      (a slow link, a flash write, an I2C bus that has hung) can leave a motor
      running unsupervised;
    - loop(): the links, the commands, the encoders, the battery rules;
    - sensorTask (other core): GPS, IMU, battery monitor and the LED. A sensor
      that is missing or stops answering is flagged and tried again every few
      seconds; nothing waits for it.

  Sensors are all optional. With an encoder missing that axis runs on its step
  count: jog always works, and a go-to works once the position has been
  declared ($NORTH / $AZ=deg, $LEVEL / $EL=deg). It goes back to the encoder
  when the encoder answers again. A STALL (the encoder says the antenna is not
  following the motor) still latches and stops everything until $CLEAR.

  Commands beyond 1.x:
    $TLM ........ the telemetry line (JSON), once
    $SCAN ....... every address that answers on both I2C buses, then the live
                  reading of every sensor (refused while moving)
    $ENC $GPS $IMU $BATT ... one sensor's live reading, for testing one at a time
    $LED rrggbb | AUTO ..... show a colour (hex) to test the LED; AUTO gives it back
  Gone: $ETH (no Ethernet on this board).

  Telemetry line (keys are fixed; a sensor that is not answering has "ok":0 and
  its other values are the last ones seen or zero):
    {"t":"tlm","fw":"2.0.0","name":"Rotator-XXXX","up":seconds,
     "state":"IDLE","cal":3,"az":0.0,"azu":0.0,"el":0.0,"taz":0.0,"tel":0.0,
     "enc":{"az":"ok|missing|off","el":"...","azd":0.0,"eld":0.0},
     "gps":{"ok":1,"fix":1,"sats":9,"lat":0.000000,"lon":0.000000,"alt":0.0,
            "hdop":0.9,"utc":"2026-12-06T21:03:05.123Z","pps":1,"age":0.4},
     "imu":{"ok":1,"hdg":0.0,"roll":0.0,"pitch":0.0,"acc":3,"accdeg":2.0},
     "batt":{"ok":1,"v":15.82,"a":-0.41,"w":-6.5,"soc":78,"chg":0,"low":0,"cut":0},
     "clients":1,"faults":["imu"],"warn":["batt_low"]}
  "hdg" is the MAGNETIC heading (tilt compensated by the IMU), never true north:
  the program on the computer applies the declination. "a" is positive while
  charging once batt_sign is right. "utc" is the time at the moment the line
  was made, counted on from the last GPS second ("pps":1 when that second was
  marked by the 1PPS edge).
  Commands on port 4534, one JSON object a line:
    {"get":"settings"}  {"get":"tlm"}  {"set":{"batt_warn":13.4,"led_bright":20}}
    {"cmd":"clear"}     {"cmd":"reboot"}
  each answered with one line: {"t":"settings",...} or {"t":"ack","ok":1} or
  {"t":"ack","ok":0,"err":"why"}.
*/
#include <Arduino.h>
#include <Wire.h>
#include <WiFi.h>
#include <Preferences.h>
#include <BluetoothSerial.h>
#include <Update.h>
#include <ESPmDNS.h>
#include <lwip/sockets.h>
#include "src/bno08x/SparkFun_BNO08x_Arduino_Library.h"

#define FW_NAME    "OpenRotator"
#define FW_VERSION "2.0.0"

// ---------------------------------------------------------------- features
#define USE_BLUETOOTH 1   // set 0 to leave Bluetooth out of the build
#define USE_WIFI      1   // set 0 to leave WiFi out of the build

// -------------------------------------------------------------------- pins
#define PIN_AZ_STEP  25
#define PIN_AZ_DIR   26
#define PIN_EL_STEP  27
#define PIN_EL_DIR   14
#define PIN_DRV_EN   13   // both drivers, LOW = enabled (10k pull-up on the board)
#define PIN_AZ_SDA   21   // I2C bus 0: azimuth MT6701 (0x06) and the IMU (0x4A or 0x4B)
#define PIN_AZ_SCL   22
#define PIN_EL_SDA   32   // I2C bus 1: elevation MT6701 (0x06) and the INA226 (0x40)
#define PIN_EL_SCL   33
#define PIN_GPS_RX   16   // UART2 receive, from the GPS's TX
#define PIN_GPS_TX   17   // UART2 transmit, to the GPS's RX
#define PIN_GPS_PPS   4   // one pulse a second from the GPS
#define PIN_IMU_INT  35   // input only: the IMU pulls it low when it has something to say
#define PIN_IMU_RST  23
#define PIN_LED       5   // one WS2812B
// On the header and unused: 18, 19, 15, 34. GPIO 2 (the dev board's own LED) is left alone.

#define MT6701_ADDR   0x06        // in I2C's reserved range: a scan has to start below 0x08 to see it
#define MT6701_ANGLE  0x03        // 0x03 = angle bits 13..6, 0x04 bits 7..2 = angle bits 5..0
#define INA226_ADDR   0x40
#define ROTCTLD_PORT  4533
#define TLM_PORT      4534
#define TICK_HZ       20000u      // step-generator interrupt rate
#define MAX_TCP       3
#define MAX_TLM       2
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
#define ENC_LOST_MS       1000    // an encoder silent for this long is taken to be missing
#define ENC_BACK_READS    25      // ... and this many good reads running bring it back (half a second)
#define BATT_DELAY_MS     3000u   // a battery limit has to be crossed for this long before it counts
#define SENSOR_GONE_MS    5000u   // GPS: no good sentence for this long = missing
#define IMU_GONE_MS       2000u   // IMU: no report for this long = stopped answering

// ---------------------------------------------------------------- settings
// Every setting is stored in flash and can be changed with "$SET name value"
// or {"set":{...}} on the telemetry port. For the pairs, azimuth is first.
enum {
  P_AZ_SPD, P_EL_SPD,      // motor steps per degree of antenna movement
  P_AZ_MDIR, P_EL_MDIR,    // motor direction, +1 or -1
  P_AZ_EDIR, P_EL_EDIR,    // encoder direction, +1 or -1 (the MT6701 has no direction pin)
  P_AZ_ZERO, P_EL_ZERO,    // encoder reading at north / level (set by calibration)
  P_AZ_VMAX, P_EL_VMAX,    // top speed, degrees per second
  P_AZ_MIN, P_AZ_MAX,      // azimuth travel, degrees (unwrapped)
  P_EL_MIN, P_EL_MAX,      // elevation travel, degrees
  P_ACCEL,                 // degrees per second squared
  P_JOG_V,                 // jog speed, degrees per second
  P_STALL_DEG,             // encoder-vs-steps error that counts as a stall
  P_TIMEOUT_S,             // stop if no command arrives for this long
  P_CAL,                   // bit0: an azimuth zero is stored, bit1: an elevation zero is stored
  P_ENC_CHECK,             // 1 = use both encoders (normal); 0 = neither; 2 = azimuth only; 3 = elevation only
  P_MOTION_END,            // ---- the settings above change how the motors move; those below do not
  P_BATT_WARN = P_MOTION_END,  // volts: low battery warning below this
  P_BATT_CUT,              // volts: motors cut off below this (0 = never)
  P_BATT_HYST,             // volts above a limit before its state is given up again
  P_BATT_FULL, P_BATT_EMPTY,   // volts taken as 100 % and 0 % for the state-of-charge estimate
  P_BATT_SIGN,             // +1 or -1: which way the monitor's current reads as charging
  P_BATT_MOHM,             // pack resistance in milliohms, to steady the estimate under load (0 = not used)
  P_SHUNT_MOHM,            // the current shunt, milliohms
  P_HDG_OFF,               // degrees added to the IMU's heading (how the IMU sits on the base)
  P_HDG_DIR,               // +1 or -1: which way round the IMU's yaw counts
  P_GPS_BAUD,              // baud rate of the GPS
  P_LED_BRIGHT,            // 0 to 255
  P_LED_IDLE, P_LED_CLIENT, P_LED_LOW, P_LED_FAULT,   // colours, 0xRRGGBB written as a whole number
  P_COUNT
};
struct Param { const char *name; float def; float val; bool whole; };
static Param P[P_COUNT] = {
  // steps per degree = 200 steps x 8 microsteps x gear ratio / 360.
  // Azimuth starts at the figure MEASURED on the rotator on 2026-12-06 (28:1), at the
  // builder's word; elevation is 5:1.
  {"az_spd", 124.44f, 0, false}, {"el_spd", 22.2222f, 0, false},
  {"az_mdir", 1, 0, true},       {"el_mdir", 1, 0, true},
  {"az_edir", 1, 0, true},       {"el_edir", 1, 0, true},
  {"az_zero", 0, 0, false},      {"el_zero", 0, 0, false},
  {"az_vmax", 10, 0, false},     {"el_vmax", 15, 0, false},   // azimuth: 10 is what was tried at that gearing
  {"az_min", -180, 0, false},    {"az_max", 540, 0, false},
  {"el_min", 0, 0, false},       {"el_max", 90, 0, false},
  {"accel", 60, 0, false},
  {"jog_v", 6, 0, false},
  {"stall_deg", 4, 0, false},
  {"timeout_s", 5, 0, false},
  {"cal", 0, 0, true},
  {"enc_check", 1, 0, true},
  {"batt_warn", 13.6f, 0, false},
  {"batt_cut", 12.8f, 0, false},
  {"batt_hyst", 0.3f, 0, false},
  {"batt_full", 16.8f, 0, false}, {"batt_empty", 12.8f, 0, false},
  {"batt_sign", 1, 0, true},
  {"batt_mohm", 0, 0, false},
  {"shunt_mohm", 10, 0, false},
  {"hdg_off", 0, 0, false},
  {"hdg_dir", -1, 0, true},       // a compass counts clockwise, the IMU's yaw the other way
  {"gps_baud", 9600, 0, true},
  {"led_bright", 40, 0, true},
  {"led_idle", 0x00FF00, 0, true}, {"led_client", 0x0000FF, 0, true},
  {"led_low", 0xFF8000, 0, true},  {"led_fault", 0xFF0000, 0, true},
};

// ------------------------------------------------------------------- state
enum { AZ = 0, EL = 1 };
enum Fault { F_NONE, F_STALL_AZ, F_STALL_EL };
static const char *const FAULT_NAME[] = {"NONE", "STALL_AZ", "STALL_EL"};

struct Axis {
  uint8_t stepPin, dirPin;
  volatile int32_t pos;     // motor steps from north / level
  volatile int32_t rate;    // signed steps per second, read by the interrupt
  uint32_t phase;           // interrupt only
  volatile int32_t tgt;     // target, steps
  float    v;               // present speed, steps per second (motionTask only)
  float    vmaxNow;         // speed limit of the present move, steps per second
  int8_t   dirOut;          // direction now on the DIR pin
  float    encDeg;          // last encoder angle, zero offset applied
  bool     encOk;           // the last read worked
  volatile bool encUp;      // the encoder is answering and in use for this axis
  uint8_t  goodRun;         // good reads in a row while it is not up
  volatile bool known;      // the firmware knows where this axis is (encoder with a zero, or declared)
  uint32_t encBadMs;        // when the encoder first failed to read
  uint32_t errMs;           // when encoder and steps first disagreed (0 = agree)
};
static Axis ax[2];

struct GpsData {
  bool     fix;             // the last GGA said so
  uint8_t  quality, sats;
  double   lat, lon;
  float    alt, hdop;
  bool     timeOk;          // date and time have been read from a valid RMC
  bool     pps;             // ... and that second was marked by the 1PPS edge
  uint32_t epoch;           // seconds since 1970 at refMicros
  uint16_t epochMs;         // ... and the milliseconds part
  uint32_t refMicros;
  uint32_t lastSentenceMs, lastFixMs, lastTimeMs;
  uint32_t bytes, sentences, bad;
};
struct ImuData {
  bool     up;
  uint8_t  addr;
  float    hdg, roll, pitch, accDeg;
  uint8_t  acc;             // 0 unreliable .. 3 high, as the IMU reports it
  uint32_t lastMs, starts;
};
struct BattData {
  bool     up;
  float    v, a, w, soc;
  bool     charging;
  uint16_t mfg, die;
  int16_t  shuntRaw;
  uint32_t lastMs;
};
struct Sense { GpsData gps; ImuData imu; BattData batt; };
static Sense sense;                                   // written by sensorTask, copied out under senseMux
static portMUX_TYPE senseMux = portMUX_INITIALIZER_UNLOCKED;
static portMUX_TYPE posMux = portMUX_INITIALIZER_UNLOCKED;
static SemaphoreHandle_t mLock = nullptr;             // the motion state: motionTask against everything else

static Preferences prefs;
static hw_timer_t *stepTimer = nullptr;
static volatile Fault fault = F_NONE;
static volatile bool inhibit = false;      // battery below the cut-off
static volatile bool battLow = false;      // battery below the warning
static volatile bool motorsOff = false;    // drivers released by $MOTORS OFF
static volatile bool timedOut = false;
static uint32_t lowMs = 0, cutMs = 0;
static volatile uint32_t lastCmdMs = 0;
static uint32_t lastTargetMs = 0, lastUsbMs = 0;
static float    azCheckpoint = 0;
static uint8_t  cfgWifi = 1;          // 0 off, 1 access point, 2 join a network
static uint8_t  cfgBt = 1;
static char     cfgSsid[33] = "", cfgPass[65] = "";
static char     devName[20];
static bool     netUp = false, staFallbackDone = false;
static volatile bool haveClient = false;
static volatile int32_t ledOverride = -1;  // a colour to show instead of the state, -1 = none
static volatile bool gpsReopen = false;
static volatile uint32_t ppsMicros = 0, ppsCount = 0;
static volatile bool gpsUp = false;
static uint32_t ledShown = 0xFFFFFFFF;

static TwoWire *const encBus[2] = {&Wire, &Wire1};
static WiFiServer server(ROTCTLD_PORT);
static WiFiServer tlmServer(TLM_PORT);
static WiFiClient tcpClient[MAX_TCP];
static WiFiClient tlmClient[MAX_TLM];
#if USE_BLUETOOTH
static BluetoothSerial SerialBT;
#endif
static BNO08x imu;

enum Proto { PROTO_GS232, PROTO_ROTCTLD };
struct Channel { Stream *io; Proto proto; char buf[128]; uint8_t len; bool closeReq; };   // $WIFI STA can be long
static Channel chUsb, chBt, chTcp[MAX_TCP];
struct TlmChan { char buf[700]; uint16_t len; uint8_t misses; };   // room for every setting in one {"set":...}
static TlmChan tlmChan[MAX_TLM];
static char jsonBuf[1400];             // one line of JSON at a time, main loop only

// ----------------------------------------------------------------- helpers
static float wrap360(float d) { d = fmodf(d, 360.0f); if (d < 0) d += 360.0f; return d; }
static float wrap180(float d) { return wrap360(d + 180.0f) - 180.0f; }
static float spd(int i)       { return P[P_AZ_SPD + i].val; }
static float posDeg(int i)    { return (float)ax[i].pos / spd(i); }
static float tgtDeg(int i)    { return (float)ax[i].tgt / spd(i); }
static bool  axisMoving(int i){ return ax[i].rate != 0 || ax[i].tgt != ax[i].pos; }
static bool  anyMoving()      { return axisMoving(AZ) || axisMoving(EL); }
static bool  calBit(int i)    { return (((int)P[P_CAL].val) >> i) & 1; }
static bool  encOn(int i)     { int m = (int)P[P_ENC_CHECK].val; return m == 1 || m == 2 + i; }   // wanted by the setting
static bool  usesEnc(int i)   { return encOn(i) && ax[i].encUp; }                                 // ... and answering
static void  mTake()          { xSemaphoreTakeRecursive(mLock, portMAX_DELAY); }
static void  mGive()          { xSemaphoreGiveRecursive(mLock); }
static void  applyDrivers()   { digitalWrite(PIN_DRV_EN, (motorsOff || inhibit) ? HIGH : LOW); }

static void saveParam(int i) { prefs.putFloat(P[i].name, P[i].val); }
// Keep every setting inside what makes sense, whatever was stored or sent.
static void checkParams() {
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
  if (P[P_BATT_HYST].val < 0.05f) P[P_BATT_HYST].val = 0.05f;
  if (!(P[P_BATT_FULL].val > P[P_BATT_EMPTY].val + 0.5f)) {
    P[P_BATT_FULL].val = P[P_BATT_FULL].def; P[P_BATT_EMPTY].val = P[P_BATT_EMPTY].def;
  }
  P[P_BATT_SIGN].val = P[P_BATT_SIGN].val >= 0 ? 1 : -1;
  P[P_HDG_DIR].val = P[P_HDG_DIR].val >= 0 ? 1 : -1;
  if (P[P_SHUNT_MOHM].val < 0.1f) P[P_SHUNT_MOHM].val = P[P_SHUNT_MOHM].def;
  if (P[P_BATT_MOHM].val < 0) P[P_BATT_MOHM].val = 0;
  if (P[P_GPS_BAUD].val < 4800 || P[P_GPS_BAUD].val > 115200) P[P_GPS_BAUD].val = P[P_GPS_BAUD].def;
  if (P[P_LED_BRIGHT].val < 0) P[P_LED_BRIGHT].val = 0;
  if (P[P_LED_BRIGHT].val > 255) P[P_LED_BRIGHT].val = 255;
  for (int i = P_LED_IDLE; i <= P_LED_FAULT; i++)
    if (P[i].val < 0 || P[i].val > 16777215.0f) P[i].val = P[i].def;
}
static void loadParams() {
  for (int i = 0; i < P_COUNT; i++) P[i].val = prefs.getFloat(P[i].name, P[i].def);
  checkParams();
}

// "name=value" the way $GET, $SET and the JSON settings print it: a whole number in full
// (a colour would lose digits as 1.67117e+07), anything else to six figures.
static int printValue(char *b, size_t n, int i) {
  if (P[i].whole) return snprintf(b, n, "%ld", lroundf(P[i].val));
  return snprintf(b, n, "%g", (double)P[i].val);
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

void ARDUINO_ISR_ATTR onPps() {
  ppsMicros = micros();
  ppsCount = ppsCount + 1;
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

// The step count is also written by the interrupt: keep it out while we write.
static void setPos(int i, int32_t steps) {
  portENTER_CRITICAL(&posMux);
  ax[i].pos = steps;
  ax[i].tgt = steps;
  portEXIT_CRITICAL(&posMux);
}

static void hardStop(int i) {
  mTake();
  Axis &a = ax[i];
  a.rate = 0; a.v = 0;
  portENTER_CRITICAL(&posMux);
  a.tgt = a.pos;
  portEXIT_CRITICAL(&posMux);
  mGive();
}

// Decelerate to a stop from the present speed.
static void softStop(int i) {
  mTake();
  Axis &a = ax[i];
  float acc = 0.8f * P[P_ACCEL].val * spd(i);
  float dist = a.v * a.v / (2.0f * acc);
  a.tgt = a.pos + (int32_t)lroundf(a.v >= 0 ? dist : -dist);
  mGive();
}
static void stopAll() { softStop(AZ); softStop(EL); }

static void raiseFault(Fault f) {
  mTake();
  if (fault == F_NONE) {
    fault = f;
    hardStop(AZ); hardStop(EL);
  }
  mGive();
}

// Trapezoidal speed profile toward the target. motionTask only, with mLock held.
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

// The speed profile and the command timeout, 200 times a second, whatever the main loop
// is waiting for.
static void motionTask(void *) {
  TickType_t last = xTaskGetTickCount();
  uint32_t prev = micros();
  for (;;) {
    vTaskDelayUntil(&last, pdMS_TO_TICKS(5));
    uint32_t nowUs = micros();
    float dt = (nowUs - prev) * 1e-6f;
    if (dt > 0.02f) dt = 0.02f;
    prev = nowUs;
    mTake();
    if (fault == F_NONE && !inhibit && !motorsOff) { controlAxis(AZ, dt); controlAxis(EL, dt); }
    // Command timeout: the PC polls twice a second, so silence means the link
    // or the program has gone. Stop rather than run on unsupervised.
    uint32_t now = millis();
    if (anyMoving() && now - lastCmdMs > (uint32_t)(P[P_TIMEOUT_S].val * 1000.0f)) {
      stopAll();
      timedOut = true;
      lastCmdMs = now;
    }
    mGive();
  }
}

// ---------------------------------------------------------------- encoders
// MT6701 over I2C: two registers hold the 14-bit angle. Nothing else about the magnet can
// be read this way (its field-strength flags are only in the chip's other, SSI, interface),
// so "healthy" here means "answers": a chip with no magnet still answers, with noise.
static bool mt6701Raw(int i, uint16_t &raw14) {
  TwoWire &w = *encBus[i];
  w.beginTransmission(MT6701_ADDR);
  w.write(MT6701_ANGLE);
  if (w.endTransmission(false) != 0) return false;
  if (w.requestFrom((int)MT6701_ADDR, 2) != 2) return false;
  uint8_t hi = (uint8_t)w.read();
  uint8_t lo = (uint8_t)w.read();
  raw14 = (uint16_t)(((uint16_t)hi << 6) | (lo >> 2));
  return true;
}

// Raw encoder angle in degrees with the direction setting applied (no zero).
static bool encRawDeg(int i, float &deg) {
  uint16_t raw;
  if (!mt6701Raw(i, raw)) return false;
  deg = P[P_AZ_EDIR + i].val * (float)raw * (360.0f / 16384.0f);
  return true;
}

static bool encRead(int i) {
  Axis &a = ax[i];
  float raw;
  if (!encRawDeg(i, raw)) return false;
  float d = wrap360(raw - P[P_AZ_ZERO + i].val);
  a.encDeg = (i == EL) ? wrap180(d) : d;
  return true;
}

// Encoder angle minus the angle the step count says we are at.
static float encError(int i) {
  if (i == AZ) return wrap180(ax[AZ].encDeg - wrap360(posDeg(AZ)));
  return wrap180(ax[EL].encDeg - posDeg(EL));
}

static void shiftPos(int i, float deg) {
  mTake();
  portENTER_CRITICAL(&posMux);
  ax[i].pos = ax[i].pos + (int32_t)lroundf(deg * spd(i));
  ax[i].tgt = ax[i].pos;
  portEXIT_CRITICAL(&posMux);
  mGive();
}

// Which turn of the cable wrap an azimuth encoder angle belongs to: the one nearest `near`.
static float azOnTurn(float deg, float near) {
  float best = deg, bestErr = 1e9f;
  for (int k = -2; k <= 2; k++) {
    float c = deg + 360.0f * k;
    if (c < P[P_AZ_MIN].val - 10 || c > P[P_AZ_MAX].val + 10) continue;
    float e = fabsf(c - near);
    if (e < bestErr) { bestErr = e; best = c; }
  }
  return best;
}

// Take the encoder's word for where an axis is (ax[i].encDeg has just been read).
static void adoptEncoder(int i, float near) {
  float deg = ax[i].encDeg;
  if (i == AZ) deg = azOnTurn(deg, near);
  mTake();
  setPos(i, (int32_t)lroundf(deg * spd(i)));
  ax[i].v = 0; ax[i].rate = 0; ax[i].errMs = 0;
  mGive();
}

// An encoder that has come back on an axis whose place was declared by hand and never
// calibrated: make the encoder agree with the count (in memory only), so that it can
// watch for a stall without overruling the operator.
static void alignEncoder(int i) {
  float raw;
  if (!encRawDeg(i, raw)) return;
  P[P_AZ_ZERO + i].val = wrap360(raw - posDeg(i));
  encRead(i);
}

static void encoderTask(uint32_t now) {
  for (int i = 0; i < 2; i++) {
    Axis &a = ax[i];
    if (!encOn(i)) { a.errMs = 0; continue; }       // this axis runs on its step count by choice
    bool ok = encRead(i);
    if (!a.encUp) {
      // Missing: the axis runs on its step count meanwhile. Back after half a second of
      // good reads, and only with the axis at rest (a moving axis would look like a stall).
      if (!ok) { a.goodRun = 0; continue; }
      if (a.goodRun < 255) a.goodRun++;
      if (a.goodRun >= ENC_BACK_READS && !axisMoving(i)) {
        if (calBit(i)) { adoptEncoder(i, a.known ? posDeg(AZ) : azCheckpoint); a.known = true; }
        else alignEncoder(i);
        a.encOk = true; a.errMs = 0;
        a.encUp = true;
      }
      continue;
    }
    if (!ok) {
      if (a.encOk) { a.encOk = false; a.encBadMs = now; }
      // encBadMs can be taken after `now`, so the difference can be -1: compare signed.
      else if ((int32_t)(now - a.encBadMs) > ENC_LOST_MS) { a.encUp = false; a.goodRun = 0; a.errMs = 0; }
      continue;
    }
    a.encOk = true;
    float e = encError(i);
    bool moving = axisMoving(i);
    float limit = moving ? P[P_STALL_DEG].val : RESYNC_DEG;
    if (fabsf(e) <= limit) { a.errMs = 0; continue; }
    if (a.errMs == 0) { a.errMs = now ? now : 1; continue; }
    if (moving) {
      // The motor is being stepped but the antenna is not following.
      if (now - a.errMs > STALL_MS) {
        raiseFault(i == AZ ? F_STALL_AZ : F_STALL_EL);
        shiftPos(i, e);                              // report where the antenna really is
        a.errMs = 0;
      }
    } else if (now - a.errMs > RESYNC_MS || motorsOff) {
      // Stopped and the antenna is not where the step count says (pushed by
      // hand, or the motors are released): believe the encoder.
      shiftPos(i, e);
      a.errMs = 0;
    }
  }
}

// Remember roughly where azimuth is, so that after a power cycle we know
// which turn of the cable wrap we are on.
static void checkpointTask() {
  float u = posDeg(AZ);
  bool slow = fabsf((float)ax[AZ].rate) < 0.25f * P[P_AZ_VMAX].val * spd(AZ);
  if (ax[AZ].known && slow && fabsf(u - azCheckpoint) > CHECKPOINT_DEG) {
    azCheckpoint = u;
    prefs.putFloat("az_chk", u);
  }
}

// Start from the encoders: at power-up, after $CLEAR, after a setting that changes what the
// step count means. An encoder that does not answer leaves its axis on the step count,
// and if `forget` is set that count is no longer believed.
static void syncFromEncoders(int tries, bool forget) {
  for (int i = 0; i < 2; i++) {
    Axis &a = ax[i];
    if (!encOn(i)) { a.encUp = false; if (forget) a.known = false; continue; }
    bool ok = false;
    for (int t = 0; t < tries && !ok; t++) { ok = encRead(i); if (!ok && t + 1 < tries) delay(20); }
    if (!ok) {
      a.encUp = false; a.goodRun = 0; a.encOk = false; a.errMs = 0;
      if (forget) a.known = false;
      continue;
    }
    adoptEncoder(i, azCheckpoint);
    a.encOk = true; a.encUp = true;
    a.known = calBit(i) || (a.known && !forget);     // a place declared by hand is kept unless told to forget
  }
}

// ------------------------------------------------------------ motion setup
enum { GO_OK = 0, GO_BADARG, GO_NOTCAL, GO_FAULT, GO_INHIBIT, GO_MOTORSOFF };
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
  if (!(ax[AZ].known && ax[EL].known)) return GO_NOTCAL;
  if ((setAz && !(azCmd >= -360.0f && azCmd <= 720.0f)) ||
      (setEl && !(elCmd >= -90.0f && elCmd <= 180.0f))) return GO_BADARG;
  uint32_t now = millis();
  mTake();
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
  mGive();
  return GO_OK;
}

// Slow manual move until stopped, a soft limit, or the command timeout.
static int jog(int i, int dir) {
  int b = motionBlocked();
  if (b) return b;
  mTake();
  Axis &a = ax[i];
  a.vmaxNow = P[P_JOG_V].val * spd(i);
  if (a.known) {
    float lim = (i == AZ) ? (dir > 0 ? P[P_AZ_MAX].val : P[P_AZ_MIN].val)
                          : (dir > 0 ? P[P_EL_MAX].val : P[P_EL_MIN].val);
    a.tgt = (int32_t)lroundf(lim * spd(i));
  } else {
    // Where it is is not known, so the limits cannot be placed: go no further than their width.
    float width = (i == AZ) ? P[P_AZ_MAX].val - P[P_AZ_MIN].val : P[P_EL_MAX].val - P[P_EL_MIN].val;
    a.tgt = a.pos + dir * (int32_t)lroundf(width * spd(i));
  }
  timedOut = false;
  mGive();
  return GO_OK;
}

// ----------------------------------------------------------------- sensors
// Everything below here to "links" runs in sensorTask, on the other core.

// --- battery monitor (INA226 on bus 1) ---
static bool inaRead(uint8_t reg, uint16_t &v) {
  Wire1.beginTransmission(INA226_ADDR);
  Wire1.write(reg);
  if (Wire1.endTransmission(false) != 0) return false;
  if (Wire1.requestFrom((int)INA226_ADDR, 2) != 2) return false;
  uint8_t hi = (uint8_t)Wire1.read();
  uint8_t lo = (uint8_t)Wire1.read();
  v = (uint16_t)(((uint16_t)hi << 8) | lo);
  return true;
}
static bool inaWrite(uint8_t reg, uint16_t v) {
  Wire1.beginTransmission(INA226_ADDR);
  Wire1.write(reg);
  Wire1.write((uint8_t)(v >> 8));
  Wire1.write((uint8_t)(v & 0xFF));
  return Wire1.endTransmission() == 0;
}

// Charge left, from the resting voltage of one cell on a scale of 0 (empty) to 1 (full).
// A typical lithium-ion curve, from memory: an ESTIMATE, good to ten percent or so.
static float socFromLevel(float u) {
  static const float U[] = {0.00f, 0.10f, 0.20f, 0.30f, 0.40f, 0.50f, 0.60f, 0.70f, 0.80f, 0.90f, 1.00f};
  static const float S[] = {0,     2,     5,     9,     18,    35,    55,    70,    82,    92,    100};
  if (u <= 0) return 0;
  if (u >= 1) return 100;
  int k = (int)(u * 10.0f);
  float f = u * 10.0f - k;
  return S[k] + f * (S[k + 1] - S[k]);
}

static void battPoll(uint32_t now) {
  static uint32_t next = 0;
  static uint8_t fails = 0;
  static bool up = false, first = true;
  static float soc = 0;
  if ((int32_t)(now - next) < 0) return;
  next = now + 250;
  uint16_t raw;
  if (!up) {
    next = now + 2000;                                   // look for it every two seconds
    uint16_t mfg = 0, die = 0;
    if (!inaRead(0xFE, mfg) || mfg != 0x5449) return;    // "TI"
    inaRead(0xFF, die);
    // average 16, 1.1 ms conversions, shunt and bus continuously
    if (!inaWrite(0x00, 0x4000 | (2u << 9) | (4u << 6) | (4u << 3) | 7u)) return;
    up = true; fails = 0; first = true;
    portENTER_CRITICAL(&senseMux);
    sense.batt.mfg = mfg; sense.batt.die = die;
    portEXIT_CRITICAL(&senseMux);
    next = now + 100;
    return;
  }
  uint16_t busRaw = 0;
  bool ok = inaRead(0x02, busRaw) && inaRead(0x01, raw);
  if (!ok) {
    if (++fails >= 4) {
      up = false;
      portENTER_CRITICAL(&senseMux);
      sense.batt.up = false;
      portEXIT_CRITICAL(&senseMux);
    }
    return;
  }
  fails = 0;
  float v = busRaw * 0.00125f;                           // 1.25 mV a count
  float shuntV = (int16_t)raw * 2.5e-6f;                 // 2.5 uV a count, signed
  float a = P[P_BATT_SIGN].val * shuntV / (P[P_SHUNT_MOHM].val * 0.001f);
  // resting voltage: take out what the pack's own resistance adds while charging, or loses under load
  float rest = v - a * P[P_BATT_MOHM].val * 0.001f;
  float level = (rest - P[P_BATT_EMPTY].val) / (P[P_BATT_FULL].val - P[P_BATT_EMPTY].val);
  float s = socFromLevel(level);
  soc = first ? s : soc + 0.02f * (s - soc);             // steadied over about ten seconds
  first = false;
  portENTER_CRITICAL(&senseMux);
  sense.batt.up = true;
  sense.batt.v = v; sense.batt.a = a; sense.batt.w = v * a; sense.batt.soc = soc;
  sense.batt.charging = a > 0.05f;
  sense.batt.shuntRaw = (int16_t)raw;
  sense.batt.lastMs = now;
  portEXIT_CRITICAL(&senseMux);
}

// --- GPS (NMEA on UART2, 1PPS on a pin) ---
static uint32_t daysFromCivil(int y, int m, int d) {     // days since 1970-01-01
  y -= m <= 2;
  int era = (y >= 0 ? y : y - 399) / 400;
  unsigned yoe = (unsigned)(y - era * 400);
  unsigned doy = (153u * (unsigned)(m + (m > 2 ? -3 : 9)) + 2u) / 5u + (unsigned)d - 1u;
  unsigned doe = yoe * 365u + yoe / 4u - yoe / 100u + doy;
  return (uint32_t)(era * 146097 + (int)doe - 719468);
}
static void civilFromDays(uint32_t z0, int &y, int &m, int &d) {
  int z = (int)z0 + 719468;
  int era = (z >= 0 ? z : z - 146096) / 146097;
  unsigned doe = (unsigned)(z - era * 146097);
  unsigned yoe = (doe - doe / 1460u + doe / 36524u - doe / 146096u) / 365u;
  y = (int)yoe + era * 400;
  unsigned doy = doe - (365u * yoe + yoe / 4u - yoe / 100u);
  unsigned mp = (5u * doy + 2u) / 153u;
  d = (int)(doy - (153u * mp + 2u) / 5u + 1u);
  m = (int)(mp < 10 ? mp + 3 : mp - 9);
  y += m <= 2;
}

// "ddmm.mmmm" (or dddmm.mmmm) and a hemisphere letter, to degrees.
static bool nmeaDegrees(const char *f, const char *hemi, double &out) {
  if (!f[0] || !hemi[0]) return false;
  double v = atof(f);
  int deg = (int)(v / 100.0);
  double d = deg + (v - deg * 100.0) / 60.0;
  if (hemi[0] == 'S' || hemi[0] == 'W') d = -d;
  out = d;
  return true;
}

// One sentence, checksum already checked, without the '$' and the '*hh'.
static void gpsSentence(char *s, uint32_t arrivedUs) {
  char *f[20];
  int n = 0;
  f[n++] = s;
  for (char *p = s; *p && n < 20; p++) if (*p == ',') { *p = 0; f[n++] = p + 1; }
  if (strlen(f[0]) < 5) return;
  const char *kind = f[0] + 2;                           // any talker: GP, GN, BD, GL, GA
  uint32_t now = millis();
  if (!strcmp(kind, "GGA") && n >= 10) {
    int quality = atoi(f[6]);
    double lat = 0, lon = 0;
    bool place = nmeaDegrees(f[2], f[3], lat) && nmeaDegrees(f[4], f[5], lon);
    portENTER_CRITICAL(&senseMux);
    sense.gps.quality = (uint8_t)quality;
    sense.gps.sats = (uint8_t)atoi(f[7]);
    sense.gps.fix = quality > 0 && place;
    if (sense.gps.fix) {
      sense.gps.lat = lat; sense.gps.lon = lon;
      sense.gps.hdop = (float)atof(f[8]);
      sense.gps.alt = (float)atof(f[9]);
      sense.gps.lastFixMs = now;
    }
    portEXIT_CRITICAL(&senseMux);
  } else if (!strcmp(kind, "RMC") && n >= 10) {
    bool valid = f[2][0] == 'A';
    if (strlen(f[1]) < 6 || strlen(f[9]) < 6) return;
    int hh = (f[1][0] - '0') * 10 + (f[1][1] - '0'), mi = (f[1][2] - '0') * 10 + (f[1][3] - '0');
    int ss = (f[1][4] - '0') * 10 + (f[1][5] - '0');
    int ms = f[1][6] == '.' ? (int)lroundf((float)atof(f[1] + 6) * 1000.0f) : 0;
    int dd = (f[9][0] - '0') * 10 + (f[9][1] - '0'), mo = (f[9][2] - '0') * 10 + (f[9][3] - '0');
    int yy = (f[9][4] - '0') * 10 + (f[9][5] - '0');
    if (mo < 1 || mo > 12 || dd < 1 || dd > 31 || hh > 23 || mi > 59 || ss > 60) return;
    uint32_t epoch = daysFromCivil(2000 + yy, mo, dd) * 86400u + (uint32_t)(hh * 3600 + mi * 60 + ss);
    // The sentence tells the second that began at the 1PPS edge just before it. With a fix
    // and an edge in the last second, count from the edge; otherwise from when it arrived.
    uint32_t edge = ppsMicros, count = ppsCount;
    static uint32_t lastCount = 0;
    bool byPps = valid && count != lastCount && (uint32_t)(arrivedUs - edge) < 990000u;
    lastCount = count;
    portENTER_CRITICAL(&senseMux);
    sense.gps.timeOk = valid;
    if (valid) {
      sense.gps.epoch = epoch;
      sense.gps.epochMs = byPps ? 0 : (uint16_t)(ms % 1000);
      sense.gps.refMicros = byPps ? edge : arrivedUs;
      sense.gps.pps = byPps;
      sense.gps.lastTimeMs = now;
    }
    portEXIT_CRITICAL(&senseMux);
  }
}

static void gpsPoll(uint32_t now) {
  static char line[100];
  static uint8_t len = 0;
  static bool open = false;
  static uint32_t lineUs = 0;
  if (!open || gpsReopen) {
    if (open) Serial2.end();
    Serial2.setRxBufferSize(1024);
    Serial2.begin((unsigned long)P[P_GPS_BAUD].val, SERIAL_8N1, PIN_GPS_RX, PIN_GPS_TX);
    open = true; gpsReopen = false; len = 0;
  }
  int budget = 400;
  uint32_t got = 0, good = 0, bad = 0;
  while (budget-- > 0 && Serial2.available() > 0) {
    int c = Serial2.read();
    if (c < 0) break;
    got++;
    if (c == '$') { len = 0; line[len++] = '$'; lineUs = micros(); continue; }
    if (len == 0) continue;                              // between sentences
    if (c == '\r' || c == '\n') {
      line[len] = 0;
      char *star = strrchr(line, '*');
      if (star && strlen(star) >= 3) {
        uint8_t sum = 0;
        for (char *p = line + 1; p < star; p++) sum ^= (uint8_t)*p;
        if (sum == (uint8_t)strtoul(star + 1, nullptr, 16)) {
          *star = 0;
          good++;
          gpsSentence(line + 1, lineUs);
        } else bad++;
      } else bad++;
      len = 0;
      continue;
    }
    if (len < sizeof(line) - 1) line[len++] = (char)c; else len = 0;
  }
  portENTER_CRITICAL(&senseMux);
  sense.gps.bytes += got; sense.gps.sentences += good; sense.gps.bad += bad;
  if (good) sense.gps.lastSentenceMs = now;
  bool present = sense.gps.sentences > 0 && now - sense.gps.lastSentenceMs < SENSOR_GONE_MS;
  if (!present) { sense.gps.fix = false; sense.gps.timeOk = false; }
  else if (now - sense.gps.lastFixMs > SENSOR_GONE_MS) sense.gps.fix = false;
  portEXIT_CRITICAL(&senseMux);
  gpsUp = present;
}

// --- IMU (BNO080 / BNO085 on bus 0, SH-2) ---
// The library waits (up to half a second at a time) inside begin() and whenever it is asked
// to read with nothing ready, so it is only started here, off the main loop, and only asked
// to read while the IMU holds its interrupt line low.
static void imuPoll(uint32_t now) {
  static bool up = false;
  static uint32_t nextTry = 0, lastEvent = 0, starts = 0;
  if (!up) {
    if ((int32_t)(now - nextTry) < 0) return;
    nextTry = now + 3000;
    static const uint8_t ADDR[2] = {0x4A, 0x4B};
    uint8_t addr = 0;
    for (int k = 0; k < 2 && !addr; k++) {
      Wire.beginTransmission(ADDR[k]);
      if (Wire.endTransmission() == 0) addr = ADDR[k];
    }
    if (!addr) return;
    if (!imu.begin(addr, Wire, PIN_IMU_INT, PIN_IMU_RST)) return;
    pinMode(PIN_IMU_INT, INPUT);                         // GPIO 35 has no pull-up of its own
    if (!imu.enableRotationVector(100)) return;          // ten a second
    up = true; lastEvent = millis(); starts++;
    portENTER_CRITICAL(&senseMux);
    sense.imu.addr = addr; sense.imu.starts = starts;
    portEXIT_CRITICAL(&senseMux);
    return;
  }
  for (int n = 0; n < 6 && digitalRead(PIN_IMU_INT) == LOW; n++) {
    if (!imu.getSensorEvent()) continue;
    if (imu.getSensorEventID() != SENSOR_REPORTID_ROTATION_VECTOR) continue;
    float yaw = imu.getYaw() * 57.29578f, pitch = imu.getPitch() * 57.29578f, roll = imu.getRoll() * 57.29578f;
    float hdg = wrap360(P[P_HDG_DIR].val * yaw + P[P_HDG_OFF].val);
    lastEvent = millis();
    portENTER_CRITICAL(&senseMux);
    sense.imu.up = true;
    sense.imu.hdg = hdg; sense.imu.roll = roll; sense.imu.pitch = pitch;
    sense.imu.acc = imu.getQuatAccuracy() & 3;
    sense.imu.accDeg = imu.getQuatRadianAccuracy() * 57.29578f;
    sense.imu.lastMs = lastEvent;
    portEXIT_CRITICAL(&senseMux);
  }
  if (imu.wasReset()) imu.enableRotationVector(100);     // it restarted by itself: ask again
  if (millis() - lastEvent > IMU_GONE_MS) {
    up = false;
    nextTry = millis() + 1000;
    portENTER_CRITICAL(&senseMux);
    sense.imu.up = false;
    portEXIT_CRITICAL(&senseMux);
  }
}

// --- what is wrong, as bits ---
enum { FL_ENC_AZ = 1, FL_ENC_EL = 2, FL_IMU = 4, FL_INA = 8, FL_GPS = 16, FL_STALL_AZ = 32, FL_STALL_EL = 64,
       FL_BATT_CUT = 128 };
static const char *const FL_NAME[] = {"enc_az", "enc_el", "imu", "ina226", "gps", "stall_az", "stall_el", "batt_cut"};
static uint32_t faultBits() {
  uint32_t f = 0;
  if (encOn(AZ) && !ax[AZ].encUp) f |= FL_ENC_AZ;
  if (encOn(EL) && !ax[EL].encUp) f |= FL_ENC_EL;
  if (!sense.imu.up) f |= FL_IMU;
  if (!sense.batt.up) f |= FL_INA;
  if (!gpsUp) f |= FL_GPS;
  if (fault == F_STALL_AZ) f |= FL_STALL_AZ;
  if (fault == F_STALL_EL) f |= FL_STALL_EL;
  if (inhibit) f |= FL_BATT_CUT;
  return f;
}

// --- the LED ---
// green steady = idle, blue steady = a program is connected, amber slow flash = battery low,
// red fast flash = something is wrong. The colours and the brightness are settings.
static void ledPoll(uint32_t now) {
  static uint32_t next = 0;
  if ((int32_t)(now - next) < 0) return;
  next = now + 50;
  uint32_t rgb;
  bool on = true;
  int32_t over = ledOverride;
  if (over >= 0) rgb = (uint32_t)over;
  else if (faultBits()) { rgb = (uint32_t)P[P_LED_FAULT].val; on = (now / 100) & 1; }
  else if (battLow)     { rgb = (uint32_t)P[P_LED_LOW].val;   on = (now / 500) & 1; }
  else if (haveClient)    rgb = (uint32_t)P[P_LED_CLIENT].val;
  else                    rgb = (uint32_t)P[P_LED_IDLE].val;
  uint32_t bright = over >= 0 ? 255u : (uint32_t)P[P_LED_BRIGHT].val;
  if (!on) rgb = 0;
  uint8_t r = (uint8_t)((((rgb >> 16) & 0xFF) * bright) / 255u);
  uint8_t g = (uint8_t)((((rgb >> 8) & 0xFF) * bright) / 255u);
  uint8_t b = (uint8_t)(((rgb & 0xFF) * bright) / 255u);
  uint32_t shown = ((uint32_t)r << 16) | ((uint32_t)g << 8) | b;
  if (shown == ledShown) return;
  ledShown = shown;
  rgbLedWrite(PIN_LED, r, g, b);                         // RMT: about 30 microseconds, interrupts stay on
}

static void sensorTask(void *) {
  for (;;) {
    uint32_t now = millis();
    gpsPoll(now);
    imuPoll(now);
    battPoll(now);
    ledPoll(now);
    vTaskDelay(pdMS_TO_TICKS(5));
  }
}

// ------------------------------------------------------------------- links
static void out(Channel &ch, const char *s) { ch.io->print(s); }

static void startRadios() {
  uint64_t mac = ESP.getEfuseMac();
  snprintf(devName, sizeof devName, "Rotator-%02X%02X",
           (unsigned)((mac >> 32) & 0xFF), (unsigned)((mac >> 40) & 0xFF));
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
  if (netUp) {
    server.begin(); server.setNoDelay(true);
    tlmServer.begin(); tlmServer.setNoDelay(true);
  }
#if USE_WIFI
  // "rotator-xxxx.local": found by name on a router's network, whatever address it was given
  if (netUp && MDNS.begin(devName)) {
    MDNS.addService("rotctld", "tcp", ROTCTLD_PORT);
    MDNS.addService("openrotator", "tcp", TLM_PORT);
  }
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
  snprintf(b, sizeof b, "BT %s name=%s  rotctld port %d telemetry port %d\r\n", cfgBt ? "on" : "off", devName,
           ROTCTLD_PORT, TLM_PORT);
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
  mTake();
  hardStop(AZ); hardStop(EL);
  motorsOff = true;
  applyDrivers();
  mGive();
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
        ledOverride = -1;
        out(ch, "ERR nothing arrived - update abandoned\r\n");
        return;
      } else delay(1);
    }
    bool image = got != 0 || buf[0] == 0xE9;
    if (!image || Update.write(buf, want) != want) {
      snprintf(b, sizeof b, "ERR %s - update abandoned\r\n", image ? Update.errorString() : "not a program image");
      Update.abort();
      ledOverride = -1;
      out(ch, b);
      return;
    }
    got += want;
    ledOverride = ((got / 1024u) & 1) ? 0x181818 : 0x000000;   // a white flicker while it loads
    snprintf(b, sizeof b, "OK %u\r\n", (unsigned)got);
    out(ch, b);
  }
  ledOverride = -1;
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

// ------------------------------------------------------- status and telemetry
static const char *stateName() {
  return fault != F_NONE ? "FAULT" : inhibit ? "NOPOWER" : motorsOff ? "MOTORSOFF"
       : anyMoving() ? "MOVING" : timedOut ? "TIMEOUT" : "IDLE";
}
static int calNow() { return (ax[AZ].known ? 1 : 0) | (ax[EL].known ? 2 : 0); }

static void senseCopy(Sense &s) {
  portENTER_CRITICAL(&senseMux);
  s = sense;
  portEXIT_CRITICAL(&senseMux);
}

// The $STAT line is the one 1.x sends, field for field: programs written for 1.x read it.
// CAL says which axes the controller knows the place of; BATT is 0.0V with no battery monitor.
static void printStat(Channel &ch) {
  char b[260];
  Sense s;
  senseCopy(s);
  snprintf(b, sizeof b,
           "STATE=%s FAULT=%s CAL=%d AZ=%.1f AZU=%.1f EL=%.1f TAZ=%.1f TEL=%.1f "
           "ENCAZ=%.1f ENCEL=%.1f BATT=%.1fV VER=%s\r\n",
           stateName(), FAULT_NAME[fault], calNow(), wrap360(posDeg(AZ)), posDeg(AZ), posDeg(EL),
           tgtDeg(AZ), tgtDeg(EL), ax[AZ].encDeg, ax[EL].encDeg, s.batt.up ? s.batt.v : 0.0f, FW_VERSION);
  out(ch, b);
}

static const char *encWord(int i) { return !encOn(i) ? "off" : ax[i].encUp ? "ok" : "missing"; }

// UTC now, from the last GPS second and the microseconds counted since.
static bool utcNow(const GpsData &g, char *b, size_t n) {
  if (!g.timeOk) { snprintf(b, n, ""); return false; }
  uint32_t el = micros() - g.refMicros;                  // good for 71 minutes past the last sentence
  uint64_t ms = (uint64_t)g.epoch * 1000u + g.epochMs + el / 1000u;
  uint32_t sec = (uint32_t)(ms / 1000u);
  int y, mo, d;
  civilFromDays(sec / 86400u, y, mo, d);
  uint32_t t = sec % 86400u;
  snprintf(b, n, "%04d-%02d-%02dT%02u:%02u:%02u.%03uZ", y, mo, d, (unsigned)(t / 3600u), (unsigned)((t / 60u) % 60u),
           (unsigned)(t % 60u), (unsigned)(ms % 1000u));
  return true;
}

static int countClients() {
  int n = 0;
  for (int i = 0; i < MAX_TCP; i++) if (tcpClient[i].connected()) n++;
  for (int i = 0; i < MAX_TLM; i++) if (tlmClient[i].connected()) n++;
#if USE_BLUETOOTH
  if (cfgBt && SerialBT.hasClient()) n++;
#endif
  if (lastUsbMs && millis() - lastUsbMs < 5000) n++;     // USB: something has spoken in the last five seconds
  return n;
}

// The telemetry line, without a line ending. Main loop only (jsonBuf is shared).
static size_t buildTlm(char *b, size_t n) {
  Sense s;
  senseCopy(s);
  uint32_t now = millis();
  char utc[32];
  utcNow(s.gps, utc, sizeof utc);
  uint32_t bits = faultBits();
  size_t k = (size_t)snprintf(b, n,
    "{\"t\":\"tlm\",\"fw\":\"%s\",\"name\":\"%s\",\"up\":%lu,"
    "\"state\":\"%s\",\"cal\":%d,\"az\":%.1f,\"azu\":%.1f,\"el\":%.1f,\"taz\":%.1f,\"tel\":%.1f,"
    "\"enc\":{\"az\":\"%s\",\"el\":\"%s\",\"azd\":%.1f,\"eld\":%.1f},"
    "\"gps\":{\"ok\":%d,\"fix\":%d,\"sats\":%u,\"lat\":%.6f,\"lon\":%.6f,\"alt\":%.1f,\"hdop\":%.1f,"
    "\"utc\":\"%s\",\"pps\":%d,\"age\":%.1f},"
    "\"imu\":{\"ok\":%d,\"hdg\":%.1f,\"roll\":%.1f,\"pitch\":%.1f,\"acc\":%u,\"accdeg\":%.1f},"
    "\"batt\":{\"ok\":%d,\"v\":%.2f,\"a\":%.3f,\"w\":%.2f,\"soc\":%.0f,\"chg\":%d,\"low\":%d,\"cut\":%d},"
    "\"clients\":%d,\"faults\":[",
    FW_VERSION, devName, (unsigned long)(now / 1000u),
    stateName(), calNow(), wrap360(posDeg(AZ)), posDeg(AZ), posDeg(EL), tgtDeg(AZ), tgtDeg(EL),
    encWord(AZ), encWord(EL), ax[AZ].encDeg, ax[EL].encDeg,
    (int)gpsUp, (int)s.gps.fix, (unsigned)s.gps.sats, s.gps.lat, s.gps.lon, s.gps.alt, s.gps.hdop,
    utc, (int)(s.gps.timeOk && s.gps.pps), s.gps.fix ? (now - s.gps.lastFixMs) * 0.001f : -1.0f,
    (int)s.imu.up, s.imu.hdg, s.imu.roll, s.imu.pitch, (unsigned)s.imu.acc, s.imu.accDeg,
    (int)s.batt.up, s.batt.v, s.batt.a, s.batt.w, s.batt.soc, (int)(s.batt.up && s.batt.charging),
    (int)battLow, (int)inhibit, countClients());
  bool first = true;
  for (int i = 0; i < 8 && k < n; i++) {
    if (!(bits & (1u << i))) continue;
    k += (size_t)snprintf(b + k, n - k, "%s\"%s\"", first ? "" : ",", FL_NAME[i]);
    first = false;
  }
  if (k < n) k += (size_t)snprintf(b + k, n - k, "],\"warn\":[%s]}", battLow ? "\"batt_low\"" : "");
  return k < n ? k : n - 1;
}

static size_t buildSettings(char *b, size_t n) {
  size_t k = (size_t)snprintf(b, n, "{\"t\":\"settings\"");
  for (int i = 0; i < P_COUNT && k < n; i++) {
    k += (size_t)snprintf(b + k, n - k, ",\"%s\":", P[i].name);
    if (k < n) k += (size_t)printValue(b + k, n - k, i);
  }
  if (k < n) k += (size_t)snprintf(b + k, n - k, "}");
  return k < n ? k : n - 1;
}

// ---------------------------------------------------------------- settings
// Change one setting, the same way whichever door it came in by. Returns nullptr, or why not.
static const char *setParam(const char *name, float value) {
  for (int i = 0; i < P_COUNT; i++) {
    if (strcmp(name, P[i].name)) continue;
    bool motion = i < P_MOTION_END;
    if (motion && anyMoving()) return "stop first";
    mTake();
    P[i].val = value;
    checkParams();
    if (motion) {
      // A changed scale or direction makes the step count meaningless.
      hardStop(AZ); hardStop(EL);
      ax[AZ].dirOut = 0; ax[EL].dirOut = 0;
    }
    mGive();
    saveParam(i);                          // the flash write is slow: not while holding the motion state
    if (motion) syncFromEncoders(2, true);
    if (i == P_GPS_BAUD) gpsReopen = true;
    return nullptr;
  }
  return "no such setting ($GET lists them)";
}

static void clearFaults() {
  mTake();
  fault = F_NONE;
  mGive();
  syncFromEncoders(5, false);
}

// "This is where the antenna is pointing now". With the encoder in use its zero is stored;
// without it only the step count is set, and that lasts until the power goes off.
enum { CAL_ENC, CAL_COUNT, CAL_MOVING };
static int calibrateAxis(int i, float here) {
  if (axisMoving(i)) return CAL_MOVING;
  float raw = 0;
  bool enc = usesEnc(i) && encRawDeg(i, raw);
  if (i == AZ) here = wrap360(here);
  if (enc) {
    P[P_AZ_ZERO + i].val = wrap360(raw - here);
    saveParam(P_AZ_ZERO + i);
    P[P_CAL].val = (float)((int)P[P_CAL].val | (1 << i));
    saveParam(P_CAL);
  }
  mTake();
  setPos(i, (int32_t)lroundf(here * spd(i)));
  ax[i].errMs = 0;
  ax[i].known = true;
  mGive();
  if (enc) encRead(i);
  if (i == AZ) { azCheckpoint = here; prefs.putFloat("az_chk", here); }
  return enc ? CAL_ENC : CAL_COUNT;
}

// ------------------------------------------------- one sensor at a time
static void printEnc(Channel &ch) {
  // The MT6701 gives its angle and nothing else on this bus, so no st / agc / mag as 1.2.1 had.
  char b[120];
  int n = snprintf(b, sizeof b, "ENC");
  for (int i = 0; i < 2; i++) {
    uint16_t raw = 0;
    if (mt6701Raw(i, raw)) n += snprintf(b + n, sizeof b - n, " %s raw=%.2f count=%u use=%s", i == AZ ? "AZ" : "EL",
                                         (double)(raw * (360.0f / 16384.0f)), (unsigned)raw, encWord(i));
    else n += snprintf(b + n, sizeof b - n, " %s raw=ERR use=%s", i == AZ ? "AZ" : "EL", encWord(i));
  }
  snprintf(b + n, sizeof b - n, "\r\n");
  out(ch, b);
}

static void printGps(Channel &ch) {
  char b[260], utc[32];
  Sense s;
  senseCopy(s);
  utcNow(s.gps, utc, sizeof utc);
  snprintf(b, sizeof b, "GPS ok=%d bytes=%lu sentences=%lu bad=%lu fix=%d quality=%u sats=%u lat=%.6f lon=%.6f "
           "alt=%.1f hdop=%.1f utc=%s pps=%d pulses=%lu baud=%ld\r\n",
           (int)gpsUp, (unsigned long)s.gps.bytes, (unsigned long)s.gps.sentences, (unsigned long)s.gps.bad,
           (int)s.gps.fix, (unsigned)s.gps.quality, (unsigned)s.gps.sats, s.gps.lat, s.gps.lon, s.gps.alt,
           s.gps.hdop, utc[0] ? utc : "-", (int)(s.gps.timeOk && s.gps.pps), (unsigned long)ppsCount,
           lroundf(P[P_GPS_BAUD].val));
  out(ch, b);
}

static void printImu(Channel &ch) {
  char b[200];
  Sense s;
  senseCopy(s);
  snprintf(b, sizeof b, "IMU ok=%d addr=%02X hdg=%.1f roll=%.1f pitch=%.1f acc=%u accdeg=%.1f int=%d starts=%lu "
           "(hdg is magnetic)\r\n",
           (int)s.imu.up, (unsigned)s.imu.addr, s.imu.hdg, s.imu.roll, s.imu.pitch, (unsigned)s.imu.acc,
           s.imu.accDeg, (int)digitalRead(PIN_IMU_INT), (unsigned long)s.imu.starts);
  out(ch, b);
}

static void printBatt(Channel &ch) {
  char b[220];
  Sense s;
  senseCopy(s);
  snprintf(b, sizeof b, "BATT ok=%d id=%04X/%04X v=%.2f a=%.3f w=%.2f shunt_uV=%.1f soc=%.0f chg=%d low=%d cut=%d\r\n",
           (int)s.batt.up, (unsigned)s.batt.mfg, (unsigned)s.batt.die, s.batt.v, s.batt.a, s.batt.w,
           s.batt.shuntRaw * 2.5f, s.batt.soc, (int)s.batt.charging, (int)battLow, (int)inhibit);
  out(ch, b);
}

static void scanBus(Channel &ch, TwoWire &w, const char *name) {
  char b[220];
  int n = snprintf(b, sizeof b, "I2C %s:", name), found = 0;
  for (uint8_t a = 1; a < 127; a++) {                    // from 1: the MT6701 sits at 0x06
    w.beginTransmission(a);
    if (w.endTransmission() == 0 && n < (int)sizeof b - 8) { n += snprintf(b + n, sizeof b - n, " %02X", a); found++; }
  }
  if (!found) n += snprintf(b + n, sizeof b - n, " nothing answered");
  snprintf(b + n, sizeof b - n, "\r\n");
  out(ch, b);
}

// ---------------------------------------------------------- '$' commands
static void handleExt(Channel &ch, char *line) {
  char b[160];
  char *arg = strchr(line, ' ');
  char *eq = strchr(line, '=');
  if (arg) { *arg++ = 0; while (*arg == ' ') arg++; }
  for (char *p = line; *p && p != eq; p++) *p = (char)toupper((unsigned char)*p);

  if (!strcmp(line, "$STAT")) { printStat(ch); return; }
  if (!strcmp(line, "$VER"))  { out(ch, FW_NAME " " FW_VERSION "\r\n"); return; }
  if (!strcmp(line, "$NET"))  { printNet(ch); return; }
  if (!strcmp(line, "$TLM"))  { buildTlm(jsonBuf, sizeof jsonBuf - 2); out(ch, jsonBuf); out(ch, "\r\n"); return; }
  if (!strcmp(line, "$ENC"))  { printEnc(ch); return; }
  if (!strcmp(line, "$GPS"))  { printGps(ch); return; }
  if (!strcmp(line, "$IMU"))  { printImu(ch); return; }
  if (!strcmp(line, "$BATT")) { printBatt(ch); return; }
  if (!strcmp(line, "$SCAN")) {
    if (anyMoving()) { out(ch, "ERR stop first\r\n"); return; }
    scanBus(ch, Wire, "bus0 (SDA 21, SCL 22: expect 06 and 4A or 4B)");
    scanBus(ch, Wire1, "bus1 (SDA 32, SCL 33: expect 06 and 40)");
    printEnc(ch); printImu(ch); printBatt(ch); printGps(ch);
    snprintf(b, sizeof b, "LED shows %06lX  faults %02lX  clients %d\r\nOK\r\n", (unsigned long)ledShown,
             (unsigned long)faultBits(), countClients());
    out(ch, b);
    return;
  }
  if (!strcmp(line, "$LED") && arg) {
    if (!strcasecmp(arg, "AUTO")) { ledOverride = -1; out(ch, "OK\r\n"); return; }
    char *end;
    unsigned long v = strtoul(arg, &end, 16);
    if (end == arg || v > 0xFFFFFFul) { out(ch, "ERR usage: $LED rrggbb | AUTO\r\n"); return; }
    ledOverride = (int32_t)v;
    out(ch, "OK - $LED AUTO gives it back\r\n");
    return;
  }
  if (!strcmp(line, "$HELP")) {
    out(ch, "$STAT $VER $NET $TLM $SCAN $ENC $GPS $IMU $BATT $LED rrggbb|AUTO $GET $SET name value\r\n"
            "$DEFAULTS $NORTH $AZ=deg $LEVEL $EL=deg $MOTORS ON|OFF $CLEAR\r\n"
            "$WIFI OFF|AP [pass]|STA ssid pass $BT ON|OFF $REBOOT $FW size md5   GS-232: C C2 B Waaa eee Maaa S A E R L U D\r\n");
    return;
  }
  if (!strcmp(line, "$GET")) {
    for (int i = 0; i < P_COUNT; i++) {
      int n = snprintf(b, sizeof b, "%s=", P[i].name);
      n += printValue(b + n, sizeof b - n, i);
      snprintf(b + n, sizeof b - n, "\r\n");
      out(ch, b);
    }
    return;
  }
  if (!strcmp(line, "$SET") && arg) {
    char *val = strchr(arg, ' ');
    if (val) {
      *val++ = 0;
      const char *why = setParam(arg, strtof(val, nullptr));
      if (!why) {
        for (int i = 0; i < P_COUNT; i++) {
          if (strcmp(arg, P[i].name)) continue;
          int n = snprintf(b, sizeof b, "OK %s=", P[i].name);
          n += printValue(b + n, sizeof b - n, i);
          snprintf(b + n, sizeof b - n, "\r\n");
          out(ch, b);
        }
        return;
      }
      if (!strcmp(why, "stop first")) { out(ch, "ERR stop first\r\n"); return; }
    }
    out(ch, "ERR usage: $SET name value ($GET lists names)\r\n");
    return;
  }
  if (!strcmp(line, "$DEFAULTS")) { prefs.clear(); out(ch, "OK rebooting\r\n"); delay(200); ESP.restart(); return; }
  if (!strcmp(line, "$REBOOT"))   { out(ch, "OK rebooting\r\n"); delay(200); ESP.restart(); return; }
  if (!strcmp(line, "$FW")) { firmwareUpdate(ch, arg); return; }
  if (!strcmp(line, "$CLEAR")) { clearFaults(); out(ch, "OK\r\n"); return; }
  if (!strcmp(line, "$MOTORS") && arg) {
    bool on = !strcasecmp(arg, "ON");
    if (!on && strcasecmp(arg, "OFF")) { out(ch, "ERR usage: $MOTORS ON|OFF\r\n"); return; }
    mTake();
    hardStop(AZ); hardStop(EL);
    motorsOff = !on;
    applyDrivers();
    mGive();
    out(ch, "OK\r\n");
    return;
  }
  if (!strcmp(line, "$NORTH") || !strcmp(line, "$LEVEL") || (eq && (!strncmp(line, "$AZ=", 4) || !strncmp(line, "$EL=", 4)))) {
    int i = (line[1] == 'N' || line[1] == 'A') ? AZ : EL;
    float here = eq ? strtof(eq + 1, nullptr) : 0.0f;
    if (!(here >= -360.0f && here <= 360.0f)) { out(ch, "ERR bad value\r\n"); return; }
    int r = calibrateAxis(i, here);
    if (r == CAL_MOVING) { out(ch, "ERR axis moving\r\n"); return; }
    snprintf(b, sizeof b, "OK %s=%.1f%s\r\n", i == AZ ? "AZ" : "EL", (double)here,
             r == CAL_COUNT ? " (step count only: no encoder in use on this axis)" : "");
    out(ch, b);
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
  if (&ch == &chUsb) lastUsbMs = lastCmdMs ? lastCmdMs : 1;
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

// ------------------------------------------------ the telemetry port (4534)
// A line is sent without waiting: a client that has stopped reading loses lines, and after
// a few is dropped. Nothing here can hold the main loop up.
static void tlmSend(int k, const char *s, size_t n) {
  int fd = tlmClient[k].fd();
  if (fd < 0) return;
  int r = (int)send(fd, s, n, MSG_DONTWAIT);
  if (r == (int)n) { tlmChan[k].misses = 0; return; }
  if (r > 0 || ++tlmChan[k].misses > 5) tlmClient[k].stop();   // half a line went, or it has stopped listening
}

// One JSON object. Small on purpose: {"get":"settings"|"tlm"}, {"set":{"name":number,...}},
// {"cmd":"clear"|"reboot"}. The answer is left in jsonBuf, with its line feed.
static void tlmCommand(char *line) {
  const char *err = nullptr;
  bool reboot = false;
  char *p = strstr(line, "\"set\"");
  char *g = strstr(line, "\"get\"");
  char *c = strstr(line, "\"cmd\"");
  size_t k = 0;
  if (p) {
    p = strchr(p + 5, '{');
    int done = 0;
    if (!p) err = "set needs an object";
    while (p && !err) {
      char *q1 = strchr(p, '"');
      char *end = strchr(p, '}');
      if (!q1 || (end && end < q1)) break;               // no more names
      char *q2 = strchr(q1 + 1, '"');
      char *colon = q2 ? strchr(q2, ':') : nullptr;
      if (!colon) { err = "bad set"; break; }
      *q2 = 0;
      char *stop;
      float v = strtof(colon + 1, &stop);
      if (stop == colon + 1) { err = "a setting needs a number"; break; }
      const char *why = setParam(q1 + 1, v);
      if (why) { err = why; break; }
      done++;
      p = stop;
    }
    if (!err && !done) err = "nothing to set";
  } else if (g) {
    if (strstr(g, "\"settings\"")) k = buildSettings(jsonBuf, sizeof jsonBuf - 2);
    else if (strstr(g, "\"tlm\"")) k = buildTlm(jsonBuf, sizeof jsonBuf - 2);
    else err = "get what? settings or tlm";
  } else if (c) {
    if (strstr(c, "\"clear\"")) clearFaults();
    else if (strstr(c, "\"reboot\"")) reboot = true;
    else err = "no such command";
  } else err = "not understood";
  if (!k) {
    if (err) k = (size_t)snprintf(jsonBuf, sizeof jsonBuf - 2, "{\"t\":\"ack\",\"ok\":0,\"err\":\"%s\"}", err);
    else k = (size_t)snprintf(jsonBuf, sizeof jsonBuf - 2, "{\"t\":\"ack\",\"ok\":1}");
  }
  jsonBuf[k++] = '\n';
  jsonBuf[k] = 0;
  if (reboot) {
    for (int i = 0; i < MAX_TLM; i++) if (tlmClient[i].connected()) tlmSend(i, jsonBuf, k);
    delay(200);
    ESP.restart();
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

  WiFiClient nt = tlmServer.accept();
  if (nt) {
    int slot = -1;
    for (int i = 0; i < MAX_TLM; i++) if (!tlmClient[i].connected()) { slot = i; break; }
    if (slot < 0) nt.stop();
    else {
      tlmClient[slot].stop();
      tlmClient[slot] = nt;
      tlmClient[slot].setNoDelay(true);
      tlmChan[slot].len = 0;
      tlmChan[slot].misses = 0;
    }
  }
  for (int i = 0; i < MAX_TLM; i++) {
    if (!tlmClient[i].connected()) continue;
    TlmChan &t = tlmChan[i];
    int budget = 256;
    while (budget-- > 0 && tlmClient[i].available() > 0) {
      int c = tlmClient[i].read();
      if (c < 0) break;
      if (c == '\r' || c == '\n') {
        t.buf[t.len] = 0;
        if (t.len) { tlmCommand(t.buf); tlmSend(i, jsonBuf, strlen(jsonBuf)); }
        t.len = 0;
      } else if (c >= 32 && c < 127) {
        if (t.len < sizeof(t.buf) - 1) t.buf[t.len++] = (char)c;
      }
    }
  }
  static uint32_t tPush = 0;
  if (now - tPush >= 1000) {                             // one line a second to whoever is listening
    tPush = now;
    bool any = false;
    for (int i = 0; i < MAX_TLM; i++) any = any || tlmClient[i].connected();
    if (any) {
      size_t k = buildTlm(jsonBuf, sizeof jsonBuf - 2);
      jsonBuf[k++] = '\n';
      jsonBuf[k] = 0;
      for (int i = 0; i < MAX_TLM; i++) if (tlmClient[i].connected()) tlmSend(i, jsonBuf, k);
    }
  }
}

// ----------------------------------------------------------------- battery
// The two limits, each with a delay going in and a margin coming out, so that a motor
// starting (which pulls the voltage down for a moment) does not flip the state.
static void batteryTask(uint32_t now) {
  Sense s;
  senseCopy(s);
  float hyst = P[P_BATT_HYST].val, warn = P[P_BATT_WARN].val, cut = P[P_BATT_CUT].val;
  if (!s.batt.up) {
    // No battery monitor: nothing is known, so nothing is held back for it.
    battLow = false; lowMs = 0; cutMs = 0;
    if (inhibit) { inhibit = false; applyDrivers(); }
    return;
  }
  float v = s.batt.v;
  if (warn > 0 && v < warn) {
    if (lowMs == 0) lowMs = now ? now : 1;
    if (!battLow && now - lowMs > BATT_DELAY_MS) battLow = true;
  } else if (warn <= 0 || v > warn + hyst) { lowMs = 0; battLow = false; }
  if (cut > 0 && v < cut) {
    if (cutMs == 0) cutMs = now ? now : 1;
    if (!inhibit && now - cutMs > BATT_DELAY_MS) {
      mTake();
      inhibit = true;
      hardStop(AZ); hardStop(EL);
      applyDrivers();                                    // motors released: nothing is drawn through them
      mGive();
    }
  } else if (cut <= 0 || v > cut + hyst) {
    cutMs = 0;
    if (inhibit) { inhibit = false; applyDrivers(); syncFromEncoders(3, false); }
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
    ax[i].encOk = false; ax[i].encUp = false; ax[i].known = false; ax[i].errMs = 0; ax[i].goodRun = 0;
  }
  pinMode(PIN_GPS_PPS, INPUT_PULLDOWN);      // reads low with no GPS fitted
  pinMode(PIN_IMU_INT, INPUT);
  rgbLedWrite(PIN_LED, 0, 0, 0);
  Serial.setTxBufferSize(1024);              // a telemetry line at 9600 baud must not hold the loop up
  Serial.begin(9600);
  mLock = xSemaphoreCreateRecursiveMutex();

  prefs.begin("rotator", false);
  loadParams();
  azCheckpoint = prefs.getFloat("az_chk", 0.0f);
  cfgWifi = prefs.getUChar("wifi", 1);
  cfgBt   = prefs.getUChar("bt", 1);
  prefs.getString("ssid", cfgSsid, sizeof cfgSsid);
  prefs.getString("pass", cfgPass, sizeof cfgPass);

  Wire.begin(PIN_AZ_SDA, PIN_AZ_SCL, 100000);
  Wire1.begin(PIN_EL_SDA, PIN_EL_SCL, 100000);
  Wire.setTimeOut(50);                       // the IMU stretches the clock; a hung bus gives up after this
  Wire1.setTimeOut(20);
  syncFromEncoders(10, true);                // absolute encoders: no homing move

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
  attachInterrupt(PIN_GPS_PPS, onPps, RISING);

  lastCmdMs = millis();
  lastTargetMs = lastCmdMs - REPLAN_IDLE_MS - 1;   // first target counts as a new slew
  xTaskCreatePinnedToCore(motionTask, "motion", 4096, nullptr, 3, nullptr, 1);
  xTaskCreatePinnedToCore(sensorTask, "sensors", 8192, nullptr, 1, nullptr, 0);

  motorsOff = false;
  applyDrivers();
}

void loop() {
  static uint32_t tEnc = 0, tSlow = 0;
  uint32_t now = millis();

  if (now - tEnc >= 20) { tEnc = now; encoderTask(now); }
  if (now - tSlow >= 500) {
    tSlow = now;
    batteryTask(now);
    checkpointTask();
    haveClient = countClients() > 0;
  }

  pollChannel(chUsb);
#if USE_BLUETOOTH
  if (cfgBt) pollChannel(chBt);
#endif
  networkTask(now);
  delay(1);                                  // let the other tasks on this core in
}

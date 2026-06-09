// =============================================================================
// EOG Acquisition Firmware  -  Teensy 4.0
// =============================================================================
//
// Single-channel horizontal electrooculography acquisition for the cursor
// control project. Streams ADC samples to a host PC over USB serial as
// line-based CSV. Accepts simple text commands from the host.
//
// Hardware assumptions:
//   - Analogue front-end output is connected to Teensy 4.0 pin A0 (pin 14).
//   - Front-end output is biased to ~1.6 V at rest and stays inside 0..3.3 V.
//   - Teensy is powered from USB during development. The analogue front-end
//     is powered from a separate 9 V battery (galvanic separation maintained
//     through electrode high-impedance return paths only).
//
// Wire format (one sample per line):
//   D,<idx>,<raw>,<volts_milli>\n
//
//     D            - data record tag
//     idx          - 32-bit unsigned sample index since stream start
//     raw          - 12-bit ADC value, 0..4095
//     volts_milli  - estimated input voltage in millivolts (integer)
//
// Status / response records:
//   S,<key>,<value>\n   - status response
//   E,<message>\n       - error message
//   I,<message>\n       - info message
//
// Commands accepted from host (one per line, terminated by \n):
//   PING            - reply: I,PONG
//   START           - begin streaming
//   STOP            - stop streaming
//   STATUS          - reply with multiple S records
//   RATE <hz>       - set sample rate (50..2000 Hz, default 500)
//   ID              - reply: I,EOG-FW v1.0
//
// Design notes:
//   - 500 Hz default sample rate. EOG bandwidth is ~0.05..30 Hz so 500 Hz
//     gives >16x oversampling, leaving headroom for digital filtering and
//     post-hoc decimation. Higher rates are supported but USB CDC throughput
//     becomes the bottleneck above ~2 kHz with text framing.
//   - 12-bit ADC resolution with hardware averaging x4 to reduce per-sample
//     noise without significant latency cost. The Teensy 4.0 ADC is fast
//     enough that x4 averaging at 500 Hz uses a tiny fraction of CPU time.
//   - IntervalTimer used for sample timing instead of busy-waiting in loop().
//     The ISR only sets a flag; the actual ADC read happens in loop() so we
//     never block inside the interrupt.
//   - All buffers are statically allocated. No dynamic memory.
//   - Command parser uses a fixed-size line buffer with bounds checking.
//   - Architecture leaves room for additional channels: see kNumChannels.
// =============================================================================

#include <Arduino.h>
#include <IntervalTimer.h>

// ----------------------------- Configuration --------------------------------

constexpr uint8_t  kAdcPin             = A0;     // Teensy 4.0 pin 14
constexpr uint8_t  kAdcResolutionBits  = 12;     // 0..4095
constexpr uint8_t  kAdcAveraging       = 4;      // hardware averaging
constexpr uint16_t kDefaultSampleRateHz = 500;
constexpr uint16_t kMinSampleRateHz    = 50;
constexpr uint16_t kMaxSampleRateHz    = 2000;
constexpr uint32_t kSerialBaud         = 115200; // ignored on USB CDC, kept for clarity
constexpr uint16_t kAdcRefMillivolts   = 3300;   // 3.3 V reference
constexpr uint16_t kAdcMaxCount        = 4095;
constexpr size_t   kCmdBufferSize      = 64;
constexpr uint8_t  kNumChannels        = 1;      // bump to 2 when adding vertical channel

// ----------------------------- State ----------------------------------------

static IntervalTimer  gSampleTimer;
static volatile bool  gSampleDue       = false;
static volatile bool  gStreaming       = false;
static uint32_t       gSampleIndex     = 0;
static uint16_t       gSampleRateHz    = kDefaultSampleRateHz;
static uint32_t       gSampleIntervalUs = 1000000UL / kDefaultSampleRateHz;

static char           gCmdBuffer[kCmdBufferSize];
static size_t         gCmdLen          = 0;

// Forward declarations
static void onSampleTick();
static void startStreaming();
static void stopStreaming();
static void handleCommand(const char* cmd);
static void sendStatus();
static void sendInfo(const char* msg);
static void sendError(const char* msg);
static void readSerialCommands();
static bool parseUintArg(const char* s, uint32_t* out);

// ----------------------------- Setup ----------------------------------------

void setup() {
  Serial.begin(kSerialBaud);
  // USB CDC ignores baud, so do not block on Serial. Wait briefly for the
  // host to enumerate but never hang the firmware if no host is connected.
  uint32_t deadline = millis() + 1500;
  while (!Serial && millis() < deadline) { /* wait */ }

  pinMode(kAdcPin, INPUT);
  analogReadResolution(kAdcResolutionBits);
  analogReadAveraging(kAdcAveraging);
  // Pre-warm the ADC sample-and-hold so the first reads after START are stable.
  for (int i = 0; i < 8; i++) (void)analogRead(kAdcPin);

  sendInfo("EOG-FW v1.0 ready");
  sendInfo("Type START to begin streaming, STATUS for state");
}

// ----------------------------- Main loop ------------------------------------

void loop() {
  // Service incoming commands first so STOP is responsive even under load.
  readSerialCommands();

  if (gSampleDue) {
    // Atomic clear of the flag. On Teensy 4 single-byte writes are atomic
    // with respect to a 32-bit ARM core, but we use noInterrupts() to be safe
    // when this firmware is later extended with longer ISRs.
    noInterrupts();
    gSampleDue = false;
    interrupts();

    if (gStreaming) {
      uint16_t raw = (uint16_t)analogRead(kAdcPin);
      // Convert to millivolts using integer math: mV = raw * 3300 / 4095.
      // Done as uint32 to avoid overflow (raw * 3300 max = 13,513,500).
      uint16_t mv = (uint16_t)(((uint32_t)raw * kAdcRefMillivolts) / kAdcMaxCount);

      // Line-based CSV: D,<idx>,<raw>,<mv>
      // Built manually for speed. snprintf would also work but allocates a
      // larger stack frame than we need.
      char line[40];
      int n = snprintf(line, sizeof(line), "D,%lu,%u,%u\n",
                       (unsigned long)gSampleIndex, raw, mv);
      if (n > 0 && n < (int)sizeof(line)) {
        Serial.write((const uint8_t*)line, (size_t)n);
      }
      gSampleIndex++;
    }
  }
}

// ----------------------------- ISR ------------------------------------------

static void onSampleTick() {
  // Keep ISR minimal: just raise the flag. Actual work happens in loop().
  gSampleDue = true;
}

// ----------------------------- Stream control -------------------------------

static void startStreaming() {
  if (gStreaming) {
    sendInfo("Already streaming");
    return;
  }
  gSampleIndex = 0;
  gSampleDue   = false;
  gSampleIntervalUs = 1000000UL / gSampleRateHz;
  gStreaming = true;
  gSampleTimer.begin(onSampleTick, gSampleIntervalUs);
  sendInfo("Stream started");
}

static void stopStreaming() {
  if (!gStreaming) {
    sendInfo("Not streaming");
    return;
  }
  gSampleTimer.end();
  gStreaming = false;
  sendInfo("Stream stopped");
}

// ----------------------------- Command parser -------------------------------

static void readSerialCommands() {
  while (Serial.available() > 0) {
    int b = Serial.read();
    if (b < 0) break;
    char c = (char)b;
    if (c == '\r') continue;
    if (c == '\n') {
      gCmdBuffer[gCmdLen] = '\0';
      if (gCmdLen > 0) handleCommand(gCmdBuffer);
      gCmdLen = 0;
      continue;
    }
    if (gCmdLen + 1 < kCmdBufferSize) {
      gCmdBuffer[gCmdLen++] = c;
    } else {
      // Overflow - discard until newline.
      gCmdLen = 0;
      sendError("Command too long");
    }
  }
}

static int strieq(const char* a, const char* b) {
  while (*a && *b) {
    char ca = *a, cb = *b;
    if (ca >= 'a' && ca <= 'z') ca -= 32;
    if (cb >= 'a' && cb <= 'z') cb -= 32;
    if (ca != cb) return 0;
    a++; b++;
  }
  return *a == '\0' && *b == '\0';
}

static int strieqPrefix(const char* s, const char* prefix) {
  while (*prefix) {
    char cs = *s, cp = *prefix;
    if (cs == '\0') return 0;
    if (cs >= 'a' && cs <= 'z') cs -= 32;
    if (cp >= 'a' && cp <= 'z') cp -= 32;
    if (cs != cp) return 0;
    s++; prefix++;
  }
  return 1;
}

static void handleCommand(const char* cmd) {
  if (strieq(cmd, "PING")) {
    sendInfo("PONG");
    return;
  }
  if (strieq(cmd, "START")) {
    startStreaming();
    return;
  }
  if (strieq(cmd, "STOP")) {
    stopStreaming();
    return;
  }
  if (strieq(cmd, "STATUS")) {
    sendStatus();
    return;
  }
  if (strieq(cmd, "ID")) {
    sendInfo("EOG-FW v1.0");
    return;
  }
  if (strieqPrefix(cmd, "RATE ")) {
    uint32_t rate = 0;
    if (!parseUintArg(cmd + 5, &rate)) {
      sendError("RATE expects a positive integer");
      return;
    }
    if (rate < kMinSampleRateHz || rate > kMaxSampleRateHz) {
      sendError("RATE out of range");
      return;
    }
    bool wasStreaming = gStreaming;
    if (wasStreaming) stopStreaming();
    gSampleRateHz = (uint16_t)rate;
    gSampleIntervalUs = 1000000UL / gSampleRateHz;
    sendInfo("Rate updated");
    if (wasStreaming) startStreaming();
    return;
  }
  sendError("Unknown command");
}

static bool parseUintArg(const char* s, uint32_t* out) {
  if (!s || !*s) return false;
  uint32_t v = 0;
  bool any = false;
  while (*s) {
    if (*s < '0' || *s > '9') return false;
    v = v * 10 + (uint32_t)(*s - '0');
    any = true;
    s++;
  }
  if (!any) return false;
  *out = v;
  return true;
}

// ----------------------------- Reporting ------------------------------------

static void sendStatus() {
  char line[64];
  int n;

  n = snprintf(line, sizeof(line), "S,STREAMING,%d\n", gStreaming ? 1 : 0);
  Serial.write((const uint8_t*)line, (size_t)n);

  n = snprintf(line, sizeof(line), "S,RATE_HZ,%u\n", gSampleRateHz);
  Serial.write((const uint8_t*)line, (size_t)n);

  n = snprintf(line, sizeof(line), "S,CHANNELS,%u\n", kNumChannels);
  Serial.write((const uint8_t*)line, (size_t)n);

  n = snprintf(line, sizeof(line), "S,RES_BITS,%u\n", kAdcResolutionBits);
  Serial.write((const uint8_t*)line, (size_t)n);

  n = snprintf(line, sizeof(line), "S,VREF_MV,%u\n", kAdcRefMillivolts);
  Serial.write((const uint8_t*)line, (size_t)n);

  n = snprintf(line, sizeof(line), "S,SAMPLE_IDX,%lu\n", (unsigned long)gSampleIndex);
  Serial.write((const uint8_t*)line, (size_t)n);
}

static void sendInfo(const char* msg) {
  Serial.print("I,");
  Serial.println(msg);
}

static void sendError(const char* msg) {
  Serial.print("E,");
  Serial.println(msg);
}

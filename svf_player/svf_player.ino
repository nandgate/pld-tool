// svf_player.ino - minimal streaming SVF player for ONE JTAG device
// Target: Arduino Nano (ATmega328P, 2 KB RAM)
//
// Supported subset:
//   SIR / SDR  (length <= MAX_BITS; TDI, TDO, MASK sticky per spec; SMASK parsed+ignored)
//   RUNTEST    ([run_state] [n TCK] [t SEC] [MAXIMUM t SEC] [ENDSTATE s])
//   STATE      (goes to the LAST state listed; explicit paths are not honored)
//   ENDIR / ENDDR, FREQUENCY, TRST
//   HIR / TIR / HDR / TDR   (only length 0 accepted: single-device chain)
//
// Flow control (line at a time):
//   Arduino sends '>' when it is ready for ONE more line.
//   Host sends one line ending in '\n', then waits for the next '>'.
//   On error Arduino prints "E <line>: <msg>" and then '!' and stops.
//   (Define FLOW_XONXOFF to use XON/XOFF instead, e.g. with a terminal program.)
//
// WARNING: the Nano is 5 V. Level-shift TCK/TMS/TDI/TDO to the target's
// JTAG I/O voltage (3.3/2.5/1.8 V) or you may damage the target.

#include <avr/pgmspace.h>
#include <ctype.h>
#include <stdlib.h>
#include <string.h>

// ---------------- configuration ----------------
#define MAX_BITS   168                    // longest SIR/SDR (yours: 166)
#define MAX_BYTES  ((MAX_BITS + 7) / 8)   // 21
#define LINE_MAX   200                    // longest SVF line the host sends
#define TOK_MAX    20
#define BAUD       115200
// #define FLOW_XONXOFF

// JTAG pins, all on PORTD (Nano D2..D5). Keep them on one port for speed.
#define TCK_BIT 2   // D2
#define TMS_BIT 3   // D3
#define TDI_BIT 4   // D4
#define TDO_BIT 5   // D5 (input)
// #define TRST_PIN 6   // optional, active low

// ---------------- types (all declared before any function) ----------------
enum Tap : uint8_t {
  S_RESET, S_IDLE,
  S_DRSELECT, S_DRCAPTURE, S_DRSHIFT, S_DREXIT1, S_DRPAUSE, S_DREXIT2, S_DRUPDATE,
  S_IRSELECT, S_IRCAPTURE, S_IRSHIFT, S_IREXIT1, S_IRPAUSE, S_IREXIT2, S_IRUPDATE,
  TAP_NONE = 0xFF
};

enum Cmd : uint8_t { C_NONE, C_SIR, C_SDR, C_RUNTEST, C_STATE, C_ENDIR, C_ENDDR,
                     C_TRST, C_FREQ, C_PAD };
enum Field : uint8_t { F_NONE, F_TDI, F_TDO, F_MASK, F_SMASK };

struct ScanReg {                 // sticky values for IR or DR scans
  uint16_t len;
  uint8_t  tdi[MAX_BYTES];       // little-endian: bit 0 = first bit shifted
  uint8_t  mask[MAX_BYTES];
};

struct Stmt {                    // the statement currently being parsed
  Cmd      cmd;
  uint8_t  nArgs;                // words seen after the command keyword
  // SIR / SDR / HIR..TDR
  uint16_t len;
  Field    field;                // keyword waiting for its "( hex )"
  bool     gotTdi, gotTdo, gotMask;
  // RUNTEST
  uint8_t  runState, endState;
  bool     runGiven, endGiven, expectEnd, afterMax, havePending;
  double   pending;
  uint32_t clocks, minUs;
  // STATE / ENDIR / ENDDR / TRST / FREQUENCY
  uint8_t  stateArg;
  uint8_t  trstMode;             // 0 ON, 1 OFF, 2 Z, 3 ABSENT, 0xFF none
  double   freq;
  bool     haveFreq;
};

// TAP next-state table: tapNext[state][tms]
const uint8_t tapNext[16][2] PROGMEM = {
  /* RESET     */ { S_IDLE,      S_RESET     },
  /* IDLE      */ { S_IDLE,      S_DRSELECT  },
  /* DRSELECT  */ { S_DRCAPTURE, S_IRSELECT  },
  /* DRCAPTURE */ { S_DRSHIFT,   S_DREXIT1   },
  /* DRSHIFT   */ { S_DRSHIFT,   S_DREXIT1   },
  /* DREXIT1   */ { S_DRPAUSE,   S_DRUPDATE  },
  /* DRPAUSE   */ { S_DRPAUSE,   S_DREXIT2   },
  /* DREXIT2   */ { S_DRSHIFT,   S_DRUPDATE  },
  /* DRUPDATE  */ { S_IDLE,      S_DRSELECT  },
  /* IRSELECT  */ { S_IRCAPTURE, S_RESET     },
  /* IRCAPTURE */ { S_IRSHIFT,   S_IREXIT1   },
  /* IRSHIFT   */ { S_IRSHIFT,   S_IREXIT1   },
  /* IREXIT1   */ { S_IRPAUSE,   S_IRUPDATE  },
  /* IRPAUSE   */ { S_IRPAUSE,   S_IREXIT2   },
  /* IREXIT2   */ { S_IRSHIFT,   S_IRUPDATE  },
  /* IRUPDATE  */ { S_IDLE,      S_DRSELECT  },
};

// ---------------- globals (~450 bytes RAM incl. line buffer) ----------------
static uint8_t  tapState = S_RESET;
static uint16_t halfPeriodUs = 0;         // 0 = as fast as bit-banging allows

static ScanReg  irReg, drReg;
static uint8_t  tdoExp[MAX_BYTES], tdoGot[MAX_BYTES];
static uint8_t  endIR = S_IDLE, endDR = S_IDLE;
static uint8_t  rtRun = S_IDLE, rtEnd = S_IDLE;   // sticky RUNTEST states

static Stmt     cur;
static char     tok[TOK_MAX + 1];
static uint8_t  tokLen = 0;
static bool     inHex = false;            // inside "( ... )": may span lines
static uint8_t *hexDst = nullptr;         // nullptr = parse and discard
static uint8_t  hexNibbles = 0;

static char     line[LINE_MAX + 1];
static uint8_t  lineLen = 0;
static uint16_t lineNo = 0;
static bool     halted = false;

// ---------------- error reporting ----------------
static bool failTok(const __FlashStringHelper *msg, const char *detail) {
  if (!halted) {
    Serial.print(F("\nE "));
    Serial.print(lineNo);
    Serial.print(F(": "));
    Serial.print(msg);
    if (detail) { Serial.print(F(" '")); Serial.print(detail); Serial.print('\''); }
    Serial.println();
  }
  halted = true;
  return false;
}
static bool fail(const __FlashStringHelper *msg) { return failTok(msg, nullptr); }

static void printHex(const uint8_t *v, uint16_t bits) {
  for (int16_t n = (int16_t)((bits + 3) / 4) - 1; n >= 0; n--)
    Serial.print((v[n >> 1] >> ((n & 1) * 4)) & 0xF, HEX);
}

// ---------------- flow control ----------------
static void signalReady() {
#ifdef FLOW_XONXOFF
  Serial.write(0x11);            // XON
#else
  Serial.write('>');
#endif
}
static void signalBusy() {
#ifdef FLOW_XONXOFF
  Serial.write(0x13);            // XOFF (the 64-byte RX buffer absorbs bytes in flight)
#endif
}

// ---------------- JTAG bit-bang ----------------
static inline void pinWrite(uint8_t bit, uint8_t v) {
  if (v) PORTD |= _BV(bit); else PORTD &= ~_BV(bit);
}

// One TCK cycle. TDO is sampled before the rising edge (target drives it
// on the falling edge); TMS/TDI are sampled by the target on the rising edge.
static uint8_t clockBit(uint8_t tms, uint8_t tdi) {
  pinWrite(TMS_BIT, tms);
  pinWrite(TDI_BIT, tdi);
  uint8_t tdo = (PIND >> TDO_BIT) & 1;
  PORTD |= _BV(TCK_BIT);
  if (halfPeriodUs) delayMicroseconds(halfPeriodUs);
  PORTD &= ~_BV(TCK_BIT);
  if (halfPeriodUs) delayMicroseconds(halfPeriodUs);
  tapState = pgm_read_byte(&tapNext[tapState][tms ? 1 : 0]);
  return tdo;
}

static void tapReset() {         // works from any (even unknown) state
  for (uint8_t i = 0; i < 5; i++) clockBit(1, 0);
  tapState = S_RESET;
}

// Shortest TMS path from tapState to target (BFS over the 16-state TAP).
static void gotoState(uint8_t target) {
  if (target == S_RESET) { tapReset(); return; }
  if (tapState == target) return;
  uint8_t prev[16], via[16], queue[16], head = 0, tail = 0;
  memset(prev, 0xFF, sizeof prev);
  prev[tapState] = tapState;
  queue[tail++] = tapState;
  while (head < tail) {
    uint8_t s = queue[head++];
    if (s == target) break;
    for (uint8_t t = 0; t < 2; t++) {
      uint8_t n = pgm_read_byte(&tapNext[s][t]);
      if (prev[n] == 0xFF) { prev[n] = s; via[n] = t; queue[tail++] = n; }
    }
  }
  uint8_t path[16], len = 0;
  for (uint8_t s = target; s != tapState; s = prev[s]) path[len++] = via[s];
  while (len) clockBit(path[--len], 0);
}

static inline uint8_t getBit(const uint8_t *v, uint16_t i) {
  return (v[i >> 3] >> (i & 7)) & 1;
}

// Shift r.len bits LSB first; last bit leaves Shift via TMS=1 (-> Exit1).
static bool doScan(bool ir, ScanReg &r, bool checkTdo) {
  bool ok = true;
  if (r.len) {
    gotoState(ir ? S_IRSHIFT : S_DRSHIFT);
    memset(tdoGot, 0, sizeof tdoGot);
    for (uint16_t i = 0; i < r.len; i++) {
      uint8_t got = clockBit(i == r.len - 1, getBit(r.tdi, i));
      if (got) tdoGot[i >> 3] |= 1 << (i & 7);
      if (checkTdo && getBit(r.mask, i) && got != getBit(tdoExp, i)) ok = false;
    }
  }
  gotoState(ir ? endIR : endDR);   // via Update to IDLE, or straight to Pause
  return ok;
}

// ---------------- hex vectors ----------------
static int8_t hexVal(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  c |= 0x20;
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  return -1;
}

static void hexBegin(uint8_t *dst) {
  hexDst = dst;
  hexNibbles = 0;
  if (dst) memset(dst, 0, MAX_BYTES);
}

// Text is MSB first; shift each nibble in at the bottom of the LE array.
static void hexDigit(uint8_t nib) {
  if (++hexNibbles > MAX_BYTES * 2) { fail(F("hex value longer than MAX_BITS")); return; }
  if (!hexDst) return;
  for (uint8_t i = MAX_BYTES - 1; i > 0; i--)
    hexDst[i] = (hexDst[i] << 4) | (hexDst[i - 1] >> 4);
  hexDst[0] = (hexDst[0] << 4) | nib;
}

// ---------------- keyword helpers ----------------
static bool kw(const char *t, PGM_P k) { return strcasecmp_P(t, k) == 0; }

static uint8_t parseStable(const char *t) {
  if (kw(t, PSTR("IDLE")))    return S_IDLE;
  if (kw(t, PSTR("RESET")))   return S_RESET;
  if (kw(t, PSTR("DRPAUSE"))) return S_DRPAUSE;
  if (kw(t, PSTR("IRPAUSE"))) return S_IRPAUSE;
  return TAP_NONE;
}

static bool parseNumber(const char *t, double *out) {
  char *e;
  *out = strtod(t, &e);           // handles 1, 0.5, 1.0E-03 ...
  return e != t && *e == 0;
}

// ---------------- statement parser ----------------
static void startCmd(const char *t) {
  memset(&cur, 0, sizeof cur);
  cur.stateArg = TAP_NONE;
  cur.trstMode = 0xFF;
  if      (kw(t, PSTR("SIR")))       cur.cmd = C_SIR;
  else if (kw(t, PSTR("SDR")))       cur.cmd = C_SDR;
  else if (kw(t, PSTR("RUNTEST")))   cur.cmd = C_RUNTEST;
  else if (kw(t, PSTR("STATE")))     cur.cmd = C_STATE;
  else if (kw(t, PSTR("ENDIR")))     cur.cmd = C_ENDIR;
  else if (kw(t, PSTR("ENDDR")))     cur.cmd = C_ENDDR;
  else if (kw(t, PSTR("TRST")))      cur.cmd = C_TRST;
  else if (kw(t, PSTR("FREQUENCY"))) cur.cmd = C_FREQ;
  else if (kw(t, PSTR("HIR")) || kw(t, PSTR("TIR")) ||
           kw(t, PSTR("HDR")) || kw(t, PSTR("TDR"))) cur.cmd = C_PAD;
  else failTok(F("unsupported command"), t);
}

static void scanWord(const char *t) {           // SIR / SDR / HIR..TDR
  if (cur.nArgs == 1) {
    char *e;
    unsigned long n = strtoul(t, &e, 10);
    if (e == t || *e)                 { failTok(F("bad length"), t); return; }
    if (cur.cmd == C_PAD && n != 0)   { fail(F("HIR/TIR/HDR/TDR must be 0 (single device)")); return; }
    if (n > MAX_BITS)                 { fail(F("scan longer than MAX_BITS")); return; }
    cur.len = n;
  }
  else if (kw(t, PSTR("TDI")))   cur.field = F_TDI;
  else if (kw(t, PSTR("TDO")))   cur.field = F_TDO;
  else if (kw(t, PSTR("MASK")))  cur.field = F_MASK;
  else if (kw(t, PSTR("SMASK"))) cur.field = F_SMASK;
  else failTok(F("expected TDI/TDO/MASK/SMASK"), t);
}

static void runtestWord(const char *t) {
  if (cur.expectEnd) {
    cur.expectEnd = false;
    cur.endState = parseStable(t);
    cur.endGiven = true;
    if (cur.endState == TAP_NONE) failTok(F("bad ENDSTATE"), t);
    return;
  }
  if (kw(t, PSTR("ENDSTATE"))) { cur.expectEnd = true; return; }
  if (kw(t, PSTR("MAXIMUM")))  { cur.afterMax = true;  return; }   // limit is ignored
  if (kw(t, PSTR("TCK"))) {
    if (!cur.havePending) { fail(F("TCK without count")); return; }
    cur.clocks = (uint32_t)cur.pending;
    cur.havePending = false;
    return;
  }
  if (kw(t, PSTR("SCK"))) { fail(F("SCK not supported")); return; }
  if (kw(t, PSTR("SEC"))) {
    if (!cur.havePending) { fail(F("SEC without time")); return; }
    if (!cur.afterMax) cur.minUs = (uint32_t)(cur.pending * 1e6 + 0.5);
    cur.havePending = false;
    return;
  }
  uint8_t s = parseStable(t);
  if (s != TAP_NONE) {
    if (cur.nArgs != 1) { fail(F("run_state must come first")); return; }
    cur.runState = s;
    cur.runGiven = true;
    return;
  }
  if (!parseNumber(t, &cur.pending)) { failTok(F("bad RUNTEST argument"), t); return; }
  cur.havePending = true;
}

static void onWord(const char *t) {
  if (cur.cmd == C_NONE) { startCmd(t); return; }
  cur.nArgs++;
  switch (cur.cmd) {
    case C_SIR: case C_SDR: case C_PAD: scanWord(t); break;
    case C_RUNTEST: runtestWord(t); break;
    case C_STATE:                       // keep only the last state named
      cur.stateArg = parseStable(t);
      break;
    case C_ENDIR: case C_ENDDR:
      cur.stateArg = parseStable(t);
      if (cur.stateArg == TAP_NONE) failTok(F("bad end state"), t);
      break;
    case C_TRST:
      if      (kw(t, PSTR("ON")))     cur.trstMode = 0;
      else if (kw(t, PSTR("OFF")))    cur.trstMode = 1;
      else if (kw(t, PSTR("Z")))      cur.trstMode = 2;
      else if (kw(t, PSTR("ABSENT"))) cur.trstMode = 3;
      else failTok(F("bad TRST mode"), t);
      break;
    case C_FREQ:
      if (kw(t, PSTR("HZ"))) break;
      if (!parseNumber(t, &cur.freq)) { failTok(F("bad FREQUENCY"), t); break; }
      cur.haveFreq = true;
      break;
    default: break;
  }
}

static void onHexBegin() {
  if (cur.cmd != C_SIR && cur.cmd != C_SDR && cur.cmd != C_PAD) { fail(F("unexpected '('")); return; }
  if (cur.field == F_NONE) { fail(F("'(' without TDI/TDO/MASK/SMASK")); return; }
  ScanReg &r = (cur.cmd == C_SIR) ? irReg : drReg;
  uint8_t *dst = nullptr;
  if (cur.cmd != C_PAD) {
    switch (cur.field) {
      case F_TDI:  dst = r.tdi;  cur.gotTdi  = true; break;
      case F_TDO:  dst = tdoExp; cur.gotTdo  = true; break;
      case F_MASK: dst = r.mask; cur.gotMask = true; break;
      default: break;                   // SMASK: parsed, ignored
    }
  }
  cur.field = F_NONE;
  hexBegin(dst);
}

static void reportMismatch(const ScanReg &r) {
  fail(F("TDO mismatch"));
  Serial.print(F("  exp  ")); printHex(tdoExp, r.len); Serial.println();
  Serial.print(F("  got  ")); printHex(tdoGot, r.len); Serial.println();
  Serial.print(F("  mask ")); printHex(r.mask, r.len); Serial.println();
}

static void execRuntest() {
  if (cur.havePending) { fail(F("number without TCK or SEC")); return; }
  if (cur.runGiven) rtRun = cur.runState;
  if (cur.endGiven) rtEnd = cur.endState;
  else if (cur.runGiven) rtEnd = cur.runState;   // end defaults to run_state
  gotoState(rtRun);
  uint8_t tms = (rtRun == S_RESET);    // TMS that keeps the TAP where it is
  uint32_t t0 = micros();
  for (uint32_t i = 0; i < cur.clocks; i++) clockBit(tms, 0);
  // Keep TCK running for the whole minimum time: many parts need the clocks.
  while ((uint32_t)(micros() - t0) < cur.minUs) clockBit(tms, 0);
  gotoState(rtEnd);
}

static void onEnd() {
  switch (cur.cmd) {
    case C_NONE: break;                       // empty statement
    case C_SIR: case C_SDR: {
      bool ir = (cur.cmd == C_SIR);
      ScanReg &r = ir ? irReg : drReg;
      if (cur.nArgs == 0) { fail(F("missing length")); break; }
      if (cur.len != r.len) {                 // length changed: TDI required, MASK resets
        if (!cur.gotTdi) { fail(F("TDI required when length changes")); break; }
        if (!cur.gotMask) memset(r.mask, 0xFF, MAX_BYTES);
        r.len = cur.len;
      }
      if (!doScan(ir, r, cur.gotTdo)) reportMismatch(r);
      break;
    }
    case C_RUNTEST: execRuntest(); break;
    case C_STATE:
      if (cur.stateArg == TAP_NONE) { fail(F("STATE must end in a stable state")); break; }
      gotoState(cur.stateArg);
      break;
    case C_ENDIR: if (cur.nArgs == 1) endIR = cur.stateArg; else fail(F("ENDIR needs one state")); break;
    case C_ENDDR: if (cur.nArgs == 1) endDR = cur.stateArg; else fail(F("ENDDR needs one state")); break;
    case C_TRST:
#ifdef TRST_PIN
      if (cur.trstMode == 0) { pinMode(TRST_PIN, OUTPUT); digitalWrite(TRST_PIN, LOW); }
      if (cur.trstMode == 1) { pinMode(TRST_PIN, OUTPUT); digitalWrite(TRST_PIN, HIGH); }
      if (cur.trstMode == 2) pinMode(TRST_PIN, INPUT);
#else
      if (cur.trstMode == 0) fail(F("TRST ON but no TRST pin configured"));
#endif
      break;
    case C_FREQ:
      if (!cur.haveFreq || cur.freq <= 0) { halfPeriodUs = 0; break; }
      {
        double hp = 500000.0 / cur.freq;    // half period in us
        halfPeriodUs = hp < 1 ? 0 : (hp > 16383 ? 16383 : (uint16_t)hp);
      }
      break;
    case C_PAD: break;                        // length 0 already checked
  }
  cur.cmd = C_NONE;
}

// ---------------- tokenizer (one buffered line at a time) ----------------
static void flushTok() {
  if (!tokLen || halted) { tokLen = 0; return; }
  tok[tokLen] = 0;
  tokLen = 0;
  onWord(tok);
}

static void feedLine(const char *s) {
  for (; *s && !halted; s++) {
    char c = *s;
    if (inHex) {
      if (c == ')') { inHex = false; continue; }
      int8_t nib = hexVal(c);
      if (nib >= 0) hexDigit(nib);
      else if (!isspace(c)) fail(F("bad hex digit"));
      continue;
    }
    if (c == '!' || (c == '/' && s[1] == '/')) break;      // comment to end of line
    if (isalnum(c) || c == '.' || c == '+' || c == '-' || c == '_') {
      if (tokLen >= TOK_MAX) { fail(F("token too long")); return; }
      tok[tokLen++] = c;
      continue;
    }
    flushTok();
    if (halted) return;
    if (c == '(')      { onHexBegin(); inHex = !halted; }
    else if (c == ';') onEnd();
    else if (!isspace(c)) fail(F("unexpected character"));
  }
  flushTok();                     // end of line ends a word (statements may continue)
}

// ---------------- setup / loop ----------------
void setup() {
  DDRD  |= _BV(TCK_BIT) | _BV(TMS_BIT) | _BV(TDI_BIT);
  DDRD  &= ~_BV(TDO_BIT);
  PORTD |= _BV(TDO_BIT);          // pull-up: TDO floats outside Shift states
  PORTD &= ~_BV(TCK_BIT);
  memset(irReg.mask, 0xFF, MAX_BYTES);
  memset(drReg.mask, 0xFF, MAX_BYTES);

  Serial.begin(BAUD);
  tapReset();
  Serial.println(F("SVF player ready"));
  signalReady();
}

void loop() {
  if (halted) return;
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\r') continue;
    if (c != '\n') {
      if (lineLen >= LINE_MAX) { lineNo++; fail(F("line too long (raise LINE_MAX)")); Serial.write('!'); return; }
      line[lineLen++] = c;
      continue;
    }
    line[lineLen] = 0;
    lineLen = 0;
    lineNo++;
    signalBusy();
    feedLine(line);
    if (halted) { Serial.write('!'); return; }
    signalReady();
  }
}

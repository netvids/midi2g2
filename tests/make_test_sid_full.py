"""Builds a public-domain test SID (PSID v2) that uses the SID features the accuracy levels read: Ode to Joy
(Beethoven) with
  voice 1: melody, pulse with a different pulse width per phrase, some saw notes, noise attacks, a PWM sweep,
           routed through a low-pass filter whose cutoff rises over every 4 bars;
  voice 2: frame-rate arpeggios (C G F C, then Am Em F G), ring-modulated by voice 1 in the second pass;
  voice 3: saw bass on beats 1 and 3 with noise snares on 2 and 4 and short noise hats on the off-beats,
           hard-synced to voice 2 in the second pass.
The player is a register stream: every frame it copies a list of (register, value) pairs to the SID, so any register
behaviour can be written here in Python. Used to test the accuracy levels end to end."""
import struct
CLOCK = 985248.0
Q = 24                                                # frames per beat (125.3 BPM at 50.12 Hz)
def hz(n): return 440 * 2 ** ((n - 69) / 12)
def sf(n): return round(hz(n) * 16777216 / CLOCK)
E, F, G, D, C = 76, 77, 79, 74, 72
mel = [(E, Q), (E, Q), (F, Q), (G, Q), (G, Q), (F, Q), (E, Q), (D, Q), (C, Q), (C, Q), (D, Q), (E, Q), (E, Q + Q // 2), (D, Q // 2), (D, Q), (None, Q),
       (E, Q), (E, Q), (F, Q), (G, Q), (G, Q), (F, Q), (E, Q), (D, Q), (C, Q), (C, Q), (D, Q), (E, Q), (D, Q + Q // 2), (C, Q // 2), (C, Q), (None, Q)]
CHORDS = ([(60, 64, 67), (55, 59, 62), (53, 57, 60), (60, 64, 67)] * 2,           # one chord per 4 beats, per pass
          [(57, 60, 64), (52, 55, 59), (53, 57, 60), (55, 59, 62)] * 2)
BASS = ([48, 43, 41, 48] * 2, [45, 40, 41, 43] * 2)
BEATS = 32; PASS = BEATS * Q
frames = [dict() for _ in range(2 * PASS)]               # frame -> {register: value}, two passes = one loop
def w(f, reg, val):
    if 0 <= f < len(frames): frames[f][reg] = val & 255

for p in range(2):
    base = p * PASS
    # voice 1: melody (registers $00-$06)
    t = base
    for i, (n, d) in enumerate(mel):
        if n is None: w(t, 0x04, 0x40); t += d; continue
        phrase = (i // 8) % 4
        wave = 0x20 if phrase == 2 and i % 2 else 0x40                       # some saw notes in the third phrase
        pw = (0x200, 0x800, 0x400, 0x800)[phrase]
        w(t, 0x00, sf(n)); w(t, 0x01, sf(n) >> 8); w(t, 0x02, pw); w(t, 0x03, pw >> 8)
        if i % 4 == 1:                                                       # noise attack: 2 frames of noise first
            w(t, 0x04, 0x80); w(t + 1, 0x04, 0x81); w(t + 3, 0x04, wave | 1)
        else:
            w(t, 0x04, wave); w(t + 1, 0x04, wave | 1)
        if phrase == 3:                                                      # PWM sweep inside the note
            for k in range(2, d - 1): v = pw + 48 * k; w(t + k, 0x02, v); w(t + k, 0x03, v >> 8)
        w(t + d - 2, 0x04, wave)                                             # gate off just before the next note
        t += d
    # voice 2: arpeggio chords (registers $07-$0D), one gate per chord, the pitch changes every frame
    for c, ch in enumerate(CHORDS[p]):
        t0 = base + c * 4 * Q
        wave = 0x14 if p else 0x10                                           # triangle; ring modulated in pass 2
        w(t0, 0x0B, wave); w(t0 + 1, 0x0B, wave | 1)
        for k in range(4 * Q):
            n = ch[k % 3]; w(t0 + k, 0x07, sf(n - 12)); w(t0 + k, 0x08, sf(n - 12) >> 8)
        w(t0 + 4 * Q - 2, 0x0B, wave)
    # voice 3: bass + noise drums (registers $0E-$14)
    for b in range(BEATS):
        t0 = base + b * Q
        if b % 2 == 0:                                                       # bass on beats 1 and 3
            n = BASS[p][b // 4]; wave = 0x22 if p else 0x20                     # hard sync to voice 2 in pass 2
            w(t0, 0x0E, sf(n)); w(t0, 0x0F, sf(n) >> 8); w(t0, 0x12, wave); w(t0 + 1, 0x12, wave | 1); w(t0 + Q - 3, 0x12, wave)
        else:                                                                # snare: 3 frames of mid noise
            w(t0, 0x0F, 0x30); w(t0, 0x0E, 0); w(t0, 0x12, 0x80); w(t0 + 1, 0x12, 0x81); w(t0 + 4, 0x12, 0x80)
        h = t0 + Q // 2                                                      # hat on the off-beat: 1 frame of high noise
        w(h, 0x0F, 0xA0); w(h, 0x0E, 0); w(h, 0x12, 0x80); w(h + 1, 0x12, 0x81); w(h + 2, 0x12, 0x80)
    # filter: voice 1 through a resonant low-pass whose cutoff rises over every 4 bars
    for f in range(PASS):
        if f % 4 == 0:
            cut = 0x100 + (f % (16 * Q)) * 0x600 // (16 * Q)
            w(base + f, 0x15, cut & 7); w(base + f, 0x16, cut >> 3)
    w(base, 0x17, 0x81); w(base, 0x18, 0x1F)                                 # resonance 8, voice 1 filtered; LP, volume 15

# the stream: per frame [count, reg, val, reg, val, ...]; 0xFF = back to the start (loop)
stream = bytearray()
for fr in frames:
    stream.append(len(fr))
    for reg in sorted(fr): stream += bytes((reg, fr[reg]))
stream.append(0xFF)

P, CNT = 0xFB, 0xFD
BASE = 0x1000
def sta(a): return [0x8D, a & 255, a >> 8]
prog = [('label', 'init'), 0xA9, 0x09] + sta(0xD405) + sta(0xD40C) + sta(0xD413) + [0xA9, 0xA0] + sta(0xD406) + sta(0xD40D) + sta(0xD414) + [
    ('label', 'reset'), 0xA9, ('lo', 'stream'), 0x85, P, 0xA9, ('hi', 'stream'), 0x85, P + 1, 0x60,
    ('label', 'play'), 0xA0, 0x00, 0xB1, P, 0xC9, 0xFF, 0xD0, ('rel', 'go'), 0x20, ('abs', 'reset'), 0x4C, ('abs', 'play'),
    ('label', 'go'), 0x85, CNT, 0xC8,
    ('label', 'lp'), 0xA5, CNT, 0xF0, ('rel', 'fin'), 0xB1, P, 0xAA, 0xC8, 0xB1, P, 0x9D, 0x00, 0xD4, 0xC8, 0xC6, CNT, 0x4C, ('abs', 'lp'),
    ('label', 'fin'), 0x98, 0x18, 0x65, P, 0x85, P, 0xA5, P + 1, 0x69, 0x00, 0x85, P + 1, 0x60,
    ('label', 'stream')]
labels = {}; pc = BASE
for it in prog:
    if isinstance(it, tuple):
        if it[0] == 'label': labels[it[1]] = pc
        else: pc += 2 if it[0] == 'abs' else 1
    else: pc += 1
code = bytearray(); pc = BASE
for it in prog:
    if isinstance(it, tuple):
        kind, name = it
        if kind == 'label': continue
        if kind == 'abs': code += struct.pack('<H', labels[name]); pc += 2
        elif kind == 'lo': code.append(labels[name] & 255); pc += 1
        elif kind == 'hi': code.append(labels[name] >> 8); pc += 1
        else: off = labels[name] - (pc + 1); assert -128 <= off <= 127; code.append(off & 255); pc += 1
    else: code.append(it); pc += 1
code += stream
assert BASE + len(code) < 0xD000
def txt(s): return s.encode() + bytes(32 - len(s))
hdr = b'PSID' + struct.pack('>HHHHHHH', 2, 0x7C, 0, labels['init'], labels['play'], 1, 1) + struct.pack('>I', 0) + txt('Ode to Joy full (test)') + txt('L. van Beethoven') + txt('public domain') + struct.pack('>H', 0x0014) + bytes(4)
assert len(hdr) == 0x7C
open('Ode to Joy full test.sid', 'wb').write(hdr + struct.pack('<H', BASE) + bytes(code)); print('sid bytes', len(hdr) + 2 + len(code))

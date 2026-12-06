"""Accuracy levels 3 and 4 for SID files: lanes that make a SID-voice slot follow the tune's own registers.

Level 3 (per note and 4 times per bar):
  - waveform per note (triangle, saw, pulse, mixed, noise), switched by a signal-controlled Mux8-1;
  - pulse width per note (or fixed to the tune's value when it does not change);
  - filter cutoff 4 times per bar, from a lane in the FX area that has its own copy of the master clock;
  - resonance, filter type (low / band / high pass) and whether the voice goes through the filter: the tune's
    most-used setting, fixed;
  - noise attacks: when most notes start with a short burst of noise, every note does;
  - the amp envelope: the ADSR the voice uses most at its note starts, as G2 envelope times (all 8 variations).
Level 4 adds:
  - cutoff every step when it moves faster than 4 times per bar (smooth sweeps), pulse width every step when it
    moves inside notes (PWM);
  - ring modulation and hard sync: the partner voice's pitch (voice 1 <- voice 3, 2 <- 1, 3 <- 2) plays in the same
    slot on a square-wave oscillator that ring-modulates the triangle (as the SID does) or resets the oscillator.

Lanes only appear when the tune uses what they carry, so a level costs only what that tune needs.
Per-note lanes advance on each note's trigger (delayed 2.5 ms so the step is taken after the restart), so their
length follows the number of notes; per-step and 4-per-bar lanes follow the clock like the note sequencers.
All lanes are 16-step SeqLev / SeqNote chains: 3 module outputs each, the unit of the area budgets.
Chain mode (chainslots.py) uses the same lanes per chain slot; there the cutoff lane runs at step rate (each 4-per-bar
value held for 4 steps) on a delayed copy of the step clock, restarted by the bus pulse like the note sequencers.
The web page has a matching port of this file that writes identical patches."""
import math
from g2lib import *
from sid import ATTACK_MS, DECAY_MS

LEVELS = [(1, 'Standard'), (2, 'Arpeggio chords'), (3, 'Filter, waveform and pulse width'), (4, 'Sweeps, ring mod and sync')]
W_TRI, W_SAW, W_PULSE, W_MIXED, W_NOISE, W_RING, W_SSAW, W_SPULSE = range(8)       # Mux8-1 inputs 1-8
WAVE_NAMES = ('triangle', 'saw', 'pulse', 'mixed', 'noise', 'ring-mod triangle', 'synced saw', 'synced pulse')
REST = 0
ENV_A = [8, 17, 22, 25, 29, 32, 34, 36, 38, 47, 55, 61, 64, 79, 87, 95]          # EnvADSR values for sid.ATTACK_MS (g2lib.env_time)
ENV_D = [15, 25, 31, 35, 39, 43, 45, 47, 49, 60, 69, 76, 79, 97, 106, 114]       # ... for sid.DECAY_MS (decay and release)
def env_raw(ad, sr):
    """SID attack/decay and sustain/release registers -> (Attack, Decay, Sustain, Release) of a G2 EnvADSR."""
    return (ENV_A[ad >> 4], ENV_D[ad & 15], int(round((sr >> 4) * 127 / 15)), ENV_D[sr & 15])
QUARTER = 4                                     # slow lanes: one value every 4 grid steps (4 per bar)

def wave_class(ctrl, ring_ok):
    w = ctrl & 0xF0
    if w & 0x80 and not w & 0x70: return W_NOISE
    if w == 0x10: return W_RING if ring_ok and ctrl & 4 else W_TRI
    if w == 0x20: return W_SSAW if ring_ok and ctrl & 2 else W_SAW
    if w == 0x40: return W_SPULSE if ring_ok and ctrl & 2 else W_PULSE
    if w & 0x40 and w & 0x30: return W_MIXED
    if w == 0x30: return W_MIXED
    return W_TRI

def cutoff_hz(c):
    """SID cutoff register (0-2047) -> Hz, a 6581-like curve (about 220 Hz to 17 kHz)."""
    return 220 * 2 ** (c / 2047 * 6.3)

def wave_raw(k): return 64 + 8 * k + 4                       # bipolar SeqLev value in the middle of Mux8-1 input k+1
def pw_raw(duty): return int(max(1, min(127, round(128 * (1 - duty)))))   # pulse comparator level for a duty cycle
def res_raw(r): return int(min(127, r * 5))
def mode(xs):
    c = {}
    for x in xs: c[x] = c.get(x, 0) + 1
    return max(sorted(c), key=lambda k: c[k]) if c else None

# ---------------------------------------------------------------- reading the lanes from the registers
def analyse(R, v, steps, spb, sec0, level, loop=True):
    """R: info['regs'] of a SID file; v: the voice (0-2); steps: [(note, trig)] of the whole slot; sec0: first beat of
    the section. -> lane plan for the slot, or None when the voice does nothing the lanes could add."""
    F, G = R['frames'], R['regs']; nf = len(F); spf = R['beat'] / 100 / spb          # frames per grid step
    fr = lambda i: min(nf - 1, max(0, int(round(R['t0'] + (sec0 + i / spb) * R['beat'] / 100))))
    p = (v + 2) % 3                                                                    # ring / sync source
    trigs = [i for i, (n, t) in enumerate(steps) if t]
    if not trigs: return None
    ends = trigs[1:] + [len(steps)]
    notes = []                              # per trig: (step, first pitched frame, frames of noise before it)
    for i, j in zip(trigs, ends):
        f0 = fr(i); f = max(0, f0 - 1); lim = min(nf, f0 + max(2, int(spf * (j - i))) + 1); noise = 0; pf = None
        while f < lim:
            c = F[f][v][1]
            if c & 1 and c & 0x70 and not (c & 0x80 and not c & 0x70): pf = f; break
            if c & 1 and c & 0x80: noise += 1
            f += 1
        notes.append((i, pf if pf is not None else f0, noise if pf is not None else 0))
    sample = lambda pf: F[min(nf - 1, pf + 1)][v][1] if F[min(nf - 1, pf + 1)][v][1] & 0xF0 else F[pf][v][1]
    full = [wave_class(sample(pf), True) for i, pf, nz in notes]
    ring = level >= 4 and any(k in (W_RING, W_SSAW, W_SPULSE) for k in full)
    waves = full if ring else [wave_class(sample(pf), False) for i, pf, nz in notes]
    L = dict(voice=v, partner=p, trigs=trigs, loop=loop, ring=ring, waves=waves, level=level)
    L['wave'] = 'lane' if len(set(waves)) > 1 else waves[0]
    e = mode(F[pf][v][2] << 8 | F[pf][v][3] for i, pf, nz in notes)               # the ADSR used most at the note starts
    L['adsr'] = (e >> 8, e & 255)
    # pulse width
    pulse = any(k in (W_PULSE, W_MIXED, W_SPULSE) for k in waves)
    L['pw'] = None
    if pulse:
        duty_at = lambda f: G[f][0][v] / 4096
        pw_note = [duty_at(min(nf - 1, pf + 1)) for i, pf, nz in notes]
        pw_step = [duty_at(fr(i)) for i in range(len(steps))]
        inside = max((max(pw_step[i:j]) - min(pw_step[i:j]) for i, j in zip(trigs, ends) if j > i), default=0)
        if level >= 4 and inside > 0.05: L['pw'] = 'step'; L['pw_step'] = [pw_raw(d) for d in pw_step]
        elif max(pw_note) - min(pw_note) > 0.04: L['pw'] = 'note'; L['pw_note'] = [pw_raw(d) for d in pw_note]
        else: L['pw'] = pw_raw(sorted(pw_note)[len(pw_note) // 2])
    # filter
    sounding = [i for i, (n, t) in enumerate(steps) if n != REST]
    routed = sum((G[fr(i)][2] >> v) & 1 for i in sounding)
    L['filtered'] = bool(sounding) and routed * 2 > len(sounding)
    if L['filtered']:
        on = [i for i in sounding if (G[fr(i)][2] >> v) & 1]
        L['res'] = res_raw(mode(G[fr(i)][2] >> 4 for i in on))
        m = mode((G[fr(i)][3] >> 4) & 7 for i in on) or 1
        L['modes'] = (bool(m & 1), bool(m & 2), bool(m & 4))
        cut_step = [filter_freq(cutoff_hz(G[fr(i)][1])) for i in range(len(steps))]
        nq = len(steps) // QUARTER
        cut_q = [cut_step[QUARTER * q] for q in range(nq)]
        within = max((max(cut_step[QUARTER * q:QUARTER * q + QUARTER]) - min(cut_step[QUARTER * q:QUARTER * q + QUARTER]) for q in range(nq)), default=0)
        if level >= 4 and within > 2: L['cut'] = 'step'; L['cut_step'] = cut_step
        elif max(cut_q, default=0) - min(cut_q, default=0) > 2: L['cut'] = 'quarter'; L['cut_q'] = cut_q
        else: L['cut'] = mode(cut_step[i] for i in on)
    # noise attacks
    nz = [n for i, pf, n in notes if n]
    L['attack'] = int(round(sorted(nz)[len(nz) // 2] * 1000 / R['fps'])) if len(nz) * 10 >= 3 * len(notes) else None
    if ring:
        L['partner_step'] = []
        for i in range(len(steps)):
            fq = F[fr(i)][p][0] * R['clock'] / 16777216
            L['partner_step'].append(int(min(127, max(5, round(69 + 12 * math.log2(fq / 440))))) if fq >= 8 else 5)
    return L

def describe(L):
    """One line for the report: what this slot follows."""
    if not L: return ''
    out = ['waveform per note' if L['wave'] == 'lane' else f"{WAVE_NAMES[L['wave']]} wave"]
    if L['pw'] == 'note': out.append('pulse width per note')
    elif L['pw'] == 'step': out.append('pulse width every step')
    elif L['pw'] is not None: out.append('the tune\'s pulse width')
    if L['filtered']:
        out.append({'quarter': 'filter cutoff 4x per bar', 'step': 'filter cutoff every step'}.get(L['cut'], 'the tune\'s filter cutoff')
                   + ', ' + '/'.join(n for n, on in zip(('low', 'band', 'high'), L['modes']) if on) + ' pass')
    else: out.append('no filter')
    ad, sr = L['adsr']
    out.append(f"the tune's envelope (A {ATTACK_MS[ad >> 4]} ms, D {DECAY_MS[ad & 15]} ms, S {sr >> 4}/15, R {DECAY_MS[sr & 15]} ms)")
    if L['attack']: out.append(f"noise attacks ({L['attack']} ms)")
    if L['ring']: out.append(f"ring mod / sync from voice {L['partner'] + 1}")
    return 'follows the tune: ' + ', '.join(out)

# ---------------------------------------------------------------- what a range of bars costs
def _trig_values(L, key, b0, b1):
    """Values of a per-note lane for the notes in bars b0..b1, in lane order (see build)."""
    idx = [k for k, i in enumerate(L['trigs']) if 16 * b0 <= i < 16 * b1]
    vals = [L[key][k] for k in idx]
    if not vals: return []
    return ([vals[-1]] + vals[:-1]) if L['loop'] else ([vals[0]] + vals)

def lane_parts(L, b0, b1, chain=False):
    """-> (voice-area lanes, FX-area lanes) for bars b0..b1: lists of (name, kind, values, clock) with clock 'trig',
    'step' or 'quarter' and kind 'lev' or 'note'. chain: a chain slot (the 4-per-bar cutoff becomes a step lane)."""
    v, fx = [], []
    if L['wave'] == 'lane':
        v.append(('Wave', 'lev', _trig_values(dict(L, wv=[wave_raw(k) for k in L['waves']]), 'wv', b0, b1), 'trig'))
    if L['pw'] == 'note': v.append(('PW', 'lev', _trig_values(L, 'pw_note', b0, b1), 'trig'))
    elif L['pw'] == 'step': v.append(('PW', 'lev', L['pw_step'][16 * b0:16 * b1], 'step'))
    if L['ring']: v.append(('Partner', 'note', L['partner_step'][16 * b0:16 * b1], 'step'))
    if L['filtered'] and L['cut'] == 'quarter' and chain: fx.append(('Cutoff', 'lev', [x for x in L['cut_q'][4 * b0:4 * b1] for _ in range(QUARTER)], 'step'))
    elif L['filtered'] and L['cut'] == 'quarter': fx.append(('Cutoff', 'lev', L['cut_q'][4 * b0:4 * b1], 'quarter'))
    elif L['filtered'] and L['cut'] == 'step': fx.append(('Cutoff', 'lev', L['cut_step'][16 * b0:16 * b1], 'step'))
    return [x for x in v if x[2]], [x for x in fx if x[2]]

def seqs(n): return -(-n // 16)
def cost(L, b0, b1, chain=False):
    """-> (extra voice-area outputs, FX-area outputs, extra sequencers) of the lanes for bars b0..b1."""
    v, fx = lane_parts(L, b0, b1, chain)
    nv = sum(seqs(len(x[2])) for x in v); nfx = sum(seqs(len(x[2])) for x in fx)
    return 3 * nv, 3 * nfx, nv + nfx

def synth_opts(L):
    """The SID voice changes a lane plan needs (sidvoice.sid_synth opts)."""
    return dict(wave='lane' if L['wave'] == 'lane' else L['wave'], ring=L['ring'], pw=('lane' if L['pw'] in ('note', 'step') else L['pw']),
                filtered=L['filtered'], res=L.get('res'), modes=L.get('modes'),
                cut=('lane' if L.get('cut') in ('quarter', 'step') else L.get('cut')), attack=L['attack'], adsr=env_raw(*L['adsr']),
                fx_clock=L['filtered'] and L.get('cut') in ('quarter', 'step'), trig_clock=L['wave'] == 'lane' or L['pw'] == 'note')

# ---------------------------------------------------------------- building
def chain_lane(A, col0, name, kind, values, clk, start, loop, park=None, park_first=False):
    """A chain of 16-step sequencers holding `values` (raw), clocked by `clk`, restarted by `start`. -> last module.
    park: what parks the later sequencers (default `start`); park_first: park the first one too (chain slots B-D)."""
    park = start if park is None else park
    out_name = 'Val' if kind == 'lev' else 'Note'; typ = 'SeqLev' if kind == 'lev' else 'SeqNote'
    mods = []
    for k in range(seqs(len(values))):
        if k % 12 == 0: col = Stack(A, col0 + k // 12)
        part = values[16 * k:16 * k + 16]
        s = col.add(typ, f'{name} {k + 1}', color=MC.cyan1)
        for i in range(16):
            setp(getattr(s.params, f'Seq1Step{i + 1}'), part[i] if i < len(part) else part[-1])
            setp(getattr(s.params, f'Seq2Step{i + 1}'), 0)
        setp(s.params.Loop, 0); setp(s.params.Length, len(part) - 1); setp(s.params.TG, 0)
        if kind == 'lev': setp(s.params.BipUni, 0)
        con(A, clk, s.inputs.Clk, YEL)
        if k == 0:
            con(A, start, s.inputs.Rst, YEL)
            if park_first: con(A, park, s.inputs.Park, YEL)
        else:
            p = mods[-1]; con(A, p.outputs.Link, s.inputs.Rst, YEL)
            con(A, getattr(p.outputs, out_name), getattr(s.inputs, out_name), BLUE)
            con(A, park, s.inputs.Park, YEL)
        mods.append(s)
    if loop and mods: con(A, mods[-1].outputs.Link, mods[0].inputs.Loop, YEL)
    return mods[-1], -(-len(mods) // 12)

def build(P, sy, L, b0, b1, step, start, trig, col0, div, chain=None):
    """Adds the lanes of bars b0..b1 to a melody slot built by midi2g2.part_patch (SID voice built with synth_opts(L)).
    chain (chainslots.chain_slot): dict(role, park = the clock start, delay = Clock Offset time, link = (bus, side)):
    lanes are parked by the clock start and restarted by `start` (the bus pulse for B-D); the FX cutoff lane gets a
    step clock delayed like the slot's and its own copy of the bus pulse."""
    V, FX = P.voice, P.fx
    vl, fl = lane_parts(L, b0, b1, chain is not None)
    park, pfirst = (chain['park'], chain['role'] != 'A') if chain else (None, False)
    tclk = None
    if any(c == 'trig' for *_, c in vl):
        d = Stack(V, col0).add('Delay', 'Note Clock', color=MC.yellow1)
        setp(d.params.Time, 45); setp(d.params.Range, 0); d.modes[0].value = 2               # 2.5 ms after the trigger
        con(V, trig, d.inputs.In, YEL); tclk = d.outputs.Out; col0 += 1
    for name, kind, vals, c in vl:
        last, used = chain_lane(V, col0, name, kind, vals, tclk if c == 'trig' else step, start, L['loop'], park, pfirst); col0 += used
        if name == 'Wave':
            for t in sy['wave_ctrl']: con(V, last.outputs.Val, t, BLUE)
        elif name == 'PW': con(V, last.outputs.Val, sy['pw_in'], BLUE)
        elif name == 'Partner': con(V, last.outputs.Note, sy['partner_pitch'], BLUE)
    if fl and chain:
        import midi2g2 as M
        c = Stack(FX, 3); c.label('LANE CLOCK')
        name, kind, vals, rate = fl[0]
        clk, st, fstep = M.clock(c, FX, 'Lane Clock', div)
        d = c.add('Delay', 'Lane Offset', color=MC.yellow1); setp(d.params.Time, chain['delay']); setp(d.params.Range, 0); d.modes[0].value = 2
        lin = c.add('2-In', 'Lane Start'); setp(lin.params.Source, chain['link'][0]); setp(lin.params.Active, 1); setp(lin.params.Pad, 2)
        con(FX, fstep, d.inputs.In, YEL)
        go = st.outputs.Out if chain['role'] == 'A' else getattr(lin.outputs, chain['link'][1])
        last, used = chain_lane(FX, 4, name, kind, vals, d.outputs.Out, go, False, st.outputs.Out, chain['role'] != 'A')
        con(FX, last.outputs.Val, sy['cut_in'], BLUE)
    elif fl:
        import midi2g2 as M
        c = Stack(FX, 3); c.label('LANE CLOCK')
        name, kind, vals, rate = fl[0]
        clk, st, fstep = M.clock(c, FX, 'Lane Clock', div * (QUARTER if rate == 'quarter' else 1))
        last, used = chain_lane(FX, 4, name, kind, vals, fstep, st.outputs.Out, L['loop'])
        con(FX, last.outputs.Val, sy['cut_in'], BLUE)

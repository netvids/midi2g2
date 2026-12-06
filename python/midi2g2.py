#!/usr/bin/env python3
"""midi2g2 - convert a MIDI file into a Nord Modular G2 performance (.prf2) that plays the whole piece.

    python midi2g2.py song.mid                      # writes ./song G2/ next to the MIDI file
    python midi2g2.py song.mid --list               # show the mono lines found, then stop
    python midi2g2.py song.mid --pick 0,2,3 --out "My Song G2"
    python midi2g2.py song.mid --parts 4            # 4 parts, no control/reverb slot
    python midi2g2.py song.mid --grid 4 --sound 5   # force 16ths, warm-saw sound on every slot

How it works: every track is split into monophonic lines; the busiest lines become slots A-C (or A-D).
Each slot stores its line in chained 16-step SeqNotes (one per 16 steps): up to 36 in the voice area,
the rest in the FX area next to the synth voice. Rest steps hold a "no note" value, so note lengths,
legato and rests are kept. Slot D (default) = keyboard transpose + reverb. Pieces longer than one
performance are split into several numbered performances.
Capacity: about 36 chained SeqNotes fit in one area of a G2 patch."""
import sys, os, argparse, math, re
from collections import defaultdict
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
try:
    import mido
except ImportError:
    raise SystemExit('mido is missing: run  pip install mido')
from g2lib import *
import chords as C
import synths as SY
from gm import GM_NAMES, default_sound
def chord_step_label(k, spb):
    b = k / spb
    return f'{b:g} beat' + ('' if b == 1 else 's')

def clip(item, a, b):
    """The part of an item inside the section [a, b) beats, moved to start at 0. Notes that start before `a` are left
    out; notes that run past `b` are cut there."""
    notes = [(s - a, min(e, b) - a, n, v, tuple((t - a, n2) for t, n2 in ch if t < b)) for s, e, n, v, ch in item['notes'] if a - 1e-9 <= s < b - 1e-9]
    return dict(item, notes=notes)

def is_bass(l): return l['kind'] == 'line' and (l['avg'] < 50 or (l.get('program') is not None and 32 <= l['program'] <= 39))
def default_pick(lines, parts):
    """Busiest items first; a chordal track counts as one chord item (its split lines are skipped).
    With 2+ slots a bass line is always kept: it replaces the least busy pick if it didn't make the cut."""
    cand = []
    for l in lines:
        if l['in_chords']: continue
        if l['kind'] == 'chords' and not l.get('extra'):   # chords that change faster than every half beat play better as a line
            spb0 = choose_grid([l])
            if C.choose_chord_step(l, spb0) / spb0 < 0.5:
                sub = [x for x in lines if x['kind'] == 'line' and x['tid'] == l['tid']]
                cand.append(max(sub, key=lambda x: len(x['notes']))); continue
        cand.append(l)
    extra = [l for l in cand if l.get('extra')]; cand = [l for l in cand if not l.get('extra')]
    cand.sort(key=lambda l: -len(l['notes']))
    top = cand[:parts]
    if parts >= 2 and len(cand) > parts and not any(is_bass(l) for l in top):
        bass = next((l for l in cand[parts:] if is_bass(l)), None)
        if bass: top[-1] = bass
    if extra: top = pick_extra(top, extra, parts)
    return sorted(top, key=lambda l: -l['avg'])

def pick_extra(top, extra, parts):
    """Accuracy 2+ (SID): a voice that is mostly arpeggios plays as its arp chords."""
    top = list(top)
    for x in extra:
        if x['extra'] == 'arp' and x.get('arp_share', 0) >= 0.3:
            for i, l in enumerate(top):
                if l['kind'] == 'line' and l.get('voice') == x.get('voice'): top[i] = x
    return top

# ---------------------------------------------------------------- capacity (measured budgets, module outputs per area)
VOICE_BUDGET, FX_BUDGET = 115, 112          # module outputs per area that load reliably
REST = 0                                    # raw step value 0 = "no note" (-64 units); real notes must be >= MIDI 5
G2_BPM = (30, 240)

SOUNDS = [  # one per variation: (name, osc1 wave, osc1 shape, osc2 wave, osc2 semis, osc2 fine, lev1, lev2, cutoff Hz, res, env amt, amp ADSR ms/level, filter ADSR)
    ('Soft Keys',   1, 0,   0, 12, 64, 118, 52, 3000, 8,  18, (2, 900, 40, 600),   (0, 450, 0, 500)),
    ('Organ',       0, 0,   0, 12, 64, 112, 92, 7000, 0,  0,  (6, 120, 127, 300),  (0, 100, 127, 300)),
    ('Chip Square', 3, 0,   3, 0, 64,  118, 0,  12000, 0, 0,  (1, 60, 110, 150),   (0, 100, 127, 150)),
    ('Chip Pulse',  3, 90,  1, -12, 64, 112, 40, 12000, 0, 0, (1, 60, 110, 150),   (0, 100, 127, 150)),
    ('Warm Saw',    2, 0,   2, -12, 64, 110, 90, 1600, 28, 26, (6, 400, 100, 600),  (2, 600, 30, 600)),
    ('Pluck',       2, 0,   3, 0, 64,  112, 70, 700, 22, 46, (1, 800, 0, 600),     (0, 280, 0, 400)),
    ('Strings',     2, 0,   2, 12, 64, 112, 64, 2600, 6,  10, (350, 600, 108, 1400), (300, 900, 90, 1400)),
    ('Bass',        2, 0,   3, -12, 64, 112, 96, 650, 38, 34, (1, 450, 88, 300),   (0, 300, 20, 300)),
]

# ---------------------------------------------------------------- MIDI reading
def _round(x): return int(round(x))           # Python round(): halves to even (the web page copies this)

def read_midi(path, bends_mode='main'):
    """Notes per track and channel as (start beat, end beat, note, velocity, pitch changes).
    MIDI 1.0 rules followed: Note On velocity 0 = Note Off; repeated Note Ons of one key are paired first-in first-out
    with their Note Offs; All Notes Off / All Sound Off (CC 123 / 120) end held notes; Pitch Bend (14 bit, centre 8192)
    uses the range set by RPN 00 00 (default +/-2 semitones) and is reset by Reset All Controllers (CC 121).
    Bends are rounded to whole semitones (the G2 sequencers store semitones). bends_mode:
      'main'   (default) each note gets the semitone offset it holds longest - steady pitch, no stepped glides;
      'follow' the bend at the note's start shifts it and later bends become semitone steps without a new attack;
      'off'    pitch bend is ignored."""
    f = mido.MidiFile(path); tpb = f.ticks_per_beat
    tempos, raw, bends, ranges = [], [], defaultdict(list), defaultdict(list)
    for ti, tr in enumerate(f.tracks):
        t, on, notes, name = 0, defaultdict(list), defaultdict(list), tr.name.strip()
        rpn, semis, cents, prog, inst = {}, {}, {}, {}, ''
        for msg in tr:
            t += msg.time
            if msg.type == 'set_tempo': tempos.append((t, msg.tempo))
            elif msg.type == 'instrument_name': inst = inst or msg.name.strip()
            elif msg.type == 'program_change': prog.setdefault(msg.channel, msg.program)
            elif msg.type == 'note_on' and msg.velocity > 0: on[(msg.channel, msg.note)].append((t, msg.velocity))
            elif msg.type in ('note_off', 'note_on'):
                q = on.get((msg.channel, msg.note))
                if q: s, v = q.pop(0); notes[msg.channel].append((s, max(t, s + 1), msg.note, v))
            elif msg.type == 'pitchwheel': bends[msg.channel].append((t, msg.pitch))
            elif msg.type == 'control_change':
                ch, c, v = msg.channel, msg.control, msg.value
                if c in (120, 123):
                    for key in sorted(k for k in on if k[0] == ch):
                        while on[key]: s, vel = on[key].pop(0); notes[ch].append((s, max(t, s + 1), key[1], vel))
                elif c == 121: bends[ch].append((t, 0))
                elif c == 101: rpn[ch] = (v, rpn.get(ch, (127, 127))[1])
                elif c == 100: rpn[ch] = (rpn.get(ch, (127, 127))[0], v)
                elif c in (6, 38) and rpn.get(ch) == (0, 0):
                    if c == 6: semis[ch] = v
                    else: cents[ch] = v
                    ranges[ch].append((t, semis.get(ch, 2) + cents.get(ch, 0) / 100))
        raw.append((name, inst, prog, ti, notes))
    for ch in bends: bends[ch].sort(key=lambda x: x[0])
    for ch in ranges: ranges[ch].sort(key=lambda x: x[0])
    def semitones(ch, t, value):
        r = 2.0
        for rt, rv in ranges.get(ch, ()):
            if rt <= t: r = rv
            else: break
        return value / 8192 * r
    tracks = []
    for name, inst, prog, ti, notes in raw:
        for ch, ns in notes.items():
            if ch == 9: continue                                   # GM drums: not pitched
            out = []
            for s, e, key, v in ns:
                cur, changes = 0, []
                if bends_mode != 'off':
                    for bt, bv in bends.get(ch, ()):
                        if bt <= s: cur = _round(semitones(ch, bt, bv))
                        elif bt < e:
                            off = _round(semitones(ch, bt, bv))
                            if off != (changes[-1][1] - key if changes else cur): changes.append((bt, key + off))
                        else: break
                if bends_mode == 'main' and changes:
                    # one pitch per note: the semitone offset the note holds longest (scoops, falls and vibrato ignored)
                    segs, t0, o0 = {}, s, cur
                    for bt, n2 in changes: segs[o0] = segs.get(o0, 0) + bt - t0; t0, o0 = bt, n2 - key
                    segs[o0] = segs.get(o0, 0) + e - t0
                    best = max(segs.values()); cur = next(o for o in segs if segs[o] == best); changes = []
                out.append((s / tpb, e / tpb, key + cur, v, tuple((bt / tpb, n2) for bt, n2 in changes)))
            p = prog.get(ch)                                         # first Program Change on this channel in this track
            shown = name or inst or (GM_NAMES[p] if p is not None else f'Track {ti}')
            tracks.append(dict(name=f'{shown} ch{ch + 1}', notes=sorted(out), program=p))
    tempos.sort(); bpm = 60_000_000 / tempos[0][1] if tempos else 120.0
    if len({tp for _, tp in tempos}) > 1: print('! tempo changes in the file: using the first tempo only')
    return tracks, bpm

LEGATO = 0.25                                  # beats: a note may overlap the next one by this much (and by at most half
                                               # its own length) and still count as the same melodic line
def split_lines(track):
    """Split a (possibly polyphonic) track into monophonic lines: each note goes to a free line with the nearest pitch.
    A line is free when its last note has ended, or only overlaps this one a little (legato playing)."""
    lines = []                                                     # each: dict(notes=[...], end=beat, last=pitch, ls=start)
    for nt in sorted(track['notes'], key=lambda x: (x[0], -x[2])):
        s, e, n = nt[0], nt[1], nt[2]
        free = [l for l in lines if l['end'] - s <= 1e-6 or (l['end'] - s <= LEGATO and l['end'] - s <= 0.5 * (l['end'] - l['ls']))]
        if free: l = min(free, key=lambda l: abs(l['last'] - n))
        else: l = dict(notes=[], end=0, last=n, ls=s); lines.append(l)
        l['notes'].append(nt); l['end'], l['last'], l['ls'] = e, n, s
    return [dict(name=f"{track['name']} line {i + 1}" if len(lines) > 1 else track['name'], notes=l['notes'], program=track.get('program'), sound=track.get('sound'),
                 **({'voice': track['voice']} if track.get('voice') is not None else {})) for i, l in enumerate(lines)]

def choose_grid(lines, forced=None):
    """Steps per beat: the coarsest grid that keeps (almost) every note start on a step."""
    if forced: return forced
    starts = [s for l in lines for s, *_ in l['notes']]
    for spb in (2, 3, 4, 6, 8, 12):
        err = [abs(x * spb - round(x * spb)) for x in starts]
        if sum(e <= 0.12 for e in err) >= 0.97 * len(err): return spb
    return 4

def to_steps(line, spb, total):
    """-> list of (raw note, trig) per step. Rest = REST. Overlaps become legato; collisions keep the higher note.
    Pitch changes inside a note (from pitch bend) change the step value without a new trigger."""
    note, trig, dropped = [REST] * total, [0] * total, 0
    ev = sorted(((_round(s * spb), max(_round(s * spb) + 1, _round(e * spb)), n, ch) for s, e, n, _, ch in line['notes']))
    for i, (a, b, n, ch) in enumerate(ev):
        if a >= total: continue
        if i + 1 < len(ev) and ev[i + 1][0] < b: b = max(a + 1, ev[i + 1][0])        # next note starts: cut (legato)
        if trig[a]:
            dropped += 1
            if n <= note[a]: continue
        n = min(127, max(5, n))
        for k in range(a, min(b, total)): note[k] = n
        for t, n2 in ch:
            n2 = min(127, max(5, n2))
            for k in range(max(a, _round(t * spb)), min(b, total)): note[k] = n2
        trig[a] = 1
    return list(zip(note, trig)), dropped

# ---------------------------------------------------------------- patch building
def chain(A, col0, steps_bars, clk_out, start_out, first_rst, first_index):
    seqs = []
    for k, bar in enumerate(steps_bars):
        if k % 12 == 0: col = Stack(A, col0 + k // 12)
        s = col.add('SeqNote', f'Bar {first_index + k + 1}', color=MC.red1 if first_index + k == 0 else MC.yellow1)
        for i, (n, t) in enumerate(bar):
            setp(getattr(s.params, f'Seq1Step{i + 1}'), n); setp(getattr(s.params, f'Seq2Step{i + 1}'), t)
        setp(s.params.Loop, 0); setp(s.params.Length, 15); setp(s.params.TG, 0)
        con(A, clk_out, s.inputs.Clk, YEL)
        if k == 0: con(A, first_rst, s.inputs.Rst, YEL)
        else:
            p = seqs[-1]; con(A, p.outputs.Link, s.inputs.Rst, YEL)
            con(A, p.outputs.Note, s.inputs.Note, BLUE); con(A, p.outputs.Trig, s.inputs.Trig, YEL)
        if first_index + k > 0: con(A, start_out, s.inputs.Park, YEL)
        seqs.append(s)
    return seqs

SOUND_SETS = ('classic', 'sid')                 # plus your synths: 'synth:<folder>' (synths.py)
def sound_set(name):
    """--sounds value -> sound set: classic / midi, sid, or a synth by folder name (case and 'synth:' optional)."""
    if name is None: return None
    n = name.strip(); low = n.lower()
    if low in ('classic', 'midi'): return 'classic'
    if low == 'sid': return 'sid'
    av = SY.available(); key = n if SY.is_synth(n) else SY.PREFIX + n
    hit = next((k for k in av if k.lower() == key.lower()), None) or next((k for k in av if low in k.lower()), None)
    if not hit: raise ValueError(f'Unknown sound set "{name}". Choose classic, sid' + ''.join(', ' + v['name'] for v in av.values()) + f' (synths are read from {SY.SYNTH_DIR}).')
    return hit
def set_label(sset):
    return 'MIDI (classic)' if sset == 'classic' else 'SID' if sset == 'sid' else SY.available()[sset]['name']
def set_names(sset):
    """Names of the 8 variation sounds of a melody/chain slot in a sound set."""
    if SY.is_synth(sset): return list(SY.available()[sset]['sounds'])
    if sset == 'sid':
        import sidvoice
        return list(sidvoice.SID_SOUNDS)
    return [s[0] for s in SOUNDS]

def make_synth(V, FX, sound, sset='classic', buses=True, opts=None):
    """The slot voice for a sound set. Both return note-logic keys (cmp, th, g1, g2), flt / amp for the global knobs,
    and gate_targets (inputs the final gate goes to; connected here unless buses=False, where the caller gates)."""
    if sset == 'sid':
        import sidvoice
        return sidvoice.sid_synth(V, FX, sound, buses, opts)
    sy = synth(V, sound, buses=buses); sy['gate_targets'] = [sy['amp'].inputs.Gate, sy['fe'].inputs.Gate]
    return sy

def slot_knobs(P, sy, sset):
    if sset == 'sid':
        import sidvoice
        return sidvoice.sid_knobs(P, sy)
    knobs(P, 'A1', [sy['flt'].params.Freq, sy['flt'].params.Res, sy['flt'].params.PitchMod, sy['amp'].params.Attack,
                    sy['amp'].params.Decay, sy['amp'].params.Sustain, sy['amp'].params.Release, P.settings.patchvol])
    knobs(P, 'A2', [sy['fe'].params.Attack, sy['fe'].params.Decay, sy['fe'].params.Sustain, sy['fe'].params.Release,
                    sy['mx'].params.Lev1, sy['mx'].params.Lev2, None, None])
    cc(P, 74, sy['flt'].params.Freq); cc(P, 71, sy['flt'].params.Res); cc(P, 73, sy['amp'].params.Attack); cc(P, 72, sy['amp'].params.Release)

def clock(st, A, name, div=6):
    """Master clock -> step clock. The ClkGen 1/96 output (24 pulses per beat) is divided by `div`, so one pulse =
    one grid step at the REAL tempo (16ths: /6, 16th triplets: /4, 8ths: /12 ...). The divider restarts with the clock.
    Returns (ClkGen, start Pulse, step clock output)."""
    clk = st.add('ClkGen', name, color=MC.yellow1); setp(clk.params.Source, 1); setp(clk.params.Active, 1)
    pu = st.add('Pulse', name[:9] + ' Start', color=MC.yellow1); setp(pu.params.Time, 10); setp(pu.params.Range, 0)
    dv = st.add('ClkDiv', 'Step Clock', color=MC.yellow1); setp(dv.params.Divider, div - 1); dv.modes[0].value = 0
    con(A, out(clk, 'ClkActive'), pu.inputs.In, YEL)
    con(A, out(clk, '1/96'), dv.inputs.Clk, YEL); con(A, pu.outputs.Out, dv.inputs.Rst, YEL)
    return clk, pu, dv.outputs.Out

def clock_plan(bpm, spb):
    """-> (G2 master tempo, ClkDiv value, note). Normally the G2 runs at the file's tempo and the divider is 24 / spb.
    Outside 30-240 BPM the G2 runs at a simple fraction or multiple of the tempo and the divider makes up for it."""
    for m in (1, 2, 3, 4, 6, 8):                       # G2 at bpm / m
        if (24 % (spb * m) == 0) and G2_BPM[0] <= bpm / m <= G2_BPM[1]:
            return int(round(bpm / m)), 24 // (spb * m), ('' if m == 1 else f'The G2 clock runs at 1/{m} of the tempo ({bpm / m:.0f} BPM); the step clock makes up for it.')
    for m in (2, 3, 4):                                # G2 at bpm * m
        if (24 * m) % spb == 0 and 24 * m // spb <= 128 and G2_BPM[0] <= bpm * m <= G2_BPM[1]:
            return int(round(bpm * m)), 24 * m // spb, f'The G2 clock runs at {m}x the tempo ({bpm * m:.0f} BPM); the step clock makes up for it.'
    g = int(round(min(G2_BPM[1], max(G2_BPM[0], bpm))))
    return g, 24 // spb, f'Tempo {bpm:.0f} BPM cannot be matched: the G2 clock is set to {g} BPM, so the piece plays at a different speed.'

_CAP = {}
def capacity(sset='classic'):
    """(SeqNotes per melody slot, 0): (measured voice-area output budget - clock and synth outputs) / 3 per SeqNote."""
    if sset not in _CAP:
        if SY.is_synth(sset): _, P, _, c0 = SY.load(sset); clock(Stack(P.voice, c0), P.voice, 'C')
        else:
            _, P = new_patch(voices=1, mode='mono')
            clock(Stack(P.voice, 0), P.voice, 'C'); make_synth(P.voice, P.fx, 0, sset)
        fixed = sum(len(m.outputs) for m in P.voice.modules)
        _CAP[sset] = ((VOICE_BUDGET - fixed) // 3, 0)
    return _CAP[sset]

def synth(FX, sound, split=False, buses=True):
    """The melody voice, built in the SAME area as its sequencers (the voice area). The note value never leaves the
    area: held pitch values are not sent through FX sends or buses.
    The last sequencer's Note goes to 'note_in' (CompLev + T&H), its Trig to 'trig_in' (NOR -> retrigger)."""
    f = Stack(FX, 1); f.label('NOTE LOGIC')
    tin = None
    if buses: tin = f.add('2-In', 'Transpose Bus1'); setp(tin.params.Source, 2); setp(tin.params.Active, 1); setp(tin.params.Pad, 2)
    cmp_ = f.add('CompLev', 'Note On', color=MC.yellow1); setp(cmp_.params.C, 64 - 60)      # above -60 units = a note
    g1 = f.add('Gate', 'Gate Logic A', color=MC.yellow1); g1.modes[0].value = 0; g1.modes[1].value = 3   # AND / NOR
    g2 = f.add('Gate', 'Gate Logic B', color=MC.yellow1); g2.modes[0].value = 0; g2.modes[1].value = 0
    th = f.add('T&H', 'Hold Pitch', color=MC.blue1)
    con(FX, cmp_.outputs.Out, g1.inputs.In1_1, YEL)                 # sounding AND clock running
    con(FX, g1.outputs.Out1, g2.inputs.In1_1, YEL); con(FX, g1.outputs.Out2, g2.inputs.In1_2, YEL)
    con(FX, g1.outputs.Out1, th.inputs.Ctrl, YEL)

    s = Stack(FX, 2); s.label('SYNTH')
    o1 = s.add('OscB', 'Osc 1', color=MC.blue1); o2 = s.add('OscB', 'Osc 2', color=MC.blue1)
    mx = s.add('Mix2-1B', 'Osc Mix', color=MC.blue1); fe = s.add('ModADSR', 'Filter Env', color=MC.green1)
    flt = s.add('FltClassic', 'Filter', color=MC.red1); amp = s.add('EnvADSR', 'Amp Env', color=MC.green1)
    o = s.add('2-Out', 'Main Out'); setp(o.params.Destination, 0); setp(o.params.Active, 1); setp(o.params.Pad, 0)
    snd = None
    if buses: snd = s.add('2-Out', 'Rev Send Loop'); setp(snd.params.Destination, 5); setp(snd.params.Active, 1); setp(snd.params.Pad, 0)
    V = SOUNDS                                                       # variation k = sound k; the slot starts on `sound`
    col = lambda i: [v[i] for v in V]
    setp(o1.params.Waveform, col(1)); setp(o1.params.Shape, col(2)); setp(o1.params.FreqCoarse, 64); setp(o1.params.FreqFine, 64); setp(o1.params.FreqMode, 0); setp(o1.params.Kbt, 0); setp(o1.params.PitchMod, 127); setp(o1.params.Active, 1)
    setp(o2.params.Waveform, col(3)); setp(o2.params.FreqCoarse, [64 + x for x in col(4)]); setp(o2.params.FreqFine, col(5))
    setp(o2.params.FreqMode, 0); setp(o2.params.Kbt, 0); setp(o2.params.PitchMod, 127); setp(o2.params.Active, 1)
    setp(mx.params.Lev1, col(6)); setp(mx.params.Lev2, col(7)); setp(mx.params.ExpLin, 2)
    setp(flt.params.Freq, [filter_freq(x) for x in col(8)]); setp(flt.params.Res, col(9)); setp(flt.params.PitchMod, col(10))
    setp(flt.params.Slope, 1); setp(flt.params.Kbt, 0); setp(flt.params.Active, 1)
    for env, idx in ((amp, 11), (fe, 12)):
        a, d, sl, r = zip(*col(idx))
        setp(env.params.Attack, [env_time(x) for x in a]); setp(env.params.Decay, [env_time(x) for x in d])
        setp(env.params.Sustain, list(sl)); setp(env.params.Release, [env_time(x) for x in r]); setp(env.params.OutputType, 0)
    setp(amp.params.Shape, 0)
    for oo in (o1, o2):
        con(FX, th.outputs.Out, oo.inputs.Pitch, BLUE)
        if tin: con(FX, tin.outputs.OutL, oo.inputs.PitchVar, BLUE)
    con(FX, th.outputs.Out, flt.inputs.Pitch, BLUE)                 # transpose enters the oscillators' PitchVar only
    con(FX, o1.outputs.Out, mx.inputs.In1, RED); con(FX, o2.outputs.Out, mx.inputs.In2, RED)
    con(FX, mx.outputs.Out, flt.inputs.In, RED); con(FX, fe.outputs.Env, flt.inputs.PitchVar, BLUE)
    con(FX, flt.outputs.Out, amp.inputs.In, RED)
    if buses: con(FX, g2.outputs.Out1, amp.inputs.Gate, YEL); con(FX, g2.outputs.Out1, fe.inputs.Gate, YEL)
    con(FX, amp.outputs.Out, o.inputs.InL, RED); con(FX, amp.outputs.Out, o.inputs.InR, RED)
    if snd: con(FX, amp.outputs.Out, snd.inputs.InL, RED)
    return dict(o=o, cmp=cmp_, th=th, g1=g1, g2=g2, snd=snd, flt=flt, amp=amp, fe=fe, mx=mx)

def part_patch(title, bars, sound, path, loop=True, div=6, sset='classic', lanes=None, lrange=None):
    """Melody slot: clock, synth and up to capacity() chained SeqNotes, all in the voice area (FX area empty).
    lanes / lrange (accuracy 3-4): a lanes.analyse() plan and the bars (b0, b1) of this performance."""
    import lanes as LN
    if SY.is_synth(sset): pch2, P, sy, c0 = SY.load(sset); V = P.voice
    else: pch2, P = new_patch(voices=1, mode='mono'); V = P.voice; c0 = 0
    c = Stack(V, c0); c.label('CLOCK')
    clk, st, step = clock(c, V, 'Clock', div)
    if c0 == 0: sy = make_synth(V, P.fx, sound, sset, opts=LN.synth_opts(lanes) if lanes else None)
    con(V, out(clk, 'ClkActive'), sy['g1'].inputs.In1_2, YEL)
    vs = chain(V, c0 + 1 if c0 else 3, bars, step, st.outputs.Out, st.outputs.Out, 0)
    con(V, vs[-1].outputs.Note, sy['cmp'].inputs.In, BLUE); con(V, vs[-1].outputs.Note, sy['th'].inputs.In, BLUE)
    con(V, vs[-1].outputs.Trig, sy['g1'].inputs.In2_1, YEL)
    if loop: con(V, vs[-1].outputs.Link, vs[0].inputs.Loop, YEL)
    if lanes: LN.build(P, sy, dict(lanes, loop=loop), lrange[0], lrange[1], step, st.outputs.Out, vs[-1].outputs.Trig, 3 + -(-len(bars) // 12), div)
    vb, fb = bars, []
    P.description.variation = sound
    if SY.is_synth(sset):
        set_text(P, f'midi2g2 melody slot on your {SY.available()[sset]["name"]} V2 voice: {len(vb)} x 16 steps, sequencers in the voice area, '
                    "follows the master clock, restarts on start. The synth's own knob pages, CCs and morphs are unchanged; the keyboard "
                    'is replaced by the sequencers (pitch, gate, velocity 100), keyboard tracking by the same amount of sequencer pitch. '
                    'Variations = sounds: ' + ', '.join(f'{i + 1} {n}' for i, n in enumerate(set_names(sset))) + '.')
        return save(pch2, path), sy
    slot_knobs(P, sy, sset)
    setp(P.settings.patchvol, 96)
    set_text(P, f'midi2g2 melody slot: {len(vb)} x 16 steps, sequencers and synth in the voice area, '
                'follows the master clock (1/96 divided to one pulse per step), restarts on start. Variations = sounds: ' + ', '.join(f'{i + 1} {n}' for i, n in enumerate(set_names(sset))) +
                (('. ' + LN.describe(lanes).capitalize() if lanes else '') +
                 '. A1: cutoff, res, filter env depth, amp A D S R, volume. A2: filter env ADSR, waveform, PW sweep rate / phase, level.' if sset == 'sid'
                 else '. A1: cutoff, res, filter env, amp A D S R, volume. A2: filter env ADSR, osc 1/2 levels.'))
    return save(pch2, path), sy

def control_patch(path):
    pch2, P = new_patch(voices=1, mode='mono'); V, FX = P.voice, P.fx
    c = Stack(V, 0); c.label('TRANSPOSE')
    kb = c.add('Keyboard', 'Keys')
    la = c.add('LevAdd', 'C3 Is Zero', color=MC.blue1); setp(la.params.Level, 64 + 16); setp(la.params.BipUni, 0)
    th = c.add('T&H', 'Hold Transpose', color=MC.blue1)
    to = c.add('2-Out', 'Transpose Bus1'); setp(to.params.Destination, 4); setp(to.params.Active, 1); setp(to.params.Pad, 0)
    con(V, kb.outputs.Note, la.inputs.In, BLUE); con(V, la.outputs.Out, th.inputs.In, BLUE); con(V, kb.outputs.Gate, th.inputs.Ctrl, YEL)
    con(V, th.outputs.Out, to.inputs.InL, BLUE)
    f = Stack(FX, 0); f.label('REVERB')
    ri = f.add('2-In', 'Send Bus3'); setp(ri.params.Source, 3); setp(ri.params.Active, 1); setp(ri.params.Pad, 2)
    rv = f.add('Reverb', 'Room'); rv.modes[0].value = 2
    for k, v in (('Time', 60), ('Brightness', 64), ('DryWet', 127), ('Active', 1)): setp(getattr(rv.params, k), v)
    rl = f.add('Mix2-1B', 'Return L', color=MC.blue1); rr = f.add('Mix2-1B', 'Return R', color=MC.blue1)
    for mx in (rl, rr): setp(mx.params.Lev1, 84); setp(mx.params.ExpLin, 2)
    ro = f.add('2-Out', 'Reverb Out'); setp(ro.params.Destination, 0); setp(ro.params.Active, 1); setp(ro.params.Pad, 0)
    con(FX, ri.outputs.OutL, rv.inputs.InL, RED); con(FX, ri.outputs.OutL, rv.inputs.InR, RED)
    con(FX, rv.outputs.OutL, rl.inputs.In1, RED); con(FX, rv.outputs.OutR, rr.inputs.In1, RED)
    con(FX, rl.outputs.Out, ro.inputs.InL, RED); con(FX, rr.outputs.Out, ro.inputs.InR, RED)
    knobs(P, 'A1', [rv.params.Time, rv.params.Brightness, rl.params.Lev1, rr.params.Lev1, None, None, None, P.settings.patchvol])
    cc(P, 91, rl.params.Lev1); cc(P, 93, rv.params.Time); setp(P.settings.patchvol, 100)
    set_text(P, 'Control slot: play a key to transpose all parts (C3 = original key, holds until the next key). '
                'FX area: room reverb fed by Bus 3 from the part slots. A1: reverb time, brightness, return L/R, volume.')
    return save(pch2, path)


# ---------------------------------------------------------------- performance file size (the G2 editor can't load a .prf2 over 64 KB)
PRF2_LIMIT = 65000                           # bytes, a little under 65,535
_TPL = None
def _blob_len(b64):
    pad = b64[-2:].count('=') if b64 else 0
    return len(b64) * 3 // 4 - pad
def _tpl():
    global _TPL
    if _TPL is None:
        import json; _TPL = json.load(open(os.path.join(HERE, 'templates.json')))
    return _TPL
def perf_size(parts, b0, b1, short, control, sset='classic'):
    """Exact .prf2 size for bars b0..b1, from the patch sizes in templates.json (same numbers the web page uses)."""
    T = _tpl(); blobs, names = [], []
    for si, (kind, k, st) in enumerate(parts):
        if kind == 'chords':
            nseq = math.ceil((b1 - b0) * 16 // k / 16)
            blobs.append(_blob_len(T['chord'][str(len(st))][str(nseq)]['blob']))
        else:
            blobs.append(synth_blob_len(sset, b1 - b0) if SY.is_synth(sset) else _blob_len(T['templates' if sset == 'classic' else 'templates_sid'][str(b1 - b0)]['blob']))
        names.append(f'{short} {"ABCD"[si]}')
    nknobs = 3 * len(parts)
    if control: blobs.append(_blob_len(T['control'])); names.append(f'{short[:9]} Ctrl'); nknobs += 3
    while len(names) < 4: blobs.append(_blob_len(T['free'])); names.append('Free')
    desc = 8 + sum(min(16, len(n) + 1) + 10 for n in names)
    knob = (16 + 120 + 23 * nknobs + 7) // 8
    hdr = len('Version=Nord Modular G2 File Format 1\r\nType=Performance\r\nVersion=23\r\nInfo=BUILD 320\r\n\0')
    return hdr + 2 + 3 + desc + sum(blobs) + 3 + knob + 2
def perf_ranges(parts, nbars, per_perf, short, control, align=1, sset='classic'):
    """Bar ranges per performance: at most per_perf bars, file under the size limit, and every boundary on a multiple
    of `align` bars so chord slots start on a whole chord step."""
    out, b0 = [], 0; step = max(align, per_perf // align * align)
    while b0 < nbars:
        b1 = min(nbars, b0 + step)
        while b1 - align > b0 and perf_size(parts, b0, b1, short, control, sset) > PRF2_LIMIT: b1 = (b1 - 1) // align * align if b1 % align else b1 - align
        out.append((b0, b1)); b0 = b1
    return out

_SB = {}
def synth_blob_len(sset, nbars):
    """Patch size of a synth slot with nbars sequencers: measured with 1 and 2 bars (a straight line), plus a margin."""
    if sset not in _SB:
        import tempfile
        d = tempfile.mkdtemp(); sz = []
        for n in (1, 2):
            p = part_patch('', [[(64, 1)] * 16] * n, 0, os.path.join(d, f'{n}.pch2'), sset=sset)[0]
            sz.append(_patch_bytes(p))
        _SB[sset] = (sz[0] - (sz[1] - sz[0]), sz[1] - sz[0])
    a, b = _SB[sset]
    return a + b * nbars + 64
def _patch_bytes(pf):
    """Bytes a patch takes inside a .prf2 (its sections, without the .pch2 header and CRC)."""
    data = bytearray(1 << 18); rest = pf.format_patch(pf.patch, memoryview(data))
    return len(data) - len(rest)

LANE_BYTES = 370                             # bytes one extra 16-step sequencer adds to a patch (measured ~336, with margin)
LANE_FIXED = 900                             # bytes of the other modules a slot with lanes adds (Mux, clock copy, ...)
_FIXED = {}
def lane_fixed(L):
    """(voice-area outputs, FX-area outputs) of a slot with lanes before any sequencer: clock, SID voice with the
    lane options, the note clock delay and the FX lane clock."""
    import lanes as LN
    o = LN.synth_opts(L); key = tuple(sorted((k, str(v)) for k, v in o.items()))
    if key not in _FIXED:
        _, P = new_patch(voices=1, mode='mono')
        clock(Stack(P.voice, 0), P.voice, 'C'); make_synth(P.voice, P.fx, 0, 'sid', opts=o)
        if o['trig_clock']: Stack(P.voice, 9).add('Delay', 'D')
        if o['fx_clock']: clock(Stack(P.fx, 3), P.fx, 'L')
        _FIXED[key] = tuple(sum(len(m.outputs) for m in A.modules) for A in (P.voice, P.fx))
    return _FIXED[key]

def lane_ranges(parts, lns, nbars, per_perf, short, control, align=1):
    """perf_ranges() for slots with lanes (accuracy 3-4): every slot must fit its area budgets with its lanes, and the
    file stays under the size limit (lanes estimated at LANE_BYTES per sequencer)."""
    import lanes as LN
    def ok(b0, b1):
        extra = 0
        for L in lns:
            if not L: continue
            fv, ffx = lane_fixed(L); cv, cfx, n = LN.cost(L, b0, b1)
            if fv + 3 * (b1 - b0) + cv > VOICE_BUDGET or ffx + cfx > FX_BUDGET: return False
            extra += LANE_FIXED + LANE_BYTES * n
        return perf_size(parts, b0, b1, short, control, 'sid') + extra <= PRF2_LIMIT
    out, b0 = [], 0; step = max(align, per_perf // align * align)
    while b0 < nbars:
        b1 = min(nbars, b0 + step)
        while b1 - align > b0 and not ok(b0, b1): b1 = (b1 - 1) // align * align if b1 % align else b1 - align
        if not ok(b0, b1): raise ValueError('These slots are too full to fit even one bar with the lanes of this accuracy level.')
        out.append((b0, b1)); b0 = b1
    return out


SYNTH_NOTE = ("Each slot is the synth's voice patch (slot A of its V2 performance) as one mono voice: its knob pages, CCs and "
              'morphs are kept, the keyboard and keyboard tracking now follow the sequencers, velocity is a fixed 100. Its '
              'sequencer lanes and EFFECT B (the other slots of its performance) are not included. Not tested on the G2 yet.')
DSP_WARN = ("! {n} synth slots: each one needs about one of the G2's 4 DSPs for its voice, plus its effects. The G2 may not "
            'load them all (a slot that does not fit stays silent): use 2 synth slots, or the MIDI / SID set for the others.')
GRID_NAMES = {2: '8ths', 3: '8th triplets', 4: '16ths', 6: '16th triplets', 8: '32nds', 12: '32nd triplets'}
# ---------------------------------------------------------------- conversion: load_song -> plan -> write
def load_song(path, bends='main', song=None, accuracy=1):
    """Read a MIDI / NSF / NSFe / SID file into mono lines and chord items.
    accuracy (SID files only): 2+ adds arpeggio-chord items (noise drums are skipped, like MIDI drums), 3+ keeps the registers for lanes.
    -> dict(name, short, lines, bpm, info, kind, source, accuracy, regs); info/kind only for chip music."""
    name = re.sub(r' +', ' ', re.sub(r'[^A-Za-z0-9 \-]', ' ', os.path.splitext(os.path.basename(path))[0])).strip()[:40] or 'Song'
    data = open(path, 'rb').read(); info = kind = None
    if data[:4] in (b'NESM', b'NSFE', b'PSID', b'RSID'):         # chip music: run the tune's own player (see nsf.py / sid.py)
        if data[:4] in (b'PSID', b'RSID'): import sid; tracks, bpm, info = sid.read_sid(data, song, accuracy); kind = 'SID'
        else: import nsf; tracks, bpm, info = nsf.read_nsf(data, song); kind = 'NSF'
        name = f"{name[:34].strip()} s{info['song']}"
    else: tracks, bpm = read_midi(path, bends)
    if accuracy > 1 and kind != 'SID': raise ValueError('Accuracy levels 2 to 4 are for SID files.')
    regs = info.pop('regs', None) if info else None
    lines = []
    for tid, t in enumerate(tracks):
        if t.get('extra') == 'arp':
            main = next((len(x['notes']) for x in tracks if x.get('voice') == t['voice'] and not x.get('extra')), 0)
            groups = len({x[0] for x in t['notes']})
            lines.append(dict(kind='chords', name=t['name'], notes=t['notes'], program=None, in_chords=False, tid=tid, voice=t['voice'], extra='arp',
                              arp_share=(sum(1 for g in {x[0] for x in t['notes']} if sum(1 for y in t['notes'] if y[0] == g) > 1) / max(1, main)))); continue
        ls = split_lines(t); chordal = len(ls) > 1 and C.is_chordal(t)
        for l in ls: l['kind'] = 'line'; l['in_chords'] = chordal; l['tid'] = tid; lines.append(l)
        if chordal: lines.append(dict(kind='chords', name=f"{t['name']} chords", notes=t['notes'], in_chords=False, program=t.get('program'), tid=tid))
    for i, l in enumerate(lines):
        ps = [x[2] for x in l['notes']]; l['id'] = i; l['avg'] = sum(ps) / len(ps)
    return dict(name=name, short=name[:10].strip(), lines=lines, bpm=bpm, info=info, kind=kind, source=os.path.basename(path), accuracy=accuracy, regs=regs)

def set_sound(classic, sset):
    """A default (Classic) sound number -> the matching sound of the set."""
    if sset == 'sid': import sidvoice; return sidvoice.SID_FROM_CLASSIC[classic]
    if SY.is_synth(sset): return SY.from_classic(sset, classic)
    return classic

def chain_default_sound(line):
    return (7 if line['avg'] < 55 else 0) if (line.get('program') is None and line.get('sound') is None) else default_sound(line, 0, 1)

def plan(S, pick=None, parts=3, grid=None, sound=None, sounds=None, chain=False, section=None, bpm=None, loop=True, sset=None, accs=None):
    """Everything about the conversion except building the patches (fast). pick: line ids in slot order (None = auto);
    sound: 1-8 for every slot; sounds: 0-7 per slot (None entries = default); section: (start, end) beats;
    sset: sound set for melody/chain slots (None = 'sid' for SID files, else 'classic').
    accs: accuracy per slot (None entries = the song's level; a slot can only go lower: 1-2 = notes only, 3, 4).
    -> dict for write(), with the facts shown to the user (summary, report, note, preview ...)."""
    lines, bpm = S['lines'], bpm or S['bpm']
    acc = S.get('accuracy', 1)
    slot_acc = lambda i: min(acc, accs[i]) if accs and i < len(accs) and accs[i] else acc
    top = max([slot_acc(i) for i in range(len(pick) if pick else parts)] or [acc]) if not chain else acc
    if top >= 3 and sset not in (None, 'sid'): raise ValueError('Accuracy 3 and 4 drive the SID voice: choose the SID sound set.')
    sset = sset or ('sid' if S['kind'] == 'SID' else 'classic')
    def role(i, default):
        if sounds and i < len(sounds) and sounds[i] is not None: return sounds[i]
        return sound - 1 if sound else default()
    if chain:
        cand = [lines[i] for i in pick][:1] if pick else sorted([l for l in lines if l['kind'] == 'line'], key=lambda l: -len(l['notes']))[:1]
        if not cand or cand[0]['kind'] != 'line': raise ValueError('Chaining needs a single-note line, not a chord item.')
        return plan_chain(S, cand[0], grid, section, bpm, lambda line: role(0, lambda: set_sound(chain_default_sound(line), sset)), sset)
    chosen = [lines[i] for i in pick] if pick else default_pick(lines, parts)
    if not chosen: raise ValueError('No notes found in this file (drum tracks on channel 10 are skipped).')
    dropped_lines = [l for l in lines if l['id'] not in {c['id'] for c in chosen} and not (l['in_chords'] and any(c['kind'] == 'chords' for c in chosen))]
    spb = choose_grid(chosen, grid)
    g2bpm, div, note = clock_plan(bpm, spb)
    if section: chosen = [clip(l, *section) for l in chosen]
    end = (section[1] - section[0]) if section else max(x[1] for l in chosen for x in l['notes'])
    nv, nf = capacity(sset); per_perf = nv + nf
    cinfo = {}
    for l in chosen:
        if l['kind'] == 'chords':
            k = C.choose_chord_step(l, spb); cinfo[l['id']] = k
    total = int(math.ceil(end * spb / 16)) * 16
    steps, report, align = [], [], 1               # align: performances must start on a whole chord step
    for l in chosen:
        if l['kind'] == 'chords':
            k = cinfo[l['id']]; K, rows, dr = C.chord_steps(l, spb, k, int(math.ceil(total / k)) * k)
            per_perf = min(per_perf, C.chord_capacity(K) * k); align = align * (k // math.gcd(16, k)) // math.gcd(align, k // math.gcd(16, k))
            steps.append(('chords', k, rows))
            report.append(f"{l['name']}: {len(l['notes'])} notes as {K}-note chords, one step = {chord_step_label(k, spb)}" + (f', {dr} notes above {K} per chord left out' if dr else ''))
        else:
            st, dr = to_steps(l, spb, total); steps.append((l['kind'], 1, st))
            report.append(f"{l['name']}: {len(l['notes'])} " + 'notes' + (f', {dr} merged by quantizing' if dr else ''))
    nbars = total // 16
    control = parts < 4 and len(steps) < 4
    lns = [None] * len(steps)
    if acc >= 3 and sset == 'sid' and S.get('regs'):
        import lanes as LN
        for i, ((kind, k, st), l) in enumerate(zip(steps, chosen)):
            if kind == 'line' and l.get('voice') is not None and slot_acc(i) >= 3:
                lns[i] = LN.analyse(S['regs'], l['voice'], st, spb, section[0] if section else 0, slot_acc(i), loop)
                report[i] += '; ' + LN.describe(lns[i])
    if any(lns): ranges = lane_ranges(steps, lns, nbars, per_perf, S['short'], control, align)
    else: ranges = perf_ranges(steps, nbars, per_perf, S['short'], control, align, sset)
    nperf = len(ranges)
    roles = [role(i, lambda: default_sound(l, i, len(chosen)) if l['kind'] == 'chords' else set_sound(default_sound(l, i, len(chosen)), sset))
             for i, l in enumerate(chosen)]
    secs = total / spb * 60 / bpm
    summary = [f"Source: {S['source']}", f'Tempo {bpm:.1f} BPM, grid {GRID_NAMES[spb]} -> G2 master clock {g2bpm} BPM (step clock = 1/96 divided by {div})',
               f'Length {nbars} x 16 steps, {int(secs // 60)}:{int(secs % 60):02d}; {nperf} performance(s) (' + ', '.join(str(b1 - b0) for b0, b1 in ranges) + ' x 16 steps; each file under 64 KB)',
               'Slots: ' + '; '.join(f'{"ABCD"[i]} = {r} (starts on variation {roles[i] + 1} {(C.CHORD_SOUNDS[roles[i]][0] if chosen[i]["kind"] == "chords" else set_names(sset)[roles[i]])})' for i, r in enumerate(report))]
    if section: summary.insert(1, f'Section: beats {section[0]:g} to {section[1]:g}')
    if SY.is_synth(sset):
        summary.append(f'Sound set: your {set_label(sset)} V2 voice on the melody slots (chord slots keep the classic chord sounds). ' + SYNTH_NOTE)
        n = sum(1 for k, *_ in steps if k == 'line')
        if n >= 3: summary.append(DSP_WARN.format(n=n))
    if dropped_lines: summary.append('Not included: ' + ', '.join(f"{l['name']} ({len(l['notes'])} notes)" for l in dropped_lines))
    if acc >= 3 and any(slot_acc(i) != acc for i in range(len(steps))):
        summary.append('Accuracy per slot: ' + ', '.join(f'{"ABCD"[i]} {slot_acc(i) if slot_acc(i) >= 3 else "notes only"}' for i in range(len(steps))))
    if top >= 3 and sset == 'sid' and not any(lns) and any(k == 'line' for k, *_ in steps): summary.append('Accuracy 3-4: no slot plays a SID voice line, so nothing more to follow.')
    preview = dict(bpm=bpm, spb=spb, parts=[dict(kind='chords', k=k, rows=st, avg=l['avg']) if kind == 'chords' else dict(kind='line', steps=st, avg=l['avg'])
                                            for (kind, k, st), l in zip(steps, chosen)])
    return dict(chain=False, name=S['name'], short=S['short'], steps=steps, roles=roles, ranges=ranges, nperf=nperf, per_perf=per_perf,
                nbars=nbars, spb=spb, g2bpm=g2bpm, div=div, note=note, secs=secs, report=report, summary=summary, control=control,
                loop=loop, sset=sset, lanes=lns, accuracy=acc, preview=preview)

def plan_chain(S, line, grid, section, bpm, pick_sound, sset='classic'):
    """One track over up to 4 slots per performance (see chainslots.py)."""
    import chainslots as CS
    src = line
    if section: line = clip(line, *section)
    spb = choose_grid([line], grid)
    g2bpm, div, note = clock_plan(bpm, spb)
    end = (section[1] - section[0]) if section else max(x[1] for x in line['notes']); total = int(math.ceil(end * spb / 16)) * 16
    st, dr = to_steps(line, spb, total); nbars = total // 16
    report = [f"{line['name']}: {len(line['notes'])} notes" + (f', {dr} merged by quantizing' if dr else '')]
    acc, L, slots = S.get('accuracy', 1), None, None
    if acc >= 3 and sset == 'sid' and S.get('regs') and line.get('voice') is not None:
        import lanes as LN
        L = LN.analyse(S['regs'], line['voice'], st, spb, section[0] if section else 0, acc, False)
    if L:
        slots = CS.lane_slots(L, nbars, S['short']); report[0] += '; ' + LN.describe(L)
        nperf = len(slots); used = [len(p) for p in slots]
        cap = max(c1 - c0 for p in slots for c0, c1 in p); per_perf = max(p[-1][1] - p[0][0] for p in slots)
    else:
        cap = CS.chain_capacity(sset=sset); per_perf = 4 * cap; nperf = math.ceil(nbars / per_perf)
        used = [math.ceil((min(nbars, (pi + 1) * per_perf) - pi * per_perf) / cap) for pi in range(nperf)]
    sound = pick_sound(line)
    secs = total / spb * 60 / bpm
    summary = [f"Source: {S['source']}", f'Tempo {bpm:.1f} BPM, grid {GRID_NAMES[spb]} -> G2 master clock {g2bpm} BPM (step clock = 1/96 divided by {div})',
               f'Length {nbars} x 16 steps, {int(secs // 60)}:{int(secs % 60):02d}; {nperf} performance(s), one track chained over '
               + ', '.join(str(u) for u in used) + f' slot(s), up to {cap} x 16 steps per slot',
               f"Track: {report[0]} (starts on variation {sound + 1} {set_names(sset)[sound]})"]
    if section: summary.insert(1, f'Section: beats {section[0]:g} to {section[1]:g}')
    if SY.is_synth(sset):
        summary.append(f'Sound set: your {set_label(sset)} V2 voice on every chain slot. ' + SYNTH_NOTE)
        if max(used) >= 3: summary.append(DSP_WARN.format(n=max(used)))
    if L: summary.append('Bars per chain slot: ' + '; '.join(', '.join(f'{CS.ROLES[i]} {c1 - c0}' for i, (c0, c1) in enumerate(p)) for p in slots)
                         + ' x 16 steps (the accuracy lanes take room, so each slot holds fewer bars).')
    elif acc >= 3: summary.append('Accuracy 3-4: the chained track is not a SID voice line, so it follows the notes only.')
    others = [l for l in S['lines'] if l is not src and l['kind'] == 'line']
    if others: summary.append('Not included: ' + ', '.join(f"{l['name']} ({len(l['notes'])} notes)" for l in others))
    return dict(chain=True, name=S['name'], short=S['short'], st=st, cap=cap, sound=sound, sset=sset, used=used, roles=[sound], nperf=nperf,
                lanes=L, slots=slots, accuracy=acc,
                per_perf=per_perf, nbars=nbars, spb=spb, g2bpm=g2bpm, div=div, note=note, secs=secs, report=report, summary=summary,
                preview=dict(bpm=bpm, spb=spb, parts=[dict(kind='line', steps=st, avg=line['avg'])]))

def write(P, outdir):
    """Build the patches of a plan() into outdir (slow: g2ools). -> paths of the written performances."""
    os.makedirs(outdir, exist_ok=True)
    files = _write_chain(P, outdir) if P['chain'] else _write_parts(P, outdir)
    open(f'{outdir}/CONVERSION.txt', 'w', encoding='utf-8', newline='\n').write('\n'.join(P['summary']) + '\n')
    return files

def slot_global_knobs(pf, sy, si):
    """Performance knobs of a slot: cutoff (knob si), amp release (4 + si), amp attack (8 + si), when the slot has them."""
    gk = []
    if sy.get('flt') is not None: gk.append((si, si, find(pf, sy['flt'].name).params.Freq))
    am = find(pf, sy['amp'].name) if sy.get('amp') is not None else None
    if am is not None and hasattr(am.params, 'Release'): gk.append((4 + si, si, am.params.Release))
    if am is not None and hasattr(am.params, 'Attack'): gk.append((8 + si, si, am.params.Attack))
    return gk

def _write_parts(P, outdir):
    name, short, nperf, div = P['name'], P['short'], P['nperf'], P['div']
    files = []
    for pi, (b0, b1) in enumerate(P['ranges']):
        tag = f' {pi + 1}of{nperf}' if nperf > 1 else ''
        slots, gk = [], []
        for si, (kind, k, st) in enumerate(P['steps']):
            ppath = f'{outdir}/{name}{tag} {"ABCD"[si]}.pch2'
            if kind == 'chords':
                c0, c1 = b0 * 16 // k, b1 * 16 // k                  # chord steps of this performance
                nseq = math.ceil((c1 - c0) / 16); last = (c1 - c0) - 16 * (nseq - 1)
                rb = [[row[c0 + 16 * q: min(c1, c0 + 16 * q + 16)] for q in range(nseq)] for row in st]
                rb = [[bar + [(bar[-1][0], 0)] * (16 - len(bar)) for bar in rows] for rows in rb]   # pad the last sequencer
                pf, sy = C.chord_patch(rb, k, P['roles'][si], ppath, last_len=last, loop=P['loop'], div=div)
            else:
                bars = [st[16 * b:16 * b + 16] for b in range(b0, b1)]
                L = (P.get('lanes') or [None] * 4)[si]
                pf, sy = part_patch('', bars, P['roles'][si], ppath, loop=P['loop'], div=div, sset=P['sset'],
                                    lanes=L, lrange=(b0, b1))
            slots.append(dict(name=f'{short} {"ABCD"[si]}', patch=pf, enabled=1, keyboard=0))
            gk += slot_global_knobs(pf, sy, si)
        if P['control']:
            D = control_patch(f'{outdir}/{name}{tag} Control.pch2')
            slots.append(dict(name=f'{short[:9]} Ctrl', patch=D, enabled=1, keyboard=1))
            cs = len(slots) - 1                                     # the control slot follows the parts
            gk += [(3, cs, find(D, 'Room').params.Time), (7, cs, find(D, 'Return L').params.Lev1), (11, cs, find(D, 'Return R').params.Lev1)]
        while len(slots) < 4:
            slots.append(dict(name='Free', patch=free_patch(f'{outdir}/Free.pch2'), enabled=0, keyboard=0))
        pp = f'{outdir}/{name}{tag}.prf2'
        write_prf2(pp, slots, bpm=P['g2bpm'], global_knobs=gk); files.append(pp)
        if os.path.getsize(pp) > 65535: raise RuntimeError(f'{os.path.basename(pp)} came out over 64 KB: please report this file.')
    return files

def _write_chain(P, outdir):
    import chainslots as CS
    name, short, nperf, cap, per_perf, st = P['name'], P['short'], P['nperf'], P['cap'], P['per_perf'], P['st']
    rest = [(REST, 0)] * 16
    files = []
    L = P.get('lanes')
    for pi in range(nperf):
        b0, b1 = pi * per_perf, min(P['nbars'], (pi + 1) * per_perf)
        tag = f' {pi + 1}of{nperf}' if nperf > 1 else ''
        slots, gk = [], []
        for si in range(P['used'][pi]):
            if L: c0, c1 = P['slots'][pi][si]; bars = [st[16 * b:16 * b + 16] for b in range(c0, c1)]        # lanes: no padding
            else:
                c0 = b0 + si * cap; c1 = min(b1, c0 + cap)
                bars = [st[16 * b:16 * b + 16] for b in range(c0, c1)] + [rest] * (cap - (c1 - c0))
            pf, sy = CS.chain_slot(CS.ROLES[si], bars, P['sound'], f'{outdir}/{name}{tag} {CS.ROLES[si]}.pch2', P['div'], P['sset'],
                                   lanes=L, lrange=(c0, c1))
            slots.append(dict(name=f'{short} {CS.ROLES[si]}', patch=pf, enabled=1, keyboard=0))
            gk += slot_global_knobs(pf, sy, si)
        while len(slots) < 4: slots.append(dict(name='Free', patch=free_patch(f'{outdir}/Free.pch2'), enabled=0, keyboard=0))
        pp = f'{outdir}/{name}{tag}.prf2'; write_prf2(pp, slots, bpm=P['g2bpm'], global_knobs=gk); files.append(pp)
        if os.path.getsize(pp) > 65535: raise RuntimeError(f'{os.path.basename(pp)} came out over 64 KB: please report this file.')
    return files


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('midi', nargs='?'); ap.add_argument('--out'); ap.add_argument('--list', action='store_true')
    ap.add_argument('--pick', help='comma-separated line numbers from --list, in slot order')
    ap.add_argument('--parts', type=int, default=3, choices=(1, 2, 3, 4), help='part slots (4 = no control/reverb slot)')
    ap.add_argument('--grid', type=int, choices=(2, 3, 4, 6, 8, 12), help='steps per beat (4 = 16ths). Default: auto')
    ap.add_argument('--sound', type=int, choices=range(1, 9), help='starting variation/sound 1-8 for every slot (default: 1 Soft Keys, 8 Bass for a low bottom line)')
    ap.add_argument('--bends', choices=('main', 'follow', 'off'), default='main', help='pitch bend: main pitch per note (default), follow in semitone steps, or ignore')
    ap.add_argument('--accuracy', type=int, default=1, choices=(1, 2, 3, 4), help='SID files: 1 notes (default), 2 + arpeggio chords (noise drums skipped), '
                    '3 + waveform, pulse width and filter from the tune, 4 + sweeps, ring mod and sync (fewer bars per performance)')
    ap.add_argument('--slot-accuracy', help='SID files at accuracy 3-4: a level per slot, comma-separated in slot order '
                    '(1 = notes only, 3, 4; never above --accuracy), e.g. 4,1,3')
    ap.add_argument('--sounds', help='sound set for melody/chain slots: classic (MIDI), sid, or one of your synths by folder name, '
                    'e.g. "Sequential OB-6" (default: sid for .sid files, else classic). --synths lists them')
    ap.add_argument('--synths', action='store_true', help=f'list your V2 synths (read from {SY.SYNTH_DIR}; set MIDI2G2_SYNTHS to change) and stop')
    ap.add_argument('--chain', action='store_true', help='play ONE track across slots A -> B -> C -> D (longer pieces; no control slot)')
    ap.add_argument('--song', type=int, help='NSF / NSFe / SID files: which song of the file (default: its starting song)')
    ap.add_argument('--start', type=float, help='convert only a section: first beat (quarter notes from the start of the file)')
    ap.add_argument('--end', type=float, help='section end in beats (default: end of the file)')
    ap.add_argument('--no-loop', action='store_true'); ap.add_argument('--bpm', type=float, help='override the file tempo')
    a = ap.parse_args()
    if a.synths:
        av = SY.available()
        if not av: print(f'No V2 synth performances found in {SY.SYNTH_DIR}')
        for v in av.values(): print(f"{v['name']}: {os.path.basename(v['perf'])}; sounds " + ', '.join(f'{i + 1} {n}' for i, n in enumerate(v['sounds'])))
        return
    if not a.midi: ap.error('give a MIDI / NSF / SID file')
    try: a.sounds = sound_set(a.sounds)
    except ValueError as e: raise SystemExit(str(e))
    try: S = load_song(a.midi, a.bends, a.song, a.accuracy)
    except ValueError as e: raise SystemExit(str(e))
    lines, info = S['lines'], S['info']
    if info: print(f"{S['kind']}: {info['title'] or 'untitled'}, song {info['song']} of {info['songs']}" + (f", loop found after {info['loop_end']} frames" if info['loop_end'] else ', no loop found (4 minutes read)'))
    if a.list or not lines:
        for l in lines: print(f"{l['id']:3d}  {len(l['notes']):5d} notes  avg {l['avg']:5.1f}  {l['name']}" + ('  [chords]' if l['kind'] == 'chords' else '') + (f"  (GM {l['program'] + 1} {GM_NAMES[l['program']]})" if l.get('program') is not None else ''))
        return
    section = None
    if a.start is not None or a.end is not None:
        file_end = max(x[1] for l in lines for x in l['notes'])
        section = (max(0.0, a.start or 0.0), min(file_end, a.end) if a.end is not None else file_end)
        if section[0] >= section[1]: raise SystemExit('--start must be before --end')
    try:
        P = plan(S, pick=[int(x) for x in a.pick.split(',')] if a.pick else None, parts=a.parts, grid=a.grid, sound=a.sound,
                 chain=a.chain, section=section, bpm=a.bpm, loop=not a.no_loop, sset=a.sounds,
                 accs=[int(x) for x in a.slot_accuracy.split(',')] if a.slot_accuracy else None)
    except ValueError as e: raise SystemExit(str(e))
    if P['note']: print('! ' + P['note'])
    files = write(P, a.out or os.path.join(os.path.dirname(os.path.abspath(a.midi)), f"{S['name']} G2"))
    print('\n'.join(P['summary'])); print('wrote', *files, sep='\n  ')


if __name__ == '__main__':
    main()

"""Your own G2 synths as sound sets: a melody or chain slot plays the song's line on a synth you built.

A synth is a folder under SYNTH_DIR (default ~/pdf/G2 Synths, or the MIDI2G2_SYNTHS environment variable) that holds a
V2 performance: "<name> V2.prf2" (or "V2b"), not the Unison / Stack ones. Its slot A is the synth's voice patch.
The adapter turns that keyboard patch into a midi2g2 slot:
  - one mono voice; the 8 variations stay the synth's 8 sounds, its knob pages, CCs and morphs stay as they are;
  - the Keyboard module goes: its pitch and note outputs take the sequencer's held pitch (+ transpose from Bus 1),
    its gate takes the converter's gate (retrigger on new notes), velocity becomes a fixed 100;
  - keyboard tracking (Kbt) is switched off and the same amount of the sequencer's pitch goes into each module's
    Pitch input instead (oscillators 100 %, filters 25-100 % per variation), so nothing depends on keys being held;
  - the synth's own sequencer lanes from other slots (2-In / 4-In on a bus) are removed; a bus link from its own FX
    area to its voice (Prophet-10 global LFO) is folded: those FX modules move into the voice area (one voice = once);
  - FX-area modules that follow the keys (MonoKey, Kbt) get the pitch over Fx 3/4 from the voice area;
  - the output goes to Out 1/2, with a reverb send on Bus 3 like the other slots.
Lanes from other slots (the synth's FX-SEQ slot) and its EFFECT B are not part of the voice patch, so they are not used."""
import os, re, glob
from g2lib import *

SYNTH_DIR = os.environ.get('MIDI2G2_SYNTHS') or os.path.join(os.path.expanduser('~'), 'pdf', 'G2 Synths')
PREFIX = 'synth:'                                # sound-set value of a synth: 'synth:<folder name>'
BUS_IN = {'2-In': {2: (4,), 3: (5,)}, '4-In': {1: (4, 5)}}               # Source -> buses read (4 = Bus 1/2, 5 = Bus 3/4)
BUS_OUT = {'2-Out': {4: 4, 5: 5}, '4-Out': {2: (4, 5)}}                 # Destination -> bus written
MAIN, FX34_OUT, FX34_IN, REV_BUS = 0, 3, 1, 5   # 2-Out dest Out 1/2, 2-Out dest Fx 3/4, Fx-In source Fx 3/4, Bus 3/4
CLASSIC_HINTS = [('KEYS', 'BASIC'), ('ORGAN', 'BASIC'), ('SQUARE', 'PULSE', 'LEAD'), ('PULSE', 'PWM', 'LEAD'),
                 ('BRASS', 'SAW', 'LEAD'), ('PLUCK', 'BELL', 'ARP'), ('STRING', 'PAD'), ('BASS',)]   # per classic sound

_AV = None
def available(refresh=False):
    """{sound-set value: dict(name, folder, perf, sounds[8])} of the synths found in SYNTH_DIR (V2 performances only)."""
    global _AV
    if _AV is not None and not refresh: return _AV
    out = {}
    for folder in sorted(glob.glob(os.path.join(SYNTH_DIR, '*'))):
        if not os.path.isdir(folder) or os.path.basename(folder).startswith(('_', '.')): continue
        perfs = [p for p in glob.glob(os.path.join(folder, '*.prf2'))
                 if re.search(r' V2b?\.prf2$', os.path.basename(p)) and not re.search(r'unison|stack', os.path.basename(p), re.I)]
        if not perfs: continue
        perf = sorted(perfs, key=lambda p: (len(os.path.basename(p)), not p.endswith('V2b.prf2')))[0]
        name = os.path.basename(folder)
        out[PREFIX + name] = dict(name=name, folder=folder, perf=perf, sounds=_sound_names(folder))
    _AV = out
    return out

def is_synth(sset): return isinstance(sset, str) and sset.startswith(PREFIX)

def _sound_names(folder):
    """The 8 variation names from the synth's V2 notes (table under '## The 8 variations'), else 'Variation n'."""
    names = [f'Variation {i + 1}' for i in range(8)]
    notes = sorted(glob.glob(os.path.join(folder, '* V2 - notes.md')) + glob.glob(os.path.join(folder, '* V2b - notes.md')))
    if not notes: return names
    text = open(notes[0], encoding='utf-8', errors='replace').read()
    m = re.search(r'^## The 8 variations\s*$(.*?)(?=^## )', text, re.M | re.S)
    if not m: return names
    rows = re.findall(r'^\| ([1-8]) \| ([^|]+?) \|', m.group(1), re.M) or re.findall(r'^([1-8])\. \*\*([^*]+)\*\*', m.group(1), re.M)
    for n, label in rows:
        i = int(n) - 1
        if names[i].startswith('Variation'): names[i] = label.strip().title()[:24]
    return names

def from_classic(sset, classic):
    """The synth variation closest to a classic sound (bass -> a BASS variation ...), else variation 1."""
    sounds = [s.upper() for s in available()[sset]['sounds']]
    for hint in CLASSIC_HINTS[classic]:
        for i, s in enumerate(sounds):
            if hint in s: return i
    return 0

# ---------------------------------------------------------------- patch surgery helpers
def _fix_indexes(area):
    used = {m.index for m in area.modules}
    area.free_indexes = [i for i in range(1, 256) if i not in used]

def _cables(conn): return list(conn.cables)

def _feeds(out_conn):
    """Inputs fed straight from an output (cables whose source is this output)."""
    return [c.dest for c in out_conn.cables if c.source is out_conn]

def _rewire(area, old_out, new_out, color=None):
    """Every input fed by old_out is fed by new_out instead."""
    for c in _cables(old_out):
        if c.source is not old_out: continue
        dest, col = c.dest, c.color if color is None else color
        area.disconnect(c); area.connect(new_out, dest, col)

def _delete(area, m):
    for conn in list(m.inputs) + list(m.outputs):
        for c in _cables(conn):
            if c in area.cables: area.disconnect(c)
    area.del_module(m)

def _driver(inp):
    """The output (or input, for an input-to-input cable) feeding an input, or None."""
    for c in inp.cables:
        if c.dest is inp: return c.source
    return None

class _Col:
    """New modules go in fresh columns to the right of the synth."""
    def __init__(self, area): self.area, self.col, self.st = area, max([m.horiz for m in area.modules] + [-1]) + 1, None
    def add(self, kind, name, color=None):
        if self.st is None or self.st.v > 40: self.st = Stack(self.area, self.col); self.col += 1
        return self.st.add(kind, name, color)

def _mix(col, name, levels=127):
    m = col.add('Mix1-1A', name, color=MC.blue1); setp(m.params.Lev, levels); setp(m.params.On, 1); setp(m.params.ExpLin, 1)
    return m

def _kbt_fraction(p):
    """Fraction of keyboard tracking per variation (Kbt_1: on/off, Kbt_4: 0, 25 ... 100 %)."""
    return [v / 4 if p.module.type.shortnm.startswith('Flt') else float(v > 0) for v in p.variations[:8]]

# ---------------------------------------------------------------- the adapter
def load(sset, buses=True):
    """Load the synth's voice patch and adapt it. -> (pch2, P, sy, col): sy has the converter's note-logic keys
    (cmp, th, g1, g2, gate_targets, flt, amp) and col is the first free voice column (clock, then sequencers).
    buses=False (chain mode): no transpose input and no reverb send (the chain slots use the buses)."""
    info = available()[sset]
    perf = read_prf2(info['perf']); P = perf.slots[0].patch
    pch2 = Pch2File(os.path.join(G2OOLS, 'initpatch.pch2')); pch2.patch = P
    V, FX = P.voice, P.fx
    for A in (V, FX): _fix_indexes(A)
    notes = []
    d = P.description; d.voices = 1; d.monopoly = 1

    _fold_bus_links(P, notes)
    # sequencer lanes from other slots: inputs from a bus nobody in this patch writes
    for A in (V, FX):
        for m in list(A.modules):
            if m.type.shortnm in BUS_IN and m.params.Source.variations[0] in BUS_IN[m.type.shortnm]:
                _delete(A, m); notes.append(f'removed {m.name} (lanes from another slot)')
    # outputs to a bus (EFFECT B in another slot) -> Out 1/2
    outs = []
    for A in (V, FX):
        for m in A.modules:
            if m.type.shortnm in BUS_OUT:
                dest = m.params.Destination.variations[0]
                if dest in BUS_OUT[m.type.shortnm]: setp(m.params.Destination, MAIN); dest = MAIN
                if m.type.shortnm == '2-Out' and dest == MAIN: outs.append((A, m))
    if any(m.type.shortnm in ('2-Out', '4-Out') and m.params.Destination.variations[0] == FX34_OUT for m in V.modules):
        raise ValueError(f"{info['name']}: the voice already uses Fx 3/4, the adapter needs it.")

    vc = _Col(V); fxc = []
    def fx_col():
        if not fxc: fxc.append(_Col(FX))
        return fxc[0]
    nl = vc.add('Name', 'MIDI2G2 NOTES')
    tin = None
    if buses: tin = vc.add('2-In', 'Transpose Bus1'); setp(tin.params.Source, 2); setp(tin.params.Active, 1); setp(tin.params.Pad, 2)
    cmp_ = vc.add('CompLev', 'Note On', color=MC.yellow1); setp(cmp_.params.C, 64 - 60)
    g1 = vc.add('Gate', 'Gate Logic A', color=MC.yellow1); g1.modes[0].value = 0; g1.modes[1].value = 3
    g2 = vc.add('Gate', 'Gate Logic B', color=MC.yellow1); g2.modes[0].value = 0; g2.modes[1].value = 0
    th = vc.add('T&H', 'Hold Pitch', color=MC.blue1)
    con(V, cmp_.outputs.Out, g1.inputs.In1_1, YEL)
    con(V, g1.outputs.Out1, g2.inputs.In1_1, YEL); con(V, g1.outputs.Out2, g2.inputs.In1_2, YEL)
    con(V, g1.outputs.Out1, th.inputs.Ctrl, YEL)
    kp = _mix(vc, 'Key Pitch')                                        # held pitch + transpose = what the keys were
    con(V, th.outputs.Out, kp.inputs.Chain, BLUE)                     # the pitch on Chain (always x1), transpose on In
    if tin: con(V, tin.outputs.OutL, kp.inputs.In, BLUE)
    vel = vc.add('Constant', 'Velocity 100', color=MC.blue1); setp(vel.params.Level, 100); setp(vel.params.BipUni, 1)
    pitch = kp.outputs.Out
    targets = []

    # the Keyboard module
    for m in [m for m in V.modules if m.type.shortnm == 'Keyboard']:
        for oname, new in (('Pitch', pitch), ('Note', pitch), ('Lin', vel.outputs.Out), ('Exp', vel.outputs.Out), ('Release', vel.outputs.Out)):
            _rewire(V, getattr(m.outputs, oname), new)
        targets += _feeds(m.outputs.Gate)
        for c in _cables(m.outputs.Gate):
            if c.source is m.outputs.Gate: V.disconnect(c)
        _delete(V, m)

    # FX area: pitch and gate over Fx 3/4 when something there follows the keys
    fx_pitch = fx_gate = None
    def fx_link():
        nonlocal fx_pitch, fx_gate
        if fx_pitch is None:
            so = vc.add('2-Out', 'Pitch To FX'); setp(so.params.Destination, FX34_OUT); setp(so.params.Active, 1); setp(so.params.Pad, 0)
            con(V, pitch, so.inputs.InL, BLUE); targets.append(so.inputs.InR)
            fi = fx_col().add('Fx-In', 'Pitch From Voice'); setp(fi.params.Source, FX34_IN); setp(fi.params.Active, 1); setp(fi.params.Pad, 2)
            fx_pitch, fx_gate = fi.outputs.OutL, fi.outputs.OutR
        return fx_pitch, fx_gate
    for m in [m for m in FX.modules if m.type.shortnm in ('MonoKey', 'Keyboard')]:
        if any(c.source.module is m for o in m.outputs for c in o.cables):
            fp, fg = fx_link()
            for oname in [o.type.name for o in m.outputs]:
                o = getattr(m.outputs, oname)
                new = fp if oname in ('Pitch', 'Note') else fg if oname == 'Gate' else None
                if new is None:
                    if _feeds(o): notes.append(f'{m.name}.{oname} left as it was (velocity in the FX area)')
                    continue
                _rewire(FX, o, new)
        _delete(FX, m); notes.append(f'{m.name} now follows the sequencer')

    # keyboard tracking -> the same amount of the sequencer's pitch
    tracks = {}
    for A in (V, FX):
        for m in list(A.modules):
            kb = next((p for p in m.params if p.type.name == 'Kbt'), None)
            if kb is None or not any(kb.variations[:8]): continue
            if not hasattr(m.inputs, 'Pitch'): notes.append(f'{m.name}: keyboard tracking kept (no Pitch input)'); continue
            frac = tuple(_kbt_fraction(kb))
            src = pitch if A is V else fx_link()[0]
            if any(f != 1.0 for f in frac):
                key = (A is V, frac)
                if key not in tracks:
                    t = _mix(vc if A is V else fx_col(), f'Key Track {len(tracks) + 1}', [round(127 * f) for f in frac])
                    con(A, src, t.inputs.In, BLUE); tracks[key] = t.outputs.Out
                src = tracks[key]
            old = _driver(m.inputs.Pitch)
            if old is None: con(A, src, m.inputs.Pitch, BLUE)
            else:
                ps = _mix(vc if A is V else fx_col(), f'{m.name[:10]} Pitch')
                for c in _cables(m.inputs.Pitch):
                    if c.dest is m.inputs.Pitch and c.source is old: A.disconnect(c)
                con(A, old, ps.inputs.In, BLUE); con(A, src, ps.inputs.Chain, BLUE); con(A, ps.outputs.Out, m.inputs.Pitch, BLUE)
            setp(kb, 0)

    # reverb send next to the main output
    snd = None
    if buses and outs:
        A, o = outs[-1]
        src = _driver(o.inputs.InL)
        if src is not None:
            snd = (vc if A is V else fx_col()).add('2-Out', 'Rev Send B3'); setp(snd.params.Destination, REV_BUS); setp(snd.params.Active, 1); setp(snd.params.Pad, 0)
            con(A, src, snd.inputs.InL, RED)
    for m in V.modules:                                               # envelopes with nothing on Gate follow the keys
        if m.type.shortnm.startswith('Env') and hasattr(m.inputs, 'Gate') and not m.inputs.Gate.cables: targets.append(m.inputs.Gate)
    if not targets: raise ValueError(f"{info['name']}: no keyboard gate found in the voice patch.")
    if buses:
        for t in targets: con(V, g2.outputs.Out1, t, YEL)
    flts = [m for m in V.modules if m.type.shortnm.startswith('Flt') and hasattr(m.params, 'Freq')]
    flt = next((m for m in flts if not re.search(r'HIGH|HP', m.name, re.I)), flts[0] if flts else None)
    envs = [m for m in V.modules if m.type.shortnm in ('EnvADSR', 'ModADSR', 'EnvADDSR')]
    amp = next((m for m in envs if re.search(r'AMP|LOUD|VCA', m.name, re.I)), envs[-1] if envs else None)
    P.description.variation = 0
    sy = dict(cmp=cmp_, th=th, g1=g1, g2=g2, gate_targets=targets, flt=flt, amp=amp, snd=snd, notes=notes)
    return pch2, P, sy, vc.col

def _fold_bus_links(P, notes):
    """A bus written by the patch's own FX area and read by its voice area: move the FX modules that feed it into the
    voice area (a mono slot has one voice, so 'once in the FX area' and 'in the voice' are the same) and cable directly."""
    V, FX = P.voice, P.fx
    for o in [m for m in FX.modules if m.type.shortnm == '2-Out' and m.params.Destination.variations[0] in (4, 5)]:
        bus = o.params.Destination.variations[0]
        ins = [m for m in V.modules if m.type.shortnm == '2-In' and bus in BUS_IN['2-In'].get(m.params.Source.variations[0], ())]
        if not ins: continue
        group, todo = set(), [o]                                  # everything upstream of the 2-Out
        while todo:
            m = todo.pop()
            if m in group: continue
            group.add(m)
            for i in m.inputs:
                for c in i.cables:
                    other = c.source if c.dest is i else c.dest
                    if other.module not in group: todo.append(other.module)
        if any(m.type.shortnm in ('Fx-In', '2-In', '4-In') for m in group): continue    # depends on audio from the voice: leave it
        if any(c.dest.module not in group for m in group for out_ in m.outputs for c in out_.cables if c.source is out_):
            continue                                              # also feeds the FX chain: leave it
        labels = [m for m in FX.modules if m.type.shortnm == 'Name' and m.horiz in {g.horiz for g in group}]
        col0 = max(m.horiz for m in V.modules) + 1
        cols = sorted({m.horiz for m in group | set(labels)})
        cables = [c for c in FX.cables if c.source.module in group or c.dest.module in group]
        for c in cables: FX.disconnect(c)
        for m in sorted(group | set(labels), key=lambda m: m.index):
            if m is o: continue
            FX.del_module(m); m.area = V; m.index = V.free_indexes.pop(0); m.horiz = col0 + cols.index(m.horiz); V.modules.append(m)
        for c in cables:
            if c.dest.module is o: continue
            V.connect(c.source, c.dest, c.color)
        for side in ('L', 'R'):
            src = next((c.source for c in cables if c.dest is getattr(o.inputs, 'In' + side)), None)
            for i in ins:
                outc = getattr(i.outputs, 'Out' + side)
                if src is None: continue
                _rewire(V, outc, src)
        FX.del_module(o)
        for i in ins: _delete(V, i)
        notes.append(f'{o.name}: moved its {len(group) - 1} FX modules into the voice area')

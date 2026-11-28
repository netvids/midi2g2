"""The "SID" sound set: a SID-style voice for melody and chain slots, as an alternative to the classic synth.

The voice is built from sid_voice.json: one SID oscillator (phase accumulator with triangle fold, sawtooth, pulse
comparator with pulse-width sweep, mixed waveform and noise, picked by a waveform switch), its ADSR, and a 6581-style
multimode filter (low/band/high pass with drive and its own envelope) in the FX area. The 8 variations are 8 sounds.
The converter's note logic drives it: pitch from the sequencers (held by T&H), gate with retrigger on new notes.
Only audio and the gate lane go to the FX area; the pitch stays in the voice area."""
import json, os
from g2lib import *

SPEC = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'sid_voice.json')))
SID_SOUNDS = ['SID Pulse', 'SID PWM Lead', 'SID Saw', 'SID Triangle', 'SID Mixed Pluck', 'SID Filter Sweep', 'SID PWM Pluck', 'SID Noise']
SID_FROM_CLASSIC = [3, 3, 0, 1, 2, 6, 5, 2]       # classic sound index -> closest SID variation (keeps the per-part choice)

def sid_synth(V, FX, sound, buses=True):
    """Note logic + SID voice in the voice area (cols 1-2), SID filter in the FX area. Same return keys as the classic
    synth where they apply, plus 'gate_targets': the inputs the final gate must reach."""
    f = Stack(V, 1); f.label('NOTE LOGIC')
    tin = None
    if buses: tin = f.add('2-In', 'Transpose Bus1'); setp(tin.params.Source, 2); setp(tin.params.Active, 1); setp(tin.params.Pad, 2)
    cmp_ = f.add('CompLev', 'Note On', color=MC.yellow1); setp(cmp_.params.C, 64 - 60)
    g1 = f.add('Gate', 'Gate Logic A', color=MC.yellow1); g1.modes[0].value = 0; g1.modes[1].value = 3     # AND / NOR
    g2 = f.add('Gate', 'Gate Logic B', color=MC.yellow1); g2.modes[0].value = 0; g2.modes[1].value = 0
    th = f.add('T&H', 'Hold Pitch', color=MC.blue1)
    con(V, cmp_.outputs.Out, g1.inputs.In1_1, YEL)
    con(V, g1.outputs.Out1, g2.inputs.In1_1, YEL); con(V, g1.outputs.Out2, g2.inputs.In1_2, YEL)
    con(V, g1.outputs.Out1, th.inputs.Ctrl, YEL)
    mods = {}
    for key, area, stacks in (('voice', V, [Stack(V, 2)]), ('fx', FX, [Stack(FX, 0), Stack(FX, 1)])):
        st = stacks[0]
        st.label('SID OSCILLATOR' if key == 'voice' else 'SID 6581 SECTION')
        for i, s in enumerate(SPEC[key]):
            if key == 'fx' and i == 6: st = stacks[1]
            m = st.add(s['type'], s['name'], color=s['color'])
            for pname, vals in s['params'].items(): setp(getattr(m.params, pname), vals[:8])
            for k, v in enumerate(s['modes']): m.modes[k].value = v
            mods[s['name']] = m
    for key, a, ao, b, bi, colr in SPEC['cables']:
        con(V if key == 'voice' else FX, getattr(mods[a].outputs, ao), getattr(mods[b].inputs, bi), colr)
    con(V, th.outputs.Out, mods['PITCH 1'].inputs.In1, BLUE)
    if tin: con(V, tin.outputs.OutL, mods['PITCH 1'].inputs.In3, BLUE)
    targets = [mods['ENVELOPE 1'].inputs.Gate, mods['PW SYNC 1'].inputs.In, mods['TO FX AREA'].inputs.In3]
    if buses:
        for t in targets: con(V, g2.outputs.Out1, t, YEL)
    snd = None
    if buses:
        snd = Stack(FX, 2).add('2-Out', 'Rev Send B3'); setp(snd.params.Destination, 5); setp(snd.params.Active, 1); setp(snd.params.Pad, 0)
        con(FX, mods['FILTER MODE'].outputs.Out, snd.inputs.InL, RED)
    return dict(cmp=cmp_, th=th, g1=g1, g2=g2, snd=snd, flt=mods['SID FILTER'], amp=mods['ENVELOPE 1'], fe=mods['FILTER ENV'],
                wave=mods['WAVEFORM 1'], pw=mods['PW SWEEP 1'], depth=mods['ENV DEPTH'], level=mods['LEVEL 1'], gate_targets=targets)

def sid_knobs(P, sy):
    knobs(P, 'A1', [sy['flt'].params.Freq, sy['flt'].params.Res, sy['depth'].params.Level, sy['amp'].params.Attack,
                    sy['amp'].params.Decay, sy['amp'].params.Sustain, sy['amp'].params.Release, P.settings.patchvol])
    knobs(P, 'A2', [sy['fe'].params.Attack, sy['fe'].params.Decay, sy['fe'].params.Sustain, sy['fe'].params.Release,
                    sy['wave'].params.Sel, sy['pw'].params.Rate, sy['pw'].params.Phase, sy['level'].params.Lev])
    cc(P, 74, sy['flt'].params.Freq); cc(P, 71, sy['flt'].params.Res); cc(P, 73, sy['amp'].params.Attack); cc(P, 72, sy['amp'].params.Release)

"""The "SID" sound set: a SID-style voice for melody and chain slots, as an alternative to the classic synth.

The voice is built from sid_voice.json: one SID oscillator (phase accumulator with triangle fold, sawtooth, pulse
comparator with pulse-width sweep, mixed waveform and noise, picked by a waveform switch), its ADSR, and a 6581-style
multimode filter (low/band/high pass with drive and its own envelope) in the FX area. The 8 variations are 8 sounds.
The converter's note logic drives it: pitch from the sequencers (held by T&H), gate with retrigger on new notes.
Only audio and the gate lane go to the FX area; the pitch stays in the voice area."""
import json, os, math
from g2lib import *

SPEC = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'sid_voice.json')))
SID_SOUNDS = ['SID Pulse', 'SID PWM Lead', 'SID Saw', 'SID Triangle', 'SID Mixed Pluck', 'SID Filter Sweep', 'SID PWM Pluck', 'SID Noise']
SID_FROM_CLASSIC = [3, 3, 0, 1, 2, 6, 5, 2]       # classic sound index -> closest SID variation (keeps the per-part choice)
DRUM_SOUNDS = [  # drum slots (accuracy 2+): the SID voice on noise. name, decay ms, filter (type, Hz) or None, drive, noise width
    ('Noise Drums', 150, None, 24, 100), ('Tight Noise', 60, None, 24, 100), ('Long Noise', 400, None, 24, 100),
    ('Snappy', 120, ('hp', 1500), 24, 100), ('Deep', 200, ('lp', 700), 24, 100), ('Hats', 40, ('hp', 5000), 24, 100),
    ('Noise Wash', 900, None, 24, 100), ('Crunch', 150, None, 90, 60)]
def drum_default(decay_ms):
    """The unfiltered drum sound whose decay is nearest the tune's."""
    return min((0, 1, 2, 6), key=lambda i: abs(math.log(DRUM_SOUNDS[i][1] / max(1, decay_ms or 150))))

def sid_synth(V, FX, sound, buses=True, opts=None, drums=False):
    """Note logic + SID voice in the voice area (cols 1-2), SID filter in the FX area. Same return keys as the classic
    synth where they apply, plus 'gate_targets': the inputs the final gate must reach.
    drums: the 8 variations become DRUM_SOUNDS. opts (accuracy 3-4, see lanes.synth_opts): wave ('lane' = a Mux8-1
    picks the waveform from a lane, or a fixed waveform 0-4), ring (partner oscillator for ring mod / sync), pw ('lane'
    or a fixed raw level), filtered, res, modes (lp, bp, hp), cut ('lane' or a fixed raw cutoff), attack (ms of noise
    at each note start). Returns the inputs the lanes connect to: wave_ctrl, pw_in, partner_pitch, cut_in."""
    o = opts or {}
    spec_v = [dict(x, type='Mux8-1', params={}, modes=[]) if x['name'] == 'WAVEFORM 1' and o.get('wave') == 'lane' else x for x in SPEC['voice']]
    cables = [c for c in SPEC['cables'] if not (o.get('attack') and c[1] == 'WAVEFORM 1' and c[3] == 'ENVELOPE 1')]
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
    vst = Stack(V, 2)
    for key, area, stacks in (('voice', V, [vst]), ('fx', FX, [Stack(FX, 0), Stack(FX, 1)])):
        st = stacks[0]
        st.label('SID OSCILLATOR' if key == 'voice' else 'SID 6581 SECTION')
        for i, s in enumerate(spec_v if key == 'voice' else SPEC['fx']):
            if key == 'fx' and i == 6: st = stacks[1]
            m = st.add(s['type'], s['name'], color=s['color'])
            for pname, vals in s['params'].items(): setp(getattr(m.params, pname), vals[:8])
            for k, v in enumerate(s['modes']): m.modes[k].value = v
            mods[s['name']] = m
    for key, a, ao, b, bi, colr in cables:
        con(V if key == 'voice' else FX, getattr(mods[a].outputs, ao), getattr(mods[b].inputs, bi), colr)
    con(V, th.outputs.Out, mods['PITCH 1'].inputs.In1, BLUE)
    if tin: con(V, tin.outputs.OutL, mods['PITCH 1'].inputs.In3, BLUE)
    targets = [mods['ENVELOPE 1'].inputs.Gate, mods['PW SYNC 1'].inputs.In, mods['TO FX AREA'].inputs.In3]
    ext = {}
    if drums: _drums(mods)
    if o: ext = _apply(V, FX, vst, mods, o, tin, targets)
    if buses:
        for t in targets: con(V, g2.outputs.Out1, t, YEL)
    snd = None
    if buses:
        snd = Stack(FX, 2).add('2-Out', 'Rev Send B3'); setp(snd.params.Destination, 5); setp(snd.params.Active, 1); setp(snd.params.Pad, 0)
        con(FX, mods['FILTER MODE'].outputs.Out, snd.inputs.InL, RED)
    return dict(cmp=cmp_, th=th, g1=g1, g2=g2, snd=snd, flt=mods['SID FILTER'], amp=mods['ENVELOPE 1'], fe=mods['FILTER ENV'],
                wave=mods['WAVEFORM 1'], pw=mods['PW SWEEP 1'], depth=mods['ENV DEPTH'], level=mods['LEVEL 1'], gate_targets=targets, **ext)

def sid_knobs(P, sy):
    knobs(P, 'A1', [sy['flt'].params.Freq, sy['flt'].params.Res, sy['depth'].params.Level, sy['amp'].params.Attack,
                    sy['amp'].params.Decay, sy['amp'].params.Sustain, sy['amp'].params.Release, P.settings.patchvol])
    knobs(P, 'A2', [sy['fe'].params.Attack, sy['fe'].params.Decay, sy['fe'].params.Sustain, sy['fe'].params.Release,
                    sy['wave'].params.Sel if hasattr(sy['wave'].params, 'Sel') else None, sy['pw'].params.Rate, sy['pw'].params.Phase, sy['level'].params.Lev])
    cc(P, 74, sy['flt'].params.Freq); cc(P, 71, sy['flt'].params.Res); cc(P, 73, sy['amp'].params.Attack); cc(P, 72, sy['amp'].params.Release)

def _drums(mods):
    """The 8 variations as noise drums: short envelope, no sustain, optional filter, the tune's noise pitch."""
    col = lambda i: [d[i] for d in DRUM_SOUNDS]
    setp(mods['WAVEFORM 1'].params.Sel, 4)
    env = mods['ENVELOPE 1']
    setp(env.params.Attack, env_time(1)); setp(env.params.Decay, [env_time(ms) for ms in col(1)])
    setp(env.params.Sustain, 0); setp(env.params.Release, [env_time(min(ms, 80)) for ms in col(1)])
    filt = col(2)
    setp(mods['FILTER ROUTING'].params.On1, [int(f is not None) for f in filt]); setp(mods['FILTER ROUTING'].params.Lev1, 127)
    setp(mods['FILTER MODE'].params.On1, [int(f is not None and f[0] == 'lp') for f in filt])
    setp(mods['FILTER MODE'].params.On2, 0)
    setp(mods['FILTER MODE'].params.On3, [int(f is not None and f[0] == 'hp') for f in filt])
    setp(mods['SID FILTER'].params.Freq, [filter_freq(f[1]) if f else 96 for f in filt]); setp(mods['SID FILTER'].params.Res, 0)
    setp(mods['FILTER MOD'].params.Lev1, 0)
    setp(mods['6581 DRIVE'].params.Amount, col(3)); setp(mods['NOISE 1'].params.Width, col(4))

def _apply(V, FX, vst, mods, o, tin, targets):
    """The accuracy 3-4 changes (see sid_synth). Settings taken from the tune apply to all 8 variations."""
    ext = {}
    w = mods['WAVEFORM 1']
    if o.get('wave') == 'lane':
        ext['wave_ctrl'] = [w.inputs.Ctrl]
        if o.get('ring'):
            po = vst.add('OscB', 'PARTNER OSC', color=MC.blue1)
            for k, val in (('Waveform', 3), ('Shape', 0), ('FreqCoarse', 64), ('FreqFine', 64), ('Kbt', 0), ('PitchMod', 127), ('FreqMode', 0), ('Active', 1)):
                setp(getattr(po.params, k), val)
            rm = vst.add('LevMult', 'RING MOD', color=MC.blue1)
            so = vst.add('CompLev', 'SYNC ON', color=MC.yellow1); setp(so.params.C, 64 + 48)      # lane on input 7 or 8
            sg = vst.add('LevMult', 'SYNC GATE', color=MC.yellow1)
            con(V, mods['TRIANGLE 1'].outputs.Out, rm.inputs.In, RED); con(V, po.outputs.Out, rm.inputs.Mod, RED)
            con(V, po.outputs.Out, sg.inputs.In, RED); con(V, so.outputs.Out, sg.inputs.Mod, YEL)
            con(V, sg.outputs.Out, mods['ACCUMULATOR 1'].inputs.Sync, RED)
            if tin: con(V, tin.outputs.OutL, po.inputs.PitchVar, BLUE)
            con(V, rm.outputs.Out, w.inputs.In6, RED)
            ext['wave_ctrl'].append(so.inputs.In); ext['partner_pitch'] = po.inputs.Pitch
        else: con(V, mods['TRIANGLE 1'].outputs.Out, w.inputs.In6, RED)
        con(V, mods['ACCUMULATOR 1'].outputs.Out, w.inputs.In7, RED); con(V, mods['PULSE 1'].outputs.Out, w.inputs.In8, RED)
    elif o.get('wave') is not None: setp(w.params.Sel, o['wave'])
    pwm = mods['PULSE WIDTH 1']
    if o.get('pw') == 'lane':
        setp(pwm.params.Lev1, 0); setp(pwm.params.Lev2, 127); ext['pw_in'] = pwm.inputs.In2
    elif o.get('pw') is not None:
        c = vst.add('Constant', 'TUNE PW', color=MC.blue1); setp(c.params.Level, o['pw']); setp(c.params.BipUni, 0)
        setp(pwm.params.Lev1, 0); setp(pwm.params.Lev2, 127); con(V, c.outputs.Out, pwm.inputs.In2, BLUE)
    if 'filtered' in o:
        setp(mods['FILTER ROUTING'].params.On1, int(bool(o['filtered']))); setp(mods['FILTER ROUTING'].params.Lev1, 127)
    if o.get('filtered'):
        flt, fm = mods['SID FILTER'], mods['FILTER MOD']
        if o.get('res') is not None: setp(flt.params.Res, o['res'])
        if o.get('modes'):
            for k, on in zip(('On1', 'On2', 'On3'), o['modes']): setp(getattr(mods['FILTER MODE'].params, k), int(on))
        setp(fm.params.Lev1, 0)                                         # the tune's cutoff replaces the filter envelope
        if o.get('cut') == 'lane': setp(flt.params.Freq, 64); setp(fm.params.Lev2, 64); ext['cut_in'] = fm.inputs.In2
        elif o.get('cut') is not None: setp(flt.params.Freq, o['cut'])
    if o.get('attack'):
        xf = vst.add('X-Fade', 'NOISE ATTACK', color=MC.blue1); setp(xf.params.Mix, 0); setp(xf.params.MixMod, 127); setp(xf.params.LogLin, 1)
        pu = vst.add('Pulse', 'ATTACK TIME', color=MC.yellow1)
        setp(pu.params.Time, int(max(0, min(127, round(127 * math.log10(max(0.1, o['attack']) / 0.1) / 4))))); setp(pu.params.Range, 0)
        x2 = vst.add('Mix2-1B', 'ATTACK X2', color=MC.yellow1)
        for k, val in (('Lev1', 127), ('Lev2', 127), ('ExpLin', 1), ('Inv1', 0), ('Inv2', 0)): setp(getattr(x2.params, k), val)
        con(V, w.outputs.Out, xf.inputs.In1, RED); con(V, mods['NOISE 1'].outputs.Out, xf.inputs.In2, RED)
        con(V, xf.outputs.Out, mods['ENVELOPE 1'].inputs.In, RED)
        con(V, pu.outputs.Out, x2.inputs.In1, YEL); con(V, pu.outputs.Out, x2.inputs.In2, YEL); con(V, x2.outputs.Out, xf.inputs.Mod, YEL)
        targets.append(pu.inputs.In)
    return ext

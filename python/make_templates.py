"""Builds templates.json for the web version of midi2g2: for every bar count 1..64 the exact patch bytes
(as written into a .prf2) plus the bit position of every sequencer step, so the page only has to drop
the notes in. Verified by re-parsing with g2ools."""
import sys, os, json, base64, random, tempfile
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import midi2g2 as M
import chords as C
from g2lib import *
from g2lib import G2OOLS
from nord.g2.file import PatchDescription

TMP = tempfile.mkdtemp()

def blob(pf):
    buf = bytearray(1 << 20); mv = memoryview(buf)
    rest = pf.format_patch(pf.patch, mv)
    return bytes(buf[:len(buf) - len(rest)])

SSET = 'classic'                                  # sound set the melody / chain templates are built for
def build(n, note, trig, sound=0, div=1):
    bars = [[(note, trig)] * 16 for _ in range(n)]
    pf, _ = M.part_patch('t', bars, sound, f'{TMP}/t.pch2', loop=True, div=div, sset=SSET)
    return pf, blob(pf)

def field_starts(a, b):
    """Start bits of the 7-bit fields that differ completely between two blobs (value 0 vs 127): one per variation."""
    x = ''.join('1' if p != q else '0' for p, q in zip(bits(a), bits(b)))
    out, i = [], 0
    while True:
        i = x.find('1111111', i)
        if i < 0: break
        out.append(i); i += 7
    assert len(out) == 9 and x.count('1') == 63, (len(out), x.count('1'))
    return out

def bits(b): return ''.join(f'{x:08b}' for x in b)

def note_runs(a, b):
    """Positions where 112 consecutive bits differ (16 notes x 7 bits: 0 vs 127) - one per sequencer per variation."""
    x = ''.join('1' if p != q else '0' for p, q in zip(bits(a), bits(b)))
    runs, i = [], 0
    while True:
        i = x.find('1' * 112, i)
        if i < 0: break
        runs.append(i); i += 112
    return runs

def setbit_field(buf, pos, nbits, val):
    for k in range(nbits):
        byte, bit = divmod(pos + k, 8); mask = 0x80 >> bit
        if (val >> (nbits - 1 - k)) & 1: buf[byte] |= mask
        else: buf[byte] &= ~mask & 0xff

def melody_templates():
    """Melody slot templates (1..capacity bars) for the current sound set. -> (templates, last built patch)."""
    nv, nf = M.capacity(SSET); res = {}
    for n in range(1, nv + nf + 1):
        pa, A = build(n, 0, 0); pb, B = build(n, 127, 1); _, S = build(n, 0, 0, sound=7)
        assert len(A) == len(B) == len(S)
        runs = note_runs(A, B); assert len(runs) == 9 * n, (n, len(runs))
        dv = [i for i, (p, q) in enumerate(zip(bits(A), bits(S))) if p != q]; varpos = dv[-1] - 7
        # runs are in module-index order; map them back to bars via the module order in each area
        P = pa.patch
        order = []
        for area in (P.voice, P.fx):     # Parameters sections: voice area first, then FX area (checked below)
            seqs = sorted([m for m in area.modules if m.type.shortnm == 'SeqNote'], key=lambda m: m.index)
            order += [int(m.name.split()[1]) - 1 for m in seqs]
        bar_runs = [None] * n
        for k, bar in enumerate(order): bar_runs[bar] = runs[9 * k: 9 * k + 9]
        # verify: random notes/trigs + a default variation through the offsets, re-parse with g2ools
        buf = bytearray(A); want = [[(random.randint(5, 127), random.randint(0, 1)) for _ in range(16)] for _ in range(n)]
        for bar in range(n):
            for base in bar_runs[bar]:
                for i, (nt, tr) in enumerate(want[bar]):
                    setbit_field(buf, base + 7 * i, 7, nt); setbit_field(buf, base + 112 + 7 * i, 7, tr)
        setbit_field(buf, varpos, 8, 5)
        chk = Pch2File(); chk.parse_patch(chk.patch, memoryview(bytes(buf)))
        assert chk.patch.description.variation == 5
        for m in chk.patch.voice.modules + chk.patch.fx.modules:
            if m.type.shortnm != 'SeqNote': continue
            bar = int(m.name.split()[1]) - 1
            for i, (nt, tr) in enumerate(want[bar]):
                for v in range(9):
                    assert getattr(m.params, f'Seq1Step{i + 1}').variations[v] == nt
                    assert getattr(m.params, f'Seq2Step{i + 1}').variations[v] == tr
        _, Dv = build(n, 0, 0, div=128); div_pos = field_starts(A, Dv)
        res[n] = dict(blob=base64.b64encode(A).decode(), runs=bar_runs, var=varpos, div=div_pos)
        print(SSET, 'template', n, len(A), 'bytes ok')
    return res, pa

def chain_templates():
    """Chain slot templates (roles A-D) for the current sound set."""
    import chainslots as CS
    cap = CS.chain_capacity(sset=SSET); res = {}
    for role in CS.ROLES:
        mk = lambda note, trig, sound=0, div=1: CS.chain_slot(role, [[(note, trig)] * 16 for _ in range(cap)], sound, f'{TMP}/ch.pch2', div, SSET)
        pc, sy = mk(0, 0); A = blob(pc); B = blob(mk(127, 1)[0]); S = blob(mk(0, 0, 7)[0])
        runs = note_runs(A, B); assert len(runs) == 9 * cap
        dv = [i for i, (p, q) in enumerate(zip(bits(A), bits(S))) if p != q]; varpos = dv[-1] - 7
        seqs = sorted([m for m in pc.patch.voice.modules if m.type.shortnm == 'SeqNote'], key=lambda m: m.index)
        br = [None] * cap
        for j, m in enumerate(seqs): br[int(m.name.split()[1]) - 1] = runs[9 * j: 9 * j + 9]
        buf = bytearray(A); want = [[(random.randint(0, 127), random.randint(0, 1)) for _ in range(16)] for _ in range(cap)]
        for b in range(cap):
            for base in br[b]:
                for i, (nt, tr) in enumerate(want[b]): setbit_field(buf, base + 7 * i, 7, nt); setbit_field(buf, base + 112 + 7 * i, 7, tr)
        setbit_field(buf, varpos, 8, 4)
        chk = Pch2File(); chk.parse_patch(chk.patch, memoryview(bytes(buf))); assert chk.patch.description.variation == 4
        for m in chk.patch.voice.modules:
            if m.type.shortnm == 'SeqNote':
                b = int(m.name.split()[1]) - 1
                for i, (nt, tr) in enumerate(want[b]):
                    assert getattr(m.params, f'Seq1Step{i + 1}').variations[0] == nt and getattr(m.params, f'Seq2Step{i + 1}').variations[8] == tr
        fl, am = find(pc, sy['flt'].name), find(pc, sy['amp'].name)
        res[role] = dict(blob=base64.b64encode(A).decode(), runs=br, var=varpos, div=field_starts(A, blob(mk(0, 0, 0, 128)[0])),
                         knobs=dict(cutoff=[fl.area.index, fl.index, fl.params.Freq.index], release=[am.area.index, am.index, am.params.Release.index],
                                    attack=[am.area.index, am.index, am.params.Attack.index]))
        print(SSET, 'chain', role, len(A), 'bytes ok')
    return res, cap

def writer_data():
    """What the web page's patch writer (web/lanes.js, accuracy 3-4) needs to build SID melody slots with lanes the way
    g2ools does: every module type, the SID voice spec, colours, the init patch's settings and the patch sections that
    never change in a melody slot (copied as they are)."""
    import sidvoice
    types = {}
    for t in MODULES.modules:
        types[t.shortnm] = dict(id=t.id, h=t.height, i=[[c.name, c.type] for c in t.inputs], o=[[c.name, c.type] for c in t.outputs],
                                p=[[p.name, p.type.default, list(p.labels)] for p in t.params], m=[x.type.default for x in t.modes])
    pf, _ = M.part_patch('t', [[(0, 0)] * 16], 0, f'{TMP}/w.pch2', sset='sid')
    b, secs, k = blob(pf), [], 0
    while k < len(b):
        n = 3 + (b[k + 1] << 8 | b[k + 2]); secs.append(b[k:k + n]); k += n
    assert [s[0] for s in secs] == [0x21, 0x4a, 0x4a, 0x69, 0x52, 0x52, 0x4d, 0x4d, 0x4d, 0x65, 0x62, 0x60, 0x5b, 0x5b, 0x5b, 0x5a, 0x5a, 0x6f]
    raw = lambda i: base64.b64encode(secs[i]).decode()
    _, P0 = new_patch()
    d = pf.patch.description
    return dict(types=types, spec=sidvoice.SPEC, desc={a: getattr(d, a) for a, _ in PatchDescription.description_attrs},
                curnote=raw(3), settings=raw(6), morph=raw(9), labels=raw(12),
                ctrls=[[c.midicc, c.param.module.area.index, c.param.module.index, c.param.index] for c in P0.ctrls],
                cable=dict(red=RED, blue=BLUE, yellow=YEL), mc={k: getattr(MC, k) for k in dir(MC) if not k.startswith('_') and isinstance(getattr(MC, k), int)},
                conn={k: getattr(g2conncolors, k) for k in ('blue', 'blue_red', 'red', 'yellow', 'orange', 'yellow_orange')},
                g2t=[float(l.split()[1]) for l in open(os.path.join(G2OOLS, 'build', 'g2adsrtime.txt')) if l.strip()])

def main():
    global SSET
    out = {}
    SSET = 'classic'; out['templates'], pa = melody_templates(); out['capacity'] = list(M.capacity('classic')); out['sounds'] = M.set_names('classic')
    SSET = 'sid'; out['templates_sid'], ps = melody_templates(); out['capacity_sid'] = list(M.capacity('sid')); out['sounds_sid'] = M.set_names('sid')
    import sidvoice
    fs, as_ = find(ps, 'SID FILTER'), find(ps, 'ENVELOPE 1'); rf = lambda p: [p.module.area.index, p.module.index, p.index]
    out['knobs_sid'] = dict(cutoff=rf(fs.params.Freq), release=rf(as_.params.Release), attack=rf(as_.params.Attack))
    out['sid_from_classic'] = sidvoice.SID_FROM_CLASSIC
    SSET = 'classic'
    # ---------------- chord slots
    out['chord'] = {}; out['chord_sounds'] = [x[0] for x in C.CHORD_SOUNDS]; out['chord_capacity'] = {}
    cref = {}
    for K in (2, 3, 4):
        cap = C.chord_capacity(K); out['chord_capacity'][K] = cap; out['chord'][K] = {}
        for n in range(1, cap + 1):
            def cb(note, r2, sound=0, div=1, hl=None):
                rows = [[[(note, r2)] * 16 for _ in range(n)] for _ in range(K)]
                pf, _ = C.chord_patch(rows, 1, sound, f'{TMP}/c.pch2', last_len=16, div=div, _hl=hl)
                return pf, blob(pf)
            pc, A = cb(0, 0); _, B = cb(127, 1); _, S = cb(0, 0, sound=7)
            runs = note_runs(A, B); assert len(runs) == 9 * n * K, (K, n, len(runs))
            dv = [i for i, (p, q) in enumerate(zip(bits(A), bits(S))) if p != q]; varpos = dv[-1] - 7
            div_pos = field_starts(A, cb(0, 0, div=128)[1]); hl_pos = field_starts(A, cb(0, 0, hl=127)[1])
            seqs = sorted([m_ for m_ in pc.patch.voice.modules if m_.type.shortnm == 'SeqNote' and m_.name != 'Chord Step'], key=lambda m_: m_.index)
            vr = [[None] * n for _ in range(K)]
            for j, m_ in enumerate(seqs):
                v, _, b = m_.name.split(); vr[int(v[1:]) - 1][int(b) - 1] = runs[9 * j: 9 * j + 9]
            buf = bytearray(A); want = [[[(random.randint(5, 127), random.randint(0, 1)) for _ in range(16)] for _ in range(n)] for _ in range(K)]
            for v in range(K):
                for b in range(n):
                    for base in vr[v][b]:
                        for i, (nt, r2) in enumerate(want[v][b]): setbit_field(buf, base + 7 * i, 7, nt); setbit_field(buf, base + 112 + 7 * i, 7, r2)
                for base in vr[v][n - 1]: setbit_field(buf, base + 231, 7, 6)
            setbit_field(buf, varpos, 8, 3)
            for p in div_pos: setbit_field(buf, p, 7, 3)
            for p in hl_pos: setbit_field(buf, p, 7, 5)
            chk = Pch2File(); chk.parse_patch(chk.patch, memoryview(bytes(buf)))
            assert chk.patch.description.variation == 3
            assert find(chk, 'Step Clock').params.Divider.variations[:9] == [3] * 9
            assert find(chk, 'Chord Step').params.Length.variations[:9] == [5] * 9
            assert find(chk, 'Chord Step').params.Seq2Step1.variations[0] == 1
            for m_ in chk.patch.voice.modules:
                if m_.type.shortnm != 'SeqNote' or m_.name == 'Chord Step': continue
                v, _, b = m_.name.split(); v = int(v[1:]) - 1; b = int(b) - 1
                assert m_.params.Length.variations[0] == (6 if b == n - 1 else 15)
                for i, (nt, r2) in enumerate(want[v][b]):
                    assert getattr(m_.params, f'Seq1Step{i + 1}').variations[0] == nt
                    assert getattr(m_.params, f'Seq2Step{i + 1}').variations[8] == r2
            fl, am = find(pc, 'Filter'), find(pc, 'Amp Env')
            refs = dict(cutoff=[fl.area.index, fl.index, fl.params.Freq.index], release=[am.area.index, am.index, am.params.Release.index],
                        attack=[am.area.index, am.index, am.params.Attack.index])
            if K not in cref: cref[K] = refs
            assert cref[K] == refs
            out['chord'][K][n] = dict(blob=base64.b64encode(A).decode(), runs=vr, var=varpos, div=div_pos, hl=hl_pos)
        print('chord', K, cap, 'ok')
    out['chord_knobs'] = cref
    # ---------------- chain slots (one track across A -> B -> C -> D), per sound set
    SSET = 'classic'; out['chain'], out['chain_capacity'] = chain_templates()
    SSET = 'sid'; out['chain_sid'], out['chain_capacity_sid'] = chain_templates()
    SSET = 'classic'
    fl, am = find(pa, 'Filter'), find(pa, 'Amp Env')
    ref = lambda p: [p.module.area.index, p.module.index, p.index]
    D = M.control_patch(f'{TMP}/c.pch2'); F = free_patch(f'{TMP}/f.pch2')
    out['control'] = base64.b64encode(blob(D)).decode(); out['free'] = base64.b64encode(blob(F)).decode()
    out['knobs'] = dict(cutoff=ref(fl.params.Freq), release=ref(am.params.Release), attack=ref(am.params.Attack),
                        room=ref(find(D, 'Room').params.Time), retL=ref(find(D, 'Return L').params.Lev1), retR=ref(find(D, 'Return R').params.Lev1))
    out['writer'] = writer_data()
    json.dump(out, open(os.path.join(HERE, 'templates.json'), 'w'), separators=(',', ':'))
    print('written', os.path.getsize(os.path.join(HERE, 'templates.json')), 'bytes')

if __name__ == '__main__':
    main()

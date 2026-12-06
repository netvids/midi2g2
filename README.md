# midi2g2

Turn a **MIDI**, **NSF / NSFe** or **SID** (Commodore 64) file into a **Nord Modular G2 performance** that plays
the whole piece from the G2's own sequencers, synced to the master clock.

**Two ways to use it**, both on your own computer after a one-time [install](#install-once):

- 🌐 **In your browser (easiest):** run `python python/gui.py` and the midi2g2 page opens in your web browser.
  Drop a file, choose the parts, listen to a preview and save the G2 files. No command-line options to learn.
  [How to use the browser page](#use-it-in-your-browser)
- ⌨️ **From the command line:** `python python/midi2g2.py song.mid`, for scripts and batch work.
  [Command-line guide](#convert-your-own-files-from-the-command-line)

Both give exactly the same files for the same choices.

![The midi2g2 browser page with the Ode to Joy example loaded: slot buttons, a section overview, each melody line with its starting sound, and the Save button](screenshots/browser-page.png)

*The browser page with `examples/Ode to Joy test.mid` loaded.*

Not affiliated with Clavia. "Nord Modular G2" is used only to say which instrument the files are for.

## Install and run

### What you need

- **Python 3** (tested with 3.11): [python.org/downloads](https://www.python.org/downloads/).
  On Windows, tick **"Add python.exe to PATH"** in the installer.
- **Git**: [git-scm.com](https://git-scm.com/downloads). On Windows this also gives you **Git Bash**, which the setup
  script needs.

Check both are installed by opening a terminal (PowerShell or Git Bash on Windows, Terminal on macOS/Linux):

```
python --version
git --version
```

(On macOS/Linux, use `python3` and `pip3` wherever this guide says `python` and `pip`.)

### Install (once)

**1. Download the project**

```
git clone https://github.com/netvids/midi2g2.git
cd midi2g2
```

**2. Install g2ools.** midi2g2 writes G2 files with [g2ools](https://github.com/msg/g2ools). This script downloads the
tested version into a `g2ools` folder in your home folder and applies the fixes midi2g2 needs. On Windows, run it in
**Git Bash**:

```
bash python/setup_g2ools.sh
```

It should end with `g2ools OK`. If you install g2ools anywhere other than your home folder, tell midi2g2 where it is
(do this in every new terminal, or add it to your profile):

```
export G2OOLS=/path/to/g2ools          # macOS / Linux / Git Bash
$env:G2OOLS = "C:\path\to\g2ools"      # Windows PowerShell
```

**3. Install the Python packages** (`mido` reads MIDI; `py65` runs the music drivers inside NSF / NSFe and SID files):

```
pip install -r requirements.txt
```

**4. Check it works** by converting the example:

```
python python/midi2g2.py "examples/Ode to Joy test.mid"
```

You should see the tempo, length and slots it chose, then `wrote ...`. The result is in a new folder,
`examples/Ode to Joy test G2/`.

**5. Open it in your browser:**

```
python python/gui.py
```

That's it: the midi2g2 page opens in your browser. Next time, you only need this one command (from the project
folder).

### Use it in your browser

Start it from the project folder:

```
python python/gui.py
```

Your web browser opens the midi2g2 page by itself. If it doesn't, open your browser and go to
**http://127.0.0.1:8000** (if that port was busy, the terminal shows the address it used instead).
Keep the terminal window open while you use the page; press **Ctrl+C** in it when you're done.

1. Drop a `.mid`, `.nsf`, `.nsfe` or `.sid` file onto the big display, or click it to choose one.
   Want something to try? Use the files in `examples/`.
2. Choose which lines go to slots A–D and the mode (3 parts + control slot, 4 parts, or one line chained A→B→C→D).
   Adjust the sound set (MIDI / classic, SID or one of your own V2 synths), grid, tempo or section if you like. For a SID file, the **Accuracy** menu
   under the sound set chooses how closely the slots follow the tune (see [SID accuracy levels](#sid-accuracy-levels)).
3. Press play to hear a preview, and change the choices until it sounds right.
4. Press **Save G2 files**. You get a zip with the `.prf2` performance, one `.pch2` patch per slot and a
   `CONVERSION.txt` report.

The page runs only on your computer and the conversion is done by `midi2g2.py` itself, so the files are exactly the
same as from the command line with the same choices.

### Convert your own files from the command line

**1. See what is in the file.** This lists every melody line found, with a number, and stops:

```
python python/midi2g2.py "my song.mid" --list
```

**2. Convert it.** With no options the busiest lines go to slots A–C and slot D is the transpose + reverb slot:

```
python python/midi2g2.py "my song.mid"
```

The output goes in a folder named `my song G2` next to your file:

| File | What it is |
|---|---|
| `my song.prf2` | the performance: load this on the G2 |
| `my song A.pch2` … `D.pch2` / `Control.pch2` | the patch for each slot, if you want to load or edit them one by one |
| `CONVERSION.txt` | report: tempo, length, which line went to which slot, anything left out |

Long pieces are split into several numbered performances.

**3. Fine-tune if needed.** Useful options (combine as many as you like):

| Option | What it does |
|---|---|
| `--list` | show the lines found and stop |
| `--pick 3,0,5` | use these line numbers from `--list`, in slot order A, B, C… |
| `--parts 4` | 4 part slots and no control/reverb slot (1–4) |
| `--chain` | play ONE line across slots A→B→C→D, for longer pieces |
| `--grid 4` | steps per beat: 2, 3, 4 (16ths), 6, 8 or 12. Default: chosen automatically |
| `--sound 5` | starting sound 1–8 for every slot |
| `--sounds sid` | sound set for melody and chained slots: `classic` (MIDI), `sid` (C64-style), or one of your synths by folder name, e.g. `--sounds "Sequential OB-6"` (`--synths` lists them). Default: `sid` for SID files, `classic` otherwise |
| `--accuracy 3` | SID files: how closely to follow the tune, 1–4 (default 1). Higher levels fit fewer bars per performance; see [SID accuracy levels](#sid-accuracy-levels) |
| `--slot-accuracy 4,1,3` | SID files at accuracy 3–4: a level per slot in slot order (1 = notes only, 3, 4; never above `--accuracy`) |
| `--bends follow` | pitch bend: `main` (default), `follow` in semitone steps, or `off` |
| `--start 32 --end 96` | convert only a section, in beats (quarter notes) from the start |
| `--bpm 100` | override the file's tempo |
| `--no-loop` | do not loop the piece |
| `--song 2` | NSF / NSFe / SID: which song of the file |
| `--out "My Folder"` | choose the output folder |

Examples:

```
python python/midi2g2.py song.mid --pick 3,0,5 --parts 4 --grid 4 --start 32 --end 96
python python/midi2g2.py tune.nsf --song 2
python python/midi2g2.py tune.sid --chain
python python/midi2g2.py song.mid --sounds sid       # C64-style voices for a MIDI file
python python/midi2g2.py tune.sid --accuracy 3 --parts 4   # follow the tune's waveforms, pulse width and filter
```

Run `python python/midi2g2.py --help` for the full list.

## Load it on the G2

1. Connect the G2 to your computer and open the Nord Modular G2 editor.
2. Open the `.prf2` file from the output folder and send it to the synth (store it in a performance location if you
   want to keep it).
3. It plays: the performance is saved with the master clock running at the piece's tempo, and every slot's
   sequencers follow it. Stopping and starting the master clock plays it again from the top.
4. In the default mode, slot D listens to the keyboard: play a key to transpose the whole piece (C3 = original
   key; it holds until the next key). Its knobs on page A1 set the room reverb: time, brightness, return and volume.

## Troubleshooting

| Message | Fix |
|---|---|
| `g2ools not found` | run step 2 of the install, or set `G2OOLS` to where g2ools is |
| `mido is missing` / `No module named py65` | run `pip install -r requirements.txt` |
| The page says "Lost contact with midi2g2" | the terminal running `gui.py` was closed or stopped: run `python python/gui.py` again and reload the page |
| `python3: command not found` at the end of the setup script (Windows) | g2ools is already installed; only the script's last check failed. Carry on with step 3; step 4 shows whether it all works |
| `python` opens the Microsoft Store (Windows) | install Python from python.org with "Add to PATH" ticked, then open a new terminal |
| The G2 editor refuses a file | it should not happen (files stay under 64 KB); please open an issue with the source file |

## What it does

- **MIDI:** tracks are split into monophonic lines (legato overlaps kept together); chord tracks can play as one
  chord slot (up to 4 notes). Note On/Off pairing, All Notes Off and pitch bend (with RPN range) follow MIDI 1.0.
  General MIDI programs choose a fitting starting sound.
- **NSF / NSFe:** the file's own sound driver runs on a built-in 6502 emulator; pulse 1, pulse 2 and triangle become lines
  (plus VRC6 and VRC7 channels). Loops are detected, the tempo is estimated.
- **SID:** the tune's player runs the same way; the three SID voices become lines. The accuracy levels below follow
  more of the tune.
- **On the G2:** each slot is a mono patch with chained 16-step SeqNote sequencers and its synth in the voice area.
  The step clock is the master clock's 1/96 output divided, so the G2 runs at the piece's real tempo.
  Modes: 3 parts + transpose/reverb slot, 4 parts, or one track chained through slots A→B→C→D.
- **Two sound sets** for melody and chained slots (8 variations each): **Classic** (soft keys, organ, chip square/pulse,
  warm saw, pluck, strings, bass) and **SID** (a C64-style oscillator with triangle, saw, pulse with PWM, mixed and
  noise waveforms, through a 6581-style low/band/high-pass filter in the FX area). SID files start on the SID set,
  everything else on Classic; either can be chosen. Chord slots use their own chord sounds.
- **Your own synths as sound sets.** Every folder under `~/pdf/G2 Synths` (or the folder in the `MIDI2G2_SYNTHS`
  environment variable) that holds a V2 performance (`<name> V2.prf2` or `V2b`, not the Unison / Stack ones) shows up
  in the Sound set menu and in `--sounds`. The melody slots then play the synth's voice patch (slot A of that
  performance) as one mono voice: its 8 variations, knob pages, CCs and morphs stay as they are; the sequencers replace
  the keyboard (pitch, gate, velocity 100) and keyboard tracking. The synth's sequencer slot and EFFECT B are not used.
  A synth voice needs about one G2 DSP, so two synth slots per performance fit best, and each performance holds fewer
  bars (about 16). `python python/midi2g2.py --synths` lists what was found. Not tested on the G2 yet.

### SID accuracy levels

For SID files, the **Accuracy** menu (or `--accuracy`) chooses how much of the tune the slots follow. Each level adds
to the one before:

| Level | Adds | Cost |
|---|---|---|
| 1 · Notes | the notes of the three voices (as before) | none |
| 2 · Arp chords | fast arpeggios as real chords in a chord slot; notes start where their noise attack starts. A voice that is mostly arpeggios plays as its chords. Noise drums are skipped at every level, like MIDI drums | none, but a chord item uses a slot if you give it one |
| 3 · Wave, PW, filter | each SID-voice slot follows the tune's waveform and pulse width per note, and its filter cutoff 4 times per bar; resonance, filter type, filter on/off, noise attacks and the amp envelope (the ADSR the voice uses most, as G2 envelope times) are set from the tune | a lane of sequencers per thing the tune changes: a few bars fewer per performance |
| 4 · Sweeps, ring, sync | cutoff and pulse width every step when they sweep inside notes; ring mod and hard sync, with the partner voice's pitch played inside the slot | heavy: often about half the bars per performance |

Higher levels add sequencers to the slots, so they fill up sooner: each performance holds fewer bars, and a song may
need more performances. At level 3 or 4 each slot also gets its own **Accuracy** menu (or `--slot-accuracy 4,1,3`)
to lower its level to 3 or to notes only: a slot that doesn't need the lanes then leaves room for more bars. Levels 3 and 4 only add what the tune actually uses (a tune with no filter gets no filter
lane), and they use the SID sound set. In 1-track mode (chained A→B→C→D) every slot carries the lanes of its own bars, so each slot holds fewer bars
(about 21 at level 3, 12 at level 4, instead of 25) and long tunes need more performances. The page's preview plays the
notes, not the lanes. Not tested on the hardware yet: please report how it sounds.

## Limits

- About 31 bars of 16 steps per melody slot with the Classic set, 27 with the SID set (29 / 25 per chained slot, fewer with SID accuracy 3–4);
  longer pieces split into numbered performances.
- Performance files are kept under 64 KB (the G2 editor refuses bigger ones).
- Note pitches never travel between areas or slots; only short start pulses do.
- Drums (MIDI channel 10, NSF noise/DMC channels, SID noise) are skipped; extra
  NSF sound chips other than VRC6/VRC7 are not read.
- SID accuracy levels approximate the chip: the cutoff follows a 6581-like curve, resonance and filter type are fixed
  per slot, pulse width and cutoff move at most once per step, and ring mod / sync use the partner's pitch rounded to
  semitones. Volume changes, digis and 2SID / 3SID tunes are not read.

## Repository

| Path | What |
|---|---|
| `python/` | the converter (`midi2g2.py`), readers (`nsf.py`, `sid.py`), chord and chain slots, the SID sound set (`sidvoice.py` + `sid_voice.json`), the SID accuracy lanes (`lanes.py`), `g2lib.py` helpers, `verify.py` |
| `python/gui.py` | the browser page's server: `python python/gui.py` serves `gui/` and converts with `midi2g2.py` |
| `gui/` | the browser page (`index.html`, `app.js`, the preview player `player.js`, and `api.js`, which asks `gui.py` to read and convert) |
| `python/templates.json` | pre-built, verified patch templates with their sizes (`make_templates.py` regenerates them) |
| `tests/` | public-domain test inputs, `cases.txt`, and `run_tests.py` (converts every case and checks it with `verify.py`); `make_test_sid_full.py` builds the SID that uses noise drums (skipped), arpeggios, filter, PWM, ring mod and sync |
| `examples/` | public-domain example files (Ode to Joy as MIDI, NSF, NSFe and SID) |
| `screenshots/` | the screenshot shown above |

After editing: `python python/make_templates.py` (only if patch layouts changed), then `python tests/run_tests.py`.

## License

GPL-3.0 (see `LICENSE`). It uses [g2ools](https://github.com/msg/g2ools) (GPL-2.0-or-later), which is downloaded
by `setup_g2ools.sh`, not included. Test and example files contain only public-domain music.

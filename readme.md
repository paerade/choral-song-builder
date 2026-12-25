# Choral Song Builder 0.2.0

A Python and PySide6 desktop prototype for entering a hymn tune, hearing a four-part SATB setting, and exporting a multi-stanza organ MIDI file. It opens with **Morning Response**, a short original C-major tune with a pickup, two phrases and two saved settings. You can test the entire playback and export workflow using that example.

## Run on Windows 11

Install 64-bit Python 3.12 if needed. Extract the ZIP, open the extracted **choral-builder** folder containing `pyproject.toml`, and open PowerShell there. Run these three commands. The installation needs internet access to download PySide6 and Mido. After installation, editing, harmonization, playback and MIDI export run locally.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade .
.\.venv\Scripts\python.exe -m choral_builder
```

For subsequent launches, use the third command from the same folder. You can also pass a saved project path after `choral_builder` in quotes. If updating from 0.1.0, extract into a fresh folder and follow the steps above. Open earlier `.choral.json` files with **File → Open**. The score format is unchanged.

If you plan to modify the source, use `-m pip install -e .` in the second command. On macOS or Linux, use `python3 -m venv .venv` and substitute `.venv/bin/python` for the Windows executable path. The prototype was exercised with Python 3.12, PySide6 6.12.1 and Mido 1.3.3.

## Try the new pitch controls

In the opening **Classic** setting, click the first alto note in measure 1, just after the pickup. The line below the score should show C4. Keep the pointer over the score. Hold **Ctrl** and roll up one notch to reach D4. Release Ctrl, hold **Alt** and roll down one notch to reach C♯4. Press **Enter** to hear the resulting chord and **Shift+Enter** for the alto alone. Press **Ctrl+Z** twice to return to Classic. To keep an edit, choose **Save named version** and then **Save**.

The highlighted note stays selected while you adjust it. All parts of a tie move together. Rests and empty slots stay silent. The status line warns when a pitch goes outside the customary range of the voice. The MIDI range of 0–127 is enforced. Choose **Edit source** to change the melody or another pitch you entered yourself.

Open **Settings → Keyboard & Mouse** with **Ctrl+,**. Search for a command, double-click its row or choose **Record**, then press a new key combination or turn the wheel with a modifier held. **Reassign** moves a conflicting binding when the two commands share a context. **Clear** unbinds one command. **Reset selected** and **Restore defaults** recover individual or factory settings. File operations, undo, basic rhythm and pitch entry, and plain left/right navigation are fixed. The **Fixed shortcuts** category lists them.

In **Wheel & sound**, choose Fine, Standard or Fast sensitivity, reverse the wheel, and set automatic preview to **Off**, **Selected note** (default) or **Sounding chord**. The visual test strip starts at E4 in C major and leaves the open project untouched. At standard sensitivity a whole step up from E4 gives F♯4. A half step or one scale degree up from E4 gives F4. **Apply** saves preferences for the current computer user across all projects. **Cancel** leaves the old settings intact.

By default one continuous wheel movement on the same note counts as one undo. A change of note or modifier, a completed scroll gesture, or a pause of 350 ms ends the group. The wheel handles partial increments. Ordinary scrolling stays available. Automatic note or chord previews use the computer's audio output and wait briefly for rapid changes to settle. They send no data to an external MIDI device.

## Default shortcuts

Click the score to use its shortcuts. Text fields and dialogs use their own controls.

| Shortcut | Action |
| --- | --- |
| Ctrl+wheel or Ctrl+↑ / ↓ | Raise or lower the selected note by two semitones |
| Alt+wheel or Alt+↑ / ↓ | Raise or lower by one semitone |
| Ctrl+Shift+↑ / ↓ | Move by one octave |
| Shift+↑ / ↓ | Move to the next scale tone in the key, using natural minor in minor keys |
| ← / → | Select the previous or next slot |
| Shift+← / → | Find the previous or next unpitched attack in the source |
| Ctrl+1, 2, 3, 4 | Select soprano, alto, tenor or bass at the same musical time, including held notes |
| F2, F3, F4 | Open the source Rhythm, Pitch, or Harmony and form tab |
| F6 | Return to the last pitch entered after the cursor advances in the source |
| T, S, M | Tie or untie, split, or merge with the next slot in Rhythm |
| Ctrl+Z or Backspace | Undo a score edit |
| Ctrl+Y or Ctrl+Shift+Z | Redo a score edit |
| Space, Shift+Space | Play from the selection or stop playback, or play the selected phrase |
| Enter, Shift+Enter | Hear the sounding chord including sustained notes, or hear the selected note alone |
| Ctrl+H | Generate SATB |
| V, P | Try another voicing or progression while viewing a harmonization |
| Ctrl+Shift+E | Open Arrange / export MIDI |

## Try the example first

Choose **Play score** to hear the saved Classic setting through your computer. Select **Alternate** under **Displayed score** and compare the same passage with **Play selected phrase**. Clicking any note chooses the phrase to audition. **Alternate voicing** asks the generator for a different distribution of the current chords. **Alternate progression** tries a different chord sequence. **Save named version** adds a suggestion to the project. Choose **Save** to write the project to disk.

Open **Arrange / export MIDI**. The example is already set to play a last-phrase introduction in Classic, stanza 1 in Classic, and stanza 2 in Alternate. Choose the desired Allen preset and **Export MIDI**. The resulting performance is 40 quarter-note beats, approximately 27.27 seconds at the example tempo. The local preview uses a simple synthesized sound. For the Allen or your Friesach setup, open the exported file with your R-230 MIDI Player and choose its output port there.

## Enter a new tune

Choose **New**, enter a project name, choose an existing folder, and select the tonic, major/minor mode, meter, tempo and beat unit. Leave the start on beat 1 for a full first measure. For a quarter pickup in 4/4 choose beat 4. The first entered note sounds immediately. The application creates a `.choral.json` file in the selected folder. Save your work as you go. **Edit → Tempo** changes the playback speed of the open score.

**Rhythm.** With the score focused and the Rhythm tab open, the numeric keypad and the top row both support the following keys. The on-screen duration buttons work without a physical keypad.

| Key | 1 | 2 | 3 | 4 | 5 | 6 |
| --- | --- | --- | --- | --- | --- | --- |
| Duration | Whole | Half | Quarter | Eighth | Sixteenth | Thirty-second |

Hold **Shift** with the duration key to dot that entry. **R** toggles rest entry. **Backspace** undoes the last score edit. **Ctrl+Z** and **Ctrl+Y** undo and redo while the score has focus. Each duration appends to the active voice. Select another slot by clicking it or with the left/right arrows. **Split**, **Merge with next**, **Tie / untie**, and **Note / rest** act at the selected slot. To sustain across two adjacent slots, select the second slot and tie it to the first. A single note extending across a barline is carried and tied on the staff automatically.

For a short timing test from *Thaxted*, create a 3/4 score starting on beat 3. Enter **4, 4** for the pickup. For the first full measure enter **Shift+3, 4, Shift+4, 5**. The following note will start on beat 1 of the second full measure. Copy the soprano rhythm to the other voices with **Copy rhythm to…**, then merge the two pickup eighths in the bass. The soprano still has two attacks.

**Pitch.** Click the Pitch tab, select a sounding slot and enter A–G. The key signature supplies the default accidental. The up/down arrows change the entry octave. You can also type a pitch such as `Bb4`, `F#3`, or `C4` in **Exact pitch** and press Enter. Middle C sounds as C4 in all staves, including octave-treble tenor. The cursor advances through sounding attacks and skips rests and tied continuations. Scale degrees appear above the designated melody. Minor degrees are relative to the natural minor scale, so G-sharp in A minor displays as ♯7. Choose an active voice and **Use as melody** to enter a tune in alto, tenor, or bass.

**Harmony and form.** Select a position and add a phrase start, a refrain start, or a chord point. **Suggest chord grid** proposes change points from the meter and bass attacks. Choose **Auto chord** or pin a Roman numeral at a point. You can add, move (remove then add), or remove points independently of melodic onsets. If you leave the grid unspecified, generation uses a suggested grid. The last marked phrase runs to the written end, and a stanza spans the full entered score, including its refrain.

## Generate, listen and revise

**Generate SATB** uses only root-position I, IV and V in major, or i, iv and V in minor. The minor dominant uses a raised leading tone. Complete the designated melody and give all populated voice tracks the same total duration. Empty accompanying tracks inherit the melody rhythm during generation. Copy and edit their rhythms when you want different attacks, rests or ties. All entered pitches constrain generation, including entered pitches outside the melody.

The search considers possible voicings across a sequence of events. It rejects voice crossings, out-of-range generated settings, and parallel perfect fifths or octaves. Ranking favors smooth individual lines, retained common tones, conventional doubling, suitable spacing and cadential motion. Weak stepwise passing and neighbor notes can fit over a single harmony. A sounding bass must be the root, including when the entered melody is in the bass. If a pinned chord conflicts with a held bass, the diagnostic identifies where to adjust the grid, the rhythm or the pitch. The search is bounded, so a failed search does not prove the passage is impossible to harmonize.

To try a deliberate exception in a generated voice, use the pitch shortcuts or choose **Edit selected pitch…**. Both create a working copy under **Unsaved suggestion**. Tied continuations change together. The stored chords remain as your harmonic reference. Undo and redo apply to the displayed copy until you change views or save a named version. The app keeps one unnamed suggestion at a time and warns before replacing manual edits. Choose **Save named version** and then **Save** to keep them on disk.

To change an entered pitch or preserve a pitch as a constraint for future searches, use **Edit source**. Source edits preserve saved versions. You can listen to an earlier version, while a new multi-stanza export uses settings associated with the current source revision.

A graded voicing audit is planned for a later release. It would review each individual line and each voice pair across a phrase, locate the exact notes involved, and distinguish discouraged motion, acceptable exceptions and idiomatic writing. The current generator's internal ranking serves to choose suggestions and is not an audit grade.

## Allen R-230 MIDI routing

| Preset | Soprano | Alto | Tenor | Bass |
| --- | --- | --- | --- | --- |
| SAT on Great, B on Pedal | Great · 2 | Great · 2 | Great · 2 | Pedal · 3 |
| S on Swell, AT on Great, B on Pedal | Swell · 1 | Great · 2 | Great · 2 | Pedal · 3 |

You can also set any voice to a custom channel from 1 through 16. The writer emits a Type 1 MIDI file with a conductor track and one named note track per routed channel. Overlapping unisons on the same channel sound until the last voice releases the key. A genuine repeated note can rearticulate. Tempo, meter, key and section markers are included. Select your stops at the console or in GrandOrgue. The export sends no program changes, controller changes, or SysEx.

Choose no introduction, a full-stanza introduction, or the marked last phrase. Assign the introduction and each stanza a saved harmonization or **Entered parts**. The latter plays only the notes you entered and allows single-line melody exports. When exporting a last phrase, a part already sounding at its entrance starts at the clip boundary. The written last note and any trailing rest keep their full durations at each join.

## Project structure and checks

`src/choral_builder/model.py` owns the project format, time positions, pitch spelling and saved variants. `editor.py` and `staff.py` handle input and the four-staff view. `pitch.py` handles intervals, ties and time alignment. `shortcuts.py` contains the command list, settings dialog and per-user preferences. `harmony.py` contains the chord vocabulary, the voice-leading rules and the ranked search. `performance.py` compiles arrangements and writes MIDI. `playback.py` implements local audition and the export dialog. `app.py` coordinates these parts. The example score is in `src/choral_builder/data/`.

The score view uses a horizontally scrolling system and supports the rhythmic entry workflow. The prototype uses one key, meter and tempo per score. Lyrics, graded audits, additional voice templates, direct organ-port playback and print engraving are later extensions.

To run the included regression tests after installation, from the directory containing `pyproject.toml` run:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

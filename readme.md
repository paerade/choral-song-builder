# Choral Song Builder

A Python and PySide6 desktop prototype for entering a hymn tune, hearing a four-part SATB setting, and exporting a multi-stanza organ MIDI file. It opens with **Morning Response**, a short original C-major tune with a pickup, two phrases and two saved settings. You can test the entire playback and export workflow using that example.

## Run on Windows 11

Install 64-bit Python 3.12 if needed. Extract the ZIP, open the extracted **choral-builder** folder containing `pyproject.toml`, and open PowerShell there. Run these three commands. The installation needs internet access to download PySide6 and Mido. After installation, editing, harmonization, playback and MIDI export run locally.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe -m choral_builder
```

For subsequent launches, use the third command from the same folder. You can also pass a saved project path after `choral_builder` in quotes. If you plan to modify the source, use `-m pip install -e .` in the second command. On macOS or Linux, use `python3 -m venv .venv` and substitute `.venv/bin/python` for the Windows executable path. The prototype was exercised with Python 3.12, PySide6 6.12 and Mido 1.3.

## Try the example first

Choose **Play score** to hear the saved Classic setting through your computer. Select **Alternate** under **Displayed score** and compare the same passage with **Play selected phrase**. Clicking any note chooses the phrase to audition. **Alternate voicing** asks the generator for a different distribution of the current chords. **Alternate progression** tries a different chord sequence. Each press of either button moves to the next-ranked alternative. After twelve alternatives, or when the search has no further one, the first comes round again. **Save named version** adds a suggestion to the project. **Check displayed score** lists range, voice-leading and chord issues in whatever is on screen. Choose **Save** to write the project to disk.

Open **Arrange / export MIDI**. The example is already set to play a last-phrase introduction in Classic, stanza 1 in Classic, and stanza 2 in Alternate. Choose the desired Allen preset and **Export MIDI**. The resulting performance is 40 quarter-note beats, approximately 27.27 seconds at the example tempo. The local preview uses a simple synthesized sound. For the Allen or your Friesach setup, open the exported file with your R-230 MIDI Player and choose its output port there.

## Enter a new tune

Choose **New**, enter a project name, choose an existing folder, and select the tonic, major/minor mode, meter, tempo and beat unit. Leave the start on beat 1 for a full first measure. For a quarter pickup in 4/4 choose beat 4. The first entered note sounds immediately. The application creates a `.choral.json` file in the selected folder. Save your work as you go. **Edit → Tempo** changes the playback speed of the open score.

**Rhythm.** With the score focused and the Rhythm tab open, the numeric keypad and the top row both support the following keys. The on-screen duration buttons work without a physical keypad.

| Key | 1 | 2 | 3 | 4 | 5 | 6 |
| --- | --- | --- | --- | --- | --- | --- |
| Duration | Whole | Half | Quarter | Eighth | Sixteenth | Thirty-second |

Hold **Shift** with the duration key to dot that entry. **R** toggles rest entry. **Backspace** undoes the last score edit. **Ctrl+Z** and **Ctrl+Y** undo and redo while the score has focus. Each duration appends to the active voice. Tick **Insert before selection** and the durations go in front of the selected slot instead. **Delete slot** or the Delete key removes the selected slot. Both make or take the same time in every voice and move the chord points, marks and fermatas that follow, so the parts stay aligned. Select another slot by clicking it or with the left/right arrows. **Split**, **Merge with next**, **Tie / untie**, and **Note / rest** act at the selected slot. To sustain across two adjacent slots, select the second slot and tie it to the first. A single note extending across a barline is carried and tied on the staff automatically.

For a short timing test from *Thaxted*, create a 3/4 score starting on beat 3. Enter **4, 4** for the pickup. For the first full measure enter **Shift+3, 4, Shift+4, 5**. The following note will start on beat 1 of the second full measure. Copy the soprano rhythm to the other voices with **Copy rhythm to…**, then merge the two pickup eighths in the bass. The soprano still has two attacks.

**Pitch.** Click the Pitch tab, select a sounding slot and enter A–G. The key signature supplies the default accidental. The up/down arrows change the entry octave. You can also type a pitch such as `Bb4`, `F#3`, or `C4` in **Exact pitch** and press Enter. Middle C sounds as C4 in all staves, including octave-treble tenor. The cursor advances through sounding attacks and skips rests and tied continuations. Scale degrees appear above the designated melody. Minor degrees are relative to the natural minor scale, so G-sharp in A minor displays as ♯7. Choose an active voice and **Use as melody** to enter a tune in alto, tenor, or bass.

**Harmony and form.** Select a position and add a phrase start, a refrain start, or a chord point. **Suggest chord grid** proposes change points from the meter and bass attacks, or from the melody's attacks while the bass is empty. A beat inside a held note passes its change point to the next attack, so a dotted quarter followed by an eighth can change chord on the eighth. Choose **Auto chord** or pin a Roman numeral at a point. Auto chooses among I, IV and V (i, iv and V in minor). The list also offers every other triad of the key, such as ii, vi or vii°, and a pinned one is voiced in root position like the rest. You can add, move (remove then add), or remove points independently of melodic onsets. If you leave the grid unspecified, generation uses a suggested grid. Once you pin or remove a point the grid is yours, and notes you enter afterwards still receive suggested points. The last marked phrase runs to the written end. By default the whole entered score is one stanza. **Stanza start** turns everything before the selected position into a written introduction, and **Refrain start** makes the rest of the score from that position a refrain. To add a fermata, select the start of a melody note, set how long it is held (1.5 times its written value unless you change it, anywhere from 1.1 to 4), and choose **Fermata / clear**. The hold applies to every voice, in the preview and in the exported file.

## Generate, listen and revise

**Generate SATB** writes root-position triads. Where you have not pinned a chord it chooses among I, IV and V in major, or i, iv and V in minor. The minor dominant uses a raised leading tone. Complete the designated melody and give all populated voice tracks the same total duration. Empty accompanying tracks inherit the melody rhythm during generation. Copy and edit their rhythms when you want different attacks, rests or ties. All entered pitches constrain generation, including entered pitches outside the melody. An entered note outside the recommended range of its voice (soprano C4–A5, alto G3–D5, tenor C3–G4, bass E2–C4) no longer blocks generation: the application lists such notes and asks once whether to go on.

The search considers possible voicings across a sequence of events. It rejects voice crossings, out-of-range generated settings, and parallel perfect fifths or octaves. Ranking favors smooth individual lines, retained common tones, conventional doubling, suitable spacing and cadential motion. Weak stepwise passing and neighbor notes can fit over a single harmony. A sounding bass must be the root, including when the entered melody is in the bass. If a pinned chord conflicts with a held bass, the diagnostic identifies where to adjust the grid, the rhythm or the pitch. The search is bounded, so a failed search does not prove the passage is impossible to harmonize.

To try a deliberate exception in a generated voice, select its note in a displayed setting and choose **Edit selected pitch…**. It creates an unnamed suggestion that you can audition and save under a new name. Tied continuations change together. The stored chords remain as your harmonic reference. To change an entered pitch or preserve a pitch as a constraint for future searches, use **Edit source**. Source edits preserve saved versions. You can listen to an earlier version, while a new multi-stanza export uses settings associated with the current source revision. Marking or moving the refrain and respelling a pitch do not start a new revision.

**Check displayed score** opens a window that stays beside the score and follows what is displayed. A line marked ✕ breaks a rule nearly every textbook keeps: parallel fifths, octaves or unisons, crossed voices, a doubled leading tone, or a note the organ has no key for. A line marked ! is a guideline worth a look: range, spacing over an octave between the upper voices, voice overlap, hidden fifths and octaves in the outer voices, awkward leaps, notes outside the labelled chord that are not passing or neighbour notes, a missing third, an unresolved leading tone or seventh, a dominant followed by a subdominant, a second inversion outside a cadence, a diminished triad in root position, and an unusual chord at the end of a phrase or of the tune. Select a line to jump to its place. The checker names chords from the notes, including inversions and V7, so it can tell you when a hand-edited bass note has turned I into I6. It reports; it does not yet propose fixes.

## Allen R-230 MIDI routing

| Preset | Soprano | Alto | Tenor | Bass |
| --- | --- | --- | --- | --- |
| SAT on Great, B on Pedal | Great · 2 | Great · 2 | Great · 2 | Pedal · 3 |
| S on Swell, AT on Great, B on Pedal | Swell · 1 | Great · 2 | Great · 2 | Pedal · 3 |

You can also set any voice to a custom channel from 1 through 16. The writer emits a Type 1 MIDI file with a conductor track and one named note track per routed channel. Overlapping unisons on the same channel sound until the last voice releases the key. A genuine repeated note can rearticulate. Tempo, meter, key and section markers are included. Select your stops at the console or in GrandOrgue. The export sends no program changes, controller changes, or SysEx.

For the introduction choose none, the written introduction (offered when the score has one), the whole stanza, the first and last phrase, or the last phrase. Then set the number of stanzas. Each row gives a stanza its harmonization and, when the score has a refrain, how many times the refrain follows it: 0 goes straight on to the next stanza, 2 or more repeats it, and the refrain can take a different harmonization from its stanza. Any harmonization can also be **Entered parts**, which plays only the notes you entered and allows single-line melody exports. A fermata is written into the file as a slower tempo over its note, so the notes keep their written lengths. Before exporting, the dialog warns about notes outside the organ's keys (C2–C7 on the manuals, C2–G4 on the pedals). When exporting a last phrase, a part already sounding at its entrance starts at the clip boundary. The written last note and any trailing rest keep their full durations at each join.

## Project structure and checks

`src/choral_builder/model.py` owns the project format, time positions, pitch spelling and saved variants. `editor.py` and `staff.py` handle input and the four-staff view. `theory.py` holds the chord vocabulary and names chords from notes. `harmony.py` contains the voice-leading rules and the ranked search. `audit.py` is the part-writing checker and `checks.py` its window. `performance.py` compiles arrangements and writes MIDI. `playback.py` implements local audition and the export dialog. `app.py` coordinates these parts. The example score is in `src/choral_builder/data/`.

The score view uses a horizontally scrolling system and supports the rhythmic entry workflow. The prototype uses one key, meter and tempo per score. Lyrics, proposed fixes from the checker, additional voice templates, direct organ-port playback and print engraving are later extensions.

To run the included regression tests after installation, from the directory containing `pyproject.toml` run:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

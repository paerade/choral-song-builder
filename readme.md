# Choral Song Builder 0.3.0

A Python and PySide6 desktop prototype for entering a hymn tune, hearing a four-part SATB setting, and exporting a multi-stanza organ MIDI file. It opens with **Morning Response**, a short original C-major tune with a pickup, two phrases and two harmonizations. The window title shows the running version. You can test the entire playback and export workflow using that example.

## Run on Windows 11

Install 64-bit Python 3.12 if needed. Extract the ZIP, open the extracted **choral-song-builder** folder containing `pyproject.toml`, and open PowerShell there. Run these three commands. The installation needs internet access to download PySide6 and Mido. After installation, editing, harmonization, playback and MIDI export run locally.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade .
.\.venv\Scripts\python.exe -m choral_builder
```

For subsequent launches, use the third command from the same folder. You can also pass a saved project path after `choral_builder` in quotes. For an upgrade from a previous ZIP, extract this release into a new folder. You can open both earlier and current `.choral.json` scores with **File → Open**. See [Upgrade and merge notes](MERGE_NOTES.md) for how the two versions fit together.

If you plan to modify the source, use `-m pip install -e .` in the second command. On macOS or Linux, use `python3 -m venv .venv` and substitute `.venv/bin/python` for the Windows executable path. The prototype was exercised with Python 3.12, PySide6 6.12.1 and Mido 1.3.3.

## Try the example first

Choose **Play score** to hear the Classic harmonization through your computer. The list under **Harmonization** holds every harmonization of the score. Select **Alternate** there and compare the same passage with **Play selected phrase**. Clicking any note chooses the phrase to audition. Each harmonization is a layer over the one melody: it stores the other three voices, its chords, and which notes and chords you fixed by hand. The melody is stored once, so editing it changes it under every harmonization.

**Alternate voicing** asks the generator for other notes over the chords the score has now. **Alternate progression** asks for a different chord sequence. Neither changes the score at once. The suggestion is drawn in blue over the score, only where it differs, and a bar above the score offers **Accept**, **Reject**, **Previous** and **Next**, with **Play suggestion** and **Play current** for comparison. Next and Previous step through the ranked alternatives. After twelve, or when the search has no further one, the first comes round again. Accept writes the suggestion into the displayed harmonization as one step that **Undo** takes back. To keep the earlier state as well, choose **New…** under the list first: it starts another harmonization, as a copy of the displayed one unless you untick the copy. **Rename…** and **Delete** manage the list. **Check displayed score** lists range, voice-leading and chord issues in whatever is on screen, a pending suggestion included. Choose **Save** to write the project to disk.

Open **Arrange / export MIDI**. The example is already set to play a last-phrase introduction in Classic, stanza 1 in Classic, and stanza 2 in Alternate. Choose the desired Allen preset and **Export MIDI**. The resulting performance is 40 quarter-note beats, approximately 27.27 seconds at the example tempo. The local preview uses a simple synthesized sound. For the Allen or your Friesach setup, open the exported file with your R-230 MIDI Player and choose its output port there.

## Try the new pitch controls

The editor changes the displayed harmonization directly. To keep a separate copy, choose **New…** under **Harmonization**, keep **Start from a copy** checked and enter a name. The melody is shared across all harmonizations.

In the opening **Classic** harmonization, click the first alto note in measure 1, just after the pickup. The line below the score should show C4. Keep the pointer over the score. Hold **Ctrl** and roll up one notch to reach D4. Release Ctrl, hold **Alt** and roll down one notch to reach C♯4. Press **Enter** to hear the resulting chord and **Shift+Enter** for the alto alone. Press **Ctrl+Z** twice to restore the original pitch and lock state. **Save** writes every harmonization, including any edits, to disk.

The highlighted note stays selected while you adjust it. All parts of a tie move together. Rests and empty slots stay silent. The status line warns when a pitch goes outside the customary range of the voice. The MIDI range of 0–127 is enforced. Changing a harmony pitch by hand locks it. On the Pitch tab press **L** to release the lock. The checker and unpinned chord labels follow each edit.

Open **Settings → Keyboard & Mouse** with **Ctrl+,**. Search for a command, double-click its row or choose **Record**, then press a new key combination or turn the wheel with a modifier held. **Reassign** moves a conflicting binding when the two commands share a context. **Clear** unbinds one command. **Reset selected** and **Restore defaults** recover individual or factory settings. File operations, undo, basic rhythm and pitch entry, and plain left/right navigation are fixed. The **Fixed shortcuts** category lists them.

In **Wheel & sound**, choose Fine, Standard or Fast sensitivity, reverse the wheel, and set automatic preview to **Off**, **Selected note** (default) or **Sounding chord**. The visual test strip starts at E4 in C major and leaves the open project untouched. At standard sensitivity a whole step up from E4 gives F♯4. A half step or one scale degree up from E4 gives F4. **Apply** saves preferences for the current computer user across all projects. **Cancel** leaves the old settings intact.

By default one continuous wheel movement on the same note counts as one undo. A change of note or modifier, a completed scroll gesture, or a pause of 350 ms ends the group. The wheel handles partial increments. Ordinary scrolling stays available. Automatic note or chord previews use the computer's audio output and wait briefly for rapid changes to settle. They send no data to an external MIDI device.

## Default shortcuts

Click the score to use its shortcuts. Text fields and dialogs use their own controls. While blue suggestion notes are visible, you can navigate, listen and run the checker. Accept or reject the suggestion before making edits.

| Shortcut | Action |
| --- | --- |
| Ctrl+wheel or Ctrl+↑ / ↓ | Raise or lower the selected note by two semitones |
| Alt+wheel or Alt+↑ / ↓ | Raise or lower by one semitone |
| Ctrl+Shift+↑ / ↓ | Move by one octave |
| Shift+↑ / ↓ | Move to the next scale tone in the key, using natural minor in minor keys |
| ← / → | Select the previous or next slot |
| Shift+← / → | Find the previous or next unpitched attack in the active harmonization |
| Ctrl+1, 2, 3, 4 | Select soprano, alto, tenor or bass at the same musical time, including held notes |
| F2, F3, F4 | Open Rhythm, Pitch, or Harmony and form |
| F6 | Return to the last pitch entered after the cursor advances |
| T, S, M | Tie or untie, split, or merge with the next slot in Rhythm |
| Ctrl+Z or Backspace | Undo a score edit |
| Ctrl+Y or Ctrl+Shift+Z | Redo a score edit |
| Space, Shift+Space | Play from the selection or stop playback, or play the selected phrase |
| Enter, Shift+Enter | Hear the sounding chord including sustained notes, or hear the selected note alone |
| Ctrl+H, Ctrl+Shift+H | Generate SATB, or harmonize just the gaps |
| F7 | Check the displayed score, including a pending suggestion |
| Page Up, Page Down | Preview the previous or next ranked suggestion |
| Ctrl+Enter, Ctrl+Backspace | Accept or reject the pending suggestion |
| V, P | Try another voicing or progression while viewing a harmonization |
| Ctrl+Shift+E | Open Arrange / export MIDI |

## Enter a new tune

Choose **New**, enter a project name, choose an existing folder, and select the tonic, major/minor mode, meter, tempo and beat unit. Leave the start on beat 1 for a full first measure. For a quarter pickup in 4/4 choose beat 4. The first entered note sounds immediately. The application creates a `.choral.json` file in the selected folder. Save your work as you go. **Edit → Tempo** changes the playback speed of the open score.

**Rhythm.** With the score focused and the Rhythm tab open, the numeric keypad and the top row both support the following keys. The on-screen duration buttons work without a physical keypad.

| Key | 1 | 2 | 3 | 4 | 5 | 6 |
| --- | --- | --- | --- | --- | --- | --- |
| Duration | Whole | Half | Quarter | Eighth | Sixteenth | Thirty-second |

Hold **Shift** with the duration key to dot that entry. **R** toggles rest entry. **Backspace** undoes the last score edit. **Ctrl+Z** and **Ctrl+Y** undo and redo while the score has focus. Each duration is added to the end of the melody. The other voices are always as long as the melody: a voice that has notes grows by a slot without a pitch. Tick **Insert before selection** and the durations go in front of the selected slot instead, in whichever voice it is. **Delete slot** or the Delete key removes the selected slot. Both make or take the same time in every voice of every harmonization and move the chord points, marks and fermatas that follow, so the parts stay aligned. To give a harmony voice a rhythm of its own, copy the melody's rhythm to it with **Copy rhythm to…** and reshape it with Split and Merge. Select another slot by clicking it or with the left/right arrows. **Split**, **Merge with next**, **Tie / untie**, and **Note / rest** act at the selected slot. To sustain across two adjacent slots, select the second slot and tie it to the first. A single note extending across a barline is carried and tied on the staff automatically.

For a short timing test from *Thaxted*, create a 3/4 score starting on beat 3. Enter **4, 4** for the pickup. For the first full measure enter **Shift+3, 4, Shift+4, 5**. The following note will start on beat 1 of the second full measure. Copy the soprano rhythm to the other voices with **Copy rhythm to…**, then merge the two pickup eighths in the bass. The soprano still has two attacks.

**Pitch.** Click the Pitch tab, select a sounding slot and enter A–G. The key signature supplies the default accidental. The up/down arrows change the entry octave. You can also type a pitch such as `Bb4`, `F#3`, or `C4` in **Exact pitch** and press Enter. Middle C sounds as C4 in all staves, whichever clef they are shown in. The cursor advances through sounding attacks and skips rests and tied continuations. Scale degrees appear above the designated melody. Minor degrees are relative to the natural minor scale, so G-sharp in A minor displays as ♯7. In a harmony voice, a pitch you enter is locked: a small padlock appears under the note and the generator keeps it from then on. **Lock / unlock**, or the L key, releases it, and also locks a generated note you want to keep. **Clear pitch**, or Delete on this tab, takes the pitch off a note and leaves a gap for **Harmonize gaps**. Choose an active voice and **Move melody here** to have alto, tenor or bass carry the tune. Notes already written around the melody were made for the other voice, so they are removed after a confirmation. Pinned chords stay.

**Harmony and form.** Select a position and add a phrase start, a refrain start, or a chord point. Chord points belong to the displayed harmonization. Phrases, the stanza start, the refrain and fermatas belong to the melody and apply to every harmonization. **Suggest chord grid** proposes change points from the meter and bass attacks, or from the melody's attacks while the bass is empty. A beat inside a held note passes its change point to the next attack, so a dotted quarter followed by an eighth can change chord on the eighth. Choose **Auto chord** or pin a Roman numeral at a point. A pinned chord is underlined in the score, and the generator keeps it. Auto releases the pin, and the generator then chooses among I, IV and V (i, iv and V in minor). The list also offers every other triad of the key, such as ii, vi or vii°, and a pinned one is voiced in root position like the rest. Where the harmonization already has notes that do not fit the chord you pin, the chord arrives as a suggestion together with notes that fit it, limited to the notes under that chord. Removing a change point works the same way: the notes there are refitted to the chord before it. You can add, move (remove then add), or remove points independently of melodic onsets. If you leave the grid unspecified, generation uses a suggested grid. Once you pin or remove a point the grid is yours, and notes you enter afterwards still receive suggested points. The last marked phrase runs to the written end. By default the whole entered score is one stanza. **Stanza start** turns everything before the selected position into a written introduction, and **Refrain start** makes the rest of the score from that position a refrain. To add a fermata, select the start of a melody note, set how long it is held (1.5 times its written value unless you change it, anywhere from 1.1 to 4), and choose **Fermata / clear**. The hold applies to every voice, in the preview and in the exported file.

## Generate, listen and revise

**Generate SATB** suggests chords and the three voices around the melody. It writes root-position triads. Where you have not pinned a chord it chooses among I, IV and V in major, or i, iv and V in minor. The minor dominant uses a raised leading tone. The melody has to be complete. A harmony voice without notes takes the melody's rhythm. A voice that has notes keeps its rhythm, so copy and edit a rhythm first when you want different attacks, rests or ties. What you fixed by hand is kept: locked notes, pinned chords and every rest. Everything else is chosen afresh, so Generate on an edited harmonization may replace notes that are not locked. **Harmonize gaps** is the careful variant: it fills only the notes without a pitch and leaves every other note alone. An entered note outside the recommended range of its voice (soprano C4–A5, alto G3–D5, tenor C3–G4, bass E2–C4) does not block a request: the application lists such notes and asks once whether to go on.

The search considers possible voicings across a sequence of events. It rejects voice crossings, out-of-range generated notes, and parallel perfect fifths or octaves. Ranking favors smooth individual lines, retained common tones, conventional doubling, suitable spacing and cadential motion. Weak stepwise passing and neighbor notes can fit over a single harmony. A bass note the search writes is the root of its chord. The search works around what you fixed. It accepts a locked note that is foreign to the chord around it, a locked bass note on the third or fifth, and two locked voices that cross or move in parallel, and the checker reports them. A chord you pinned stands even where the melody note does not belong to it. Such a chord costs the search enough that it is used only where no other will do. The search is bounded, so a failed search does not prove the passage is impossible to harmonize.

**Fine-tuning by hand.** Select any note of the harmonization on the Pitch tab and enter a new pitch. Tied continuations change together. The chord labels follow the notes. A label you pinned never changes, and a note that disagrees with it is left for the checker to report. Any other label stays while the notes at its change point fit it. When they stop fitting it takes the name of the chord they spell, for example I6 once the bass has the third, or V7 once a voice adds the seventh. When they spell no triad or dominant seventh of the key, the label reads **N/A** in light red. A note that moves by step between its neighbours does not rename a chord, and neither does a note held over from the chord before. If you change a note between two change points and the notes there leave the chord in force, that place gets a label of its own.

**Fine-tuning with the mouse.** Right-click a chord label, or the chord row above any note, for a list of the key's triads at that position. Each line carries a coloured square and a symbol: green ✓ is recommended, yellow ! is acceptable but less standard, red ✕ is not recommended. Rest the pointer on a line for the reason. The ratings come from the checker: red means the melody has a note there that is not in the chord, yellow means a guideline about progressions or cadences, or a chord that is rare in hymns. Every chord can still be chosen, and choosing one works like **Set chord point**. Right-click a harmony note for **Preview notes in chord**, offered wherever a chord is named. It draws every note of that chord within the voice's range beside the note, in the same three colours with the same symbols. Click one to use it, or click elsewhere or press Esc to cancel. The same menu locks, unlocks or clears the note. Tick **Drag to edit pitch** above the score to drag any note up or down. The note follows the key signature, and Shift moves it by semitones. Shift+↑ and Shift+↓ move by a scale degree, Ctrl+↑ and Ctrl+↓ by a whole step, and Alt+↑ and Alt+↓ by a semitone. Harmony notes edited this way are locked. Right-click a clef to show that staff in the treble clef, the treble clef sounding an octave lower, or the bass clef. Soprano and alto start in treble, tenor and bass in bass. The clef changes the picture only, and it is saved with the score.

**Check displayed score** opens a window that stays beside the score and follows what is displayed, a pending suggestion included. A line marked ✕ breaks a rule nearly every textbook keeps: parallel fifths, octaves or unisons, crossed voices, a doubled leading tone, or a note the organ has no key for. A line marked ! is a guideline worth a look: range, spacing over an octave between the upper voices, voice overlap, hidden fifths and octaves in the outer voices, awkward leaps, notes outside the labelled chord that are not passing or neighbour notes, a missing third, an unresolved leading tone or seventh, a dominant followed by a subdominant, a second inversion outside a cadence, a diminished triad in root position, and an unusual chord at the end of a phrase or of the tune. Select a line to jump to its place. The checker names chords from the notes, including inversions and V7, so it can tell you when a hand-edited bass note has turned I into I6. It reports; it does not yet propose fixes.

## Allen R-230 MIDI routing

| Preset | Soprano | Alto | Tenor | Bass |
| --- | --- | --- | --- | --- |
| SAT on Great, B on Pedal | Great · 2 | Great · 2 | Great · 2 | Pedal · 3 |
| S on Swell, AT on Great, B on Pedal | Swell · 1 | Great · 2 | Great · 2 | Pedal · 3 |

You can also set any voice to a custom channel from 1 through 16. The writer emits a Type 1 MIDI file with a conductor track and one named note track per routed channel. Overlapping unisons on the same channel sound until the last voice releases the key. A genuine repeated note can rearticulate. Tempo, meter, key and section markers are included. Select your stops at the console or in GrandOrgue. The export sends no program changes, controller changes, or SysEx.

For the introduction choose none, the written introduction (offered when the score has one), the whole stanza, the first and last phrase, or the last phrase. If a refrain is present, **Stanza and refrain** and **Last phrase of score, incl. refrain** also reproduce the introduction behavior of older scores. The latter starts at the last explicitly marked phrase, even if the refrain begins later. Then set the number of stanzas. Each row gives a stanza its harmonization and, when the score has a refrain, how many times the refrain follows it: 0 goes straight on to the next stanza, 2 or more repeats it, and the refrain can take a different harmonization from its stanza. Any of these choices can also be **Melody only**, which allows single-line melody exports. A harmonization deleted after the arrangement was stored shows as unavailable until you choose another. A fermata is written into the file as a slower tempo over its note, so the notes keep their written lengths. Before exporting, the dialog warns about notes outside the organ's keys (C2–C7 on the manuals, C2–G4 on the pedals). When exporting a last phrase, a part already sounding at its entrance starts at the clip boundary. The written last note and any trailing rest keep their full durations at each join.

## Project structure and checks

`src/choral_builder/model.py` owns the project format, time positions and pitch spelling. `session.py` makes every edit, keeps the undo history and holds a pending suggestion until it is accepted or rejected. `editor.py` and `staff.py` handle input and the four-staff view. `pitch.py` handles pitch intervals and time alignment. `shortcuts.py` owns keyboard and mouse commands, the settings dialog and per-user preferences. `theory.py` holds the chord vocabulary and names chords from notes, `labels.py` keeps the chord labels in step with the notes, and `ratings.py` rates the chords and notes offered in the right-click menus. `harmony.py` contains the voice-leading rules and the ranked search. `audit.py` is the part-writing checker and `checks.py` its window. `performance.py` compiles arrangements and writes MIDI. `playback.py` implements local audition and the export dialog. `app.py` coordinates these parts. The example score is in `src/choral_builder/data/`.

Scores are stored in version 2 of the project format: the melody once, then for each harmonization its three voices, chord points, pins and locks. A score saved by an earlier version opens with each saved version as a harmonization. Pitches that were entered in the old source score become locked notes, and parts that no saved version contained are kept as a harmonization called Entered parts. Nothing on disk changes until you save. The first in-place save writes the new format and retains the old file beside it as `<name>.choral.json.v1.bak` with a numbered suffix if needed. See [Upgrade and merge notes](MERGE_NOTES.md) for older settings that use different melodies.

The score view uses a horizontally scrolling system and supports the rhythmic entry workflow. The prototype uses one key, meter and tempo per score. Lyrics, proposed fixes from the checker, additional voice templates, direct organ-port playback and print engraving are later extensions.

Run the included regression tests after installation from the directory containing `pyproject.toml`.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

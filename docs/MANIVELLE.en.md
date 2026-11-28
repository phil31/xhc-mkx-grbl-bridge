# XHC pendant

*[Version française](MANIVELLE.md)*

An XHC pendant (MPG) can drive the machine alongside gSender: handwheel jogging, axis zeroing, go to work origin and E-stop. Its display shows live positions.

> ⚠️ The pendant's E-stop is **software-based**: it goes through the radio link, the PC and the bridge. It complements the hard-wired E-stop on the machine but **does not replace it**.

Window labels and log messages are in French; their meaning is given in parentheses.

## Models

| Model | USB | Status |
|---|---|---|
| XHC **HB04** (WHB04 wireless, LHB04 wired) | `10CE:EB70` | ✅ tested on a machine |
| XHC **WHB04B-4 / WHB04B-6** (wireless) | `10CE:EB93` | ⚠️ untested (codes from the LinuxCNC driver) |
| XHC **LHB04B-4 / LHB04B-6** (wired) | `10CE:EB93` | ⚠️ untested, same protocol as the WHB04B |

All of them are USB HID devices, wired or wireless: no driver to install.

![Pendant selection](choix_manivelle.png)

The drawings are simplified. To replace one with a real photo, put `images/hb04.png`, `images/whb04b.png` or `images/lhb04b.png` next to the scripts.

If you own a WHB04B, your feedback is very welcome: use the "Retour sur une manivelle" (pendant feedback) *Issue* template.

## Files

| File | Purpose |
|---|---|
| `lancer_cnc_manivelle.bat` | Starts the bridge with the pendant, use it instead of `lancer_cnc_eth.bat` |
| `configurer_manivelle.bat` | Opens the setup window |
| `tester_manivelle.bat` | Pick your pendant from pictures, then test it alone, without the CNC |
| `manivelle_xhc.py` | Pendant driver (one file for all models) |
| `configurer_manivelle.py` | Setup window |
| `grbl_bridge_manivelle.py` | Adds the pendant to `grbl_bridge_eth.py` without modifying it |
| `config_manivelle.json` | Settings, written by the window or on first start |

The pendant's dongle plugs into **the bridge PC**, the one connected to the card. gSender may run on another PC.

## Getting started

1. Plug in the dongle, switch the pendant on and **close Mach3**.
2. Run `configurer_manivelle.bat`, pick your model, then click **Tester la manivelle** (test the pendant). Each button press shows its code, so you can check the suggested codes: keypads vary between batches.
3. Assign a role to each button, then click **Enregistrer** (save). An E-stop button is mandatory.
4. Run `lancer_cnc_manivelle.bat`. Without a pendant, the bridge works as usual; the pendant is detected as soon as the dongle is plugged in.

## How it works

**Machine idle** (no job running)

- **Handwheel**: moves the axis chosen with the selector (X, Y or Z). On Off, the wheel does nothing. Motion is continuous while the wheel turns: each click extends the move in progress, speed follows the wheel, and the machine stops exactly on the requested position.
- **Step**: 0.01 / 0.1 / 1 mm or **continuous**. On the HB04, a button (STEP) changes the step; on the WHB04B, the rotary knob sets it.
- **Continuous**: the axis moves while the wheel turns, faster as the wheel turns faster, up to the axis maximum speed (3000 mm/min by default, reached at about 20 clicks per second). This is the mode for long moves. It stops about 0.4 s after the wheel; at full speed the machine still travels about 15 mm while braking. Distance is not counted in clicks: use a fixed step for exact positioning.
- **Fast mode**: switches to 0.5 / 1 mm steps. For long moves, use the continuous step.
- Reversing, or changing axis or step while moving, first brakes the machine smoothly.
- Spinning the wheel too fast is **capped**: with a fixed step, the machine never travels more than 10 mm after the last click. Extra clicks are dropped: no runaway.
- As with grbl, gSender cannot send G-code while the wheel is moving the machine (`error:9`).

**While a job is running**

- **Only the E-stop** is accepted. The wheel and every other button are ignored.
- The bridge considers a job to be running while it receives G-code and for 3 s after the last line, as well as during a feed hold, a probing move or an alarm.

**The step shown** at the top of the HB04 display is in thousandths of a mm: 10 = 0.01 mm, 100 = 0.1 mm, 500 = 0.5 mm, 1000 = 1 mm, **0 = continuous**. The display cannot show steps above 1 mm.

**The display** is refreshed about 7 times per second, all the time: positions, feed, spindle speed, overrides and step. On the HB04, the left column shows machine position and the right column work position.

## Button roles

| Role (window label) | What the button does |
|---|---|
| E-stop (*Arret d'urgence*) | Immediate stop and alarm in gSender. **Always active**, even during a job. |
| Clear alarm (*Lever l'alarme*) | Same as `$X`, position kept. Refused if the machine is moving or gSender sent G-code less than 3 s ago. |
| Next step (*Pas suivant*) | Cycles through the wheel steps. |
| Fine / fast mode (*Mode precis / rapide*) | Switches between the two step lists. |
| Go to X0 Y0 (*Aller a X0 Y0*) | Raises Z to the safe height (5 mm, work) if needed, then goes to work X0 Y0. |
| Work origin X / Y / Z here (*Origine piece … = ici*) | Sets the work origin of that axis to the current position, like gSender's "Zero" button. |

Settings of the development pendant (HB04): Stop `0x01`, RESET `0x17`, STEP `0x0D`, MODE `0x0E`, GOTO XY 0 `0x05`, X=0 `0x09`, Y=0 `0x0A`, Z=0 `0x0B`.

## Settings (`config_manivelle.json`)

The setup window covers the essentials. The file also holds:

| Key | Default | Purpose |
|---|---|---|
| `pas_mm` / `pas_rapide_mm` | `[0.01, 0.1, 1, "continu"]` / `[0.5, 1]` | Wheel steps |
| `lissage_s` | 0.25 | Fixed steps: time the machine takes to catch up with the wheel. Higher = smoother, lower = snappier |
| `vitesse_continu_mm_min` | 3000 | Maximum speed in continuous step |
| `crans_s_pleine_vitesse` | 20 | Continuous step: wheel rate (clicks per second) that gives maximum speed |
| `arret_continu_s` | 0.3 | Continuous step: reaction time when the wheel stops |
| `max_par_envoi_mm` / `max_par_envoi_rapide_mm` | 10 / 20 | Maximum travel after the last click, against runaway |
| `avance_carte_ms` | 100 | Blocks kept ahead in the card during wheel jogging. Raise it (150, 200) if the log reports the card buffer running empty |
| `z_securite_mm` / `vitesse_goto_mm_min` | 5 / 1500 | Go to X0 Y0 |
| `ecran` | `null` (automatic) | Display write method, see the test |

## Troubleshooting

- **"lecture manivelle impossible"** (cannot read the pendant) or pendant not detected: check the dongle is plugged in, Mach3 is closed and the test works.
- **Frozen display**: the pendant goes to sleep when left alone; touch a button. The test also tries every display write method and shows each attempt's number.
- **A button does nothing**: read its code with the test and fix it in the setup window.
- **The wheel moves in jerks**: read the `[manivelle] roue …` lines in the log (one per move). If they report the card buffer running empty, raise `avance_carte_ms`.
- The bridge log (`passerelle_journal.txt`) records every pendant action, prefixed with `[manivelle]`.

## Protocol

Taken from the open-source LinuxCNC drivers `xhc-hb04` (F. Rible, R. Hopf, M. Alksnys) and `xhc-whb04b-6`.

- **HB04**: input frame `04 button1 button2 selector counts`. 42-byte display (`FE FD 0C`, 6 positions, overrides, feed, spindle, step) sent as 6 *feature* reports #6 of 8 bytes. On Windows the dongle exposes two HID collections: one sends the buttons, the other receives the display.
- **WHB04B**: frame `04 random button1 button2 step selector counts crc`. 21-byte display in 3 reports.

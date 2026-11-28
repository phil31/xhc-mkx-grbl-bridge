# Full guide

*[Version française](GUIDE.md)*

> ⚠️ The machine moves. Keep the **hard-wired** E-stop within reach, spindle off and axes away from the ends for the first tests. Software provided as is, without warranty.

Window labels and log messages are in French; their meaning is given in parentheses.

## 1. How it works

```
 gSender / bCNC ──TCP (grbl 1.1)──▶ grbl_bridge_eth.py ──USB──▶ XHC MKX card ──▶ motors
```

The bridge runs on the PC connected to the XHC MKX card over USB. On the network it presents itself as a **grbl 1.1** controller: gSender (or bCNC) connects over TCP, as to an Ethernet grbl board. The bridge interprets the G-code, plans the moves and sends the card 4 ms motion blocks.

gSender can run on the same PC or on another PC on the network.

## 2. Installation (Windows)

1. Install [Python 3](https://www.python.org/downloads/), ticking **Add python.exe to PATH** (keep the **tcl/tk** option ticked: it is used by the windows).
2. Download the repository and unzip it into a folder.
3. Plug the card in over USB and **close Mach3**: it keeps the card open. The `.bat` files close it if it is running.
4. Run `lancer_cnc_eth.bat` (or `lancer_cnc_manivelle.bat` with an XHC pendant). On first start, the `hidapi` module installs itself.

The bridge window opens. The top line shows the state of gSender and of the card.

## 3. Connecting gSender

In gSender: **Connection → Network (Ethernet)**, IP address of the bridge PC, port **2323**.

- Same PC: `127.0.0.1`.
- To find the PC's IP: `ipconfig` in a command prompt ("IPv4 Address" line).
- Windows Firewall may ask for permission the first time: allow it for private networks.

Command-line options (to put in the `.bat`):

| Option | Purpose |
|---|---|
| `--tcp-port 2323` | TCP port (default 2323) |
| `--bind 0.0.0.0` | Listening address (all interfaces by default) |
| `--mode client --host 192.168.1.50` | The bridge connects to a remote server itself |
| `--no-gui` | No window, console only |

## 4. Machine setup (before the first move)

Settings are made **from gSender**, as on grbl (Configuration / Firmware, or `$n=value` commands in the console). They are applied to the card immediately and saved in `reglages_grbl.json`.

| Setting | Purpose | Where to find the value |
|---|---|---|
| `$100` `$101` `$102` | Steps per mm X / Y / Z | Mach3: Config → Motor Tuning → Steps per |
| `$110` `$111` `$112` | Max speed (mm/min) | Motor Tuning → Velocity (mm/s × 60) |
| `$120` `$121` `$122` | Acceleration (mm/s²) | Motor Tuning → Acceleration |
| `$130` `$131` `$132` | Axis travel (mm) | Measure the machine |
| `$3` | Direction invert (bit 0 = X, bit 1 = Y, bit 2 = Z) | Mach3: Motor Outputs → Dir Low Active |
| `$30` | Max spindle speed (rpm) = 100 % of the spindle output | Spindle / VFD data |
| `$20` | Soft limits (1 = active after `$H`) | |
| `$11` `$12` | Junction deviation, arc tolerance | Keep 0.010 / 0.002 |

⚠️ **Defaults** are those of the development mill (6040: 640 steps/mm, 3000 mm/min, 100 mm/s², travel 390 × 590 × 75 mm, X axis inverted). They are also written at the top of `grbl_bridge_eth.py` (`MACHINE`, `AXIS_INVERT`). **Check them before any move**, then try a small 1 mm jog on each axis and check the direction and the actual distance.

To go back to defaults: `$RST=$` (settings), `$RST=#` (work offsets), `$RST=*` (both).

## 5. Use

### Machine home (`$H`)

The XHC MKX card is used **without limit switches**: `$H` is a *virtual homing*. It takes the **current position** as machine origin (0, 0, 0).

- Jog the machine to its home position by hand, then run `$H` (gSender's Home button or the window's **Origine $H** button).
- Convention: X and Y go from 0 to the travel (positive), Z goes from 0 (top) to −travel.
- Soft limits (`$20=1`) only become active after `$H`: before that, position 0 means nothing physical.

### Jogging

gSender jogs (`$J=`) honour the requested distance. Releasing the continuous jog key stops the axis (0x85 command). Jog ≤ 10 mm: planned blocks, exact distance. Jog > 10 mm: card hardware jog, early stop.

### Running a job

Full grbl 1.1 G-code: G0 G1 G2 G3 (I/J/K or R, G17/G18/G19 planes, helices), G4, G10 L2/L20, G20/G21, G28/G30, G38.2–G38.5, G43.1/G49, G53, G54–G59, G80–G89 (drilling cycles G73 G81 G82 G83 G85 G89, G98/G99 retract), G90/G91, G90.1/G91.1, G92, G93/G94, M0 M1 M2 M30 M3 M5 M7 M8 M9, F S T.

Real-time: feed hold `!`, resume `~` (exactly where the machine stopped), Ctrl-X reset, feed / rapid / spindle overrides, safety door.

Check mode `$C`: the program is read, the machine **does not move**. The window shows it in red.

### Probing

1. Click **Apprendre sonde** (learn probe) in the window, then touch the plate with the tool within 20 s: the bridge finds the input that changes and saves it in `config_passerelle.json`.
2. gSender's probing routines (G38.2…) then work as usual, with a `[PRB:…]` result as on grbl.

### Coolant (M7 / M8)

No output by default. To wire them, put the output bit number in `config_passerelle.json`: `"flood_bit"` (M8) and `"mist_bit"` (M7). `"out_active_low": true` if outputs are active low (default).

## 6. The bridge window

| Area | Content |
|---|---|
| Top bar | gSender connected or not, card state, network rate |
| *Machine* | grbl state, machine and work positions, overrides, homed or not, probe |
| *Jog* | X± Y± Z± buttons, step (continuous or fixed), feed |
| *Commandes* | Hold, resume, reset, home, spindle, learn probe, disconnect gSender |
| **RESET GENERAL** | Reopens USB, reconfigures the card, clears the alarm; position is kept |
| **ARRET D'URGENCE** (E-stop) | Stops the card at once; resume with `$X` or *Reset general* |
| *Journal* (log) | Events, errors, diagnostics |

## 7. Files created at run time

They are created next to the scripts and are not published (see `.gitignore`).

| File | Content |
|---|---|
| `reglages_grbl.json` | `$` settings |
| `origines_piece.json` | G54–G59, G28, G30 offsets |
| `config_passerelle.json` | Probe input, coolant outputs |
| `config_manivelle.json` | Pendant settings (see [MANIVELLE.en.md](MANIVELLE.en.md)) |
| `passerelle_journal.txt` | Log of the last session (every line received) |

## 8. Known limitations

- No limit switches and no real homing: `$H` is virtual.
- **M4** (reverse spindle): no known direction output, the spindle runs forward.
- **G41/G42** (cutter compensation) not supported, as on grbl. **M6** is accepted and ignored: gSender handles tool changes.
- A, B, C axes not supported.
- USB protocol reverse-engineered without manufacturer documentation, tested on **a single machine**.

## 9. Troubleshooting

| Symptom | What to do |
|---|---|
| "Carte XHC (10CE:EB73) introuvable" (card not found) | Card plugged in? Mach3 closed? Unplug / replug USB, then *Reset general* |
| gSender cannot connect | Right IP, port 2323, Windows Firewall, one connection at a time |
| Machine in `Alarm` | `$X` (unlock) or **Reset general** |
| `error:9` | G-code refused in alarm: run `$X` |
| Wrong direction or distance | Fix `$3` and `$100`–`$102` |
| Jerky motion | Read the `diag :` lines in the log (USB rate, card buffer, "famines" = buffer underruns); avoid loading the PC during a job |
| "ECART de position" (position error) in the log | Blocks were lost: report it with the log (*Issues*) |
| "BLOQUE" (stalled) in the log | The queue waits but the card does not move: the log gives the full state, attach it to an *Issue* |

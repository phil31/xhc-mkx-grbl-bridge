#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
grbl_bridge.py - Passerelle grbl 1.1 <-> carte XHC MKX (NcUsbPod)  [ETHERNET + GUI]

gSender se connecte en TCP, passerelle et client dialoguent sur un socket.
La passerelle se presente comme une grbl 1.1 : ligne de bienvenue,
ok/error, rapports d'etat sur '?', commandes temps reel ! ~ Ctrl-X 0x85, $H, $J=.

Corrections jog (v2) :
  - $J= respecte la distance demandee (avant : jog infini jusqu'a la butee)
  - 0x85 (Jog Cancel, envoye par gSender au relache de la touche) arrete le jog
  - '!' pendant un jog annule le jog (comportement grbl)
  - deconnexion du client pendant un jog -> arret du jog
  - si la carte ne s'arrete pas 1,5 s apres l'ordre d'arret -> reset carte + Alarm
  - apres un jog, position interpreteur/planificateur resynchronisee sur la carte

G-code gere (grbl 1.1 complet + cycles de percage) :
  G0 G1 G2 G3 (I/J/K ou R, plans G17/G18/G19, helices, cercles complets)
  G4 G10 L2/L20 G20/G21 G28/G28.1 G30/G30.1 G38.2-G38.5 G40 G43.1/G49 G53
  G54-G59 G61/G64 G80 G81 G82 G83 G73 G85 G89 G98/G99 G90/G91 G90.1/G91.1
  G92/G92.1 G93/G94 ; M0 M1 M2 M30 M3 M4 M5 M6(ignore) M7 M8 M9 ; F S T
Temps reel : ? ! ~ Ctrl-X 0x85 (jog), 0x84 (porte), surcharges 0x90-0x9E, 0xA0/0xA1
Fichiers a cote du script : reglages_grbl.json ($$), origines_piece.json (G54..,
G28/G30), config_passerelle.json (sonde, sorties arrosage), passerelle_journal.txt

Une fenetre Tkinter affiche l'etat de la connexion, les debits d'octets
et donne les boutons utiles (demarrer/arreter, Hold, Resume, Reset,
Homing, MPG/soft-limits, arret d'urgence).

Deux modes reseau :
  serveur (defaut) : la passerelle ecoute, le client (gSender) se connecte.
                      python grbl_bridge.py --mode server --bind 0.0.0.0 --tcp-port 2323
  client           : la passerelle se connecte a un serveur distant.
                      python grbl_bridge.py --mode client --host 192.168.1.50 --tcp-port 2323

Dependances :
    pip install hidapi

SECURITE : la machine bouge. Arret d'urgence a portee de main, broche coupee,
axes loin des butees. Logiciel fourni tel quel, sans garantie.
"""
import argparse
import json
import re
import os
import math
import queue
import socket
import struct
import sys
import threading
import time

try:
    import hid
except ImportError:
    sys.exit("Module 'hid' absent : pip install hidapi")

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:
    sys.exit("Tkinter absent : installez python3-tk (Debian/Ubuntu) "
             "ou activez l'option Tcl/Tk de l'installateur Python (Windows)")


# =============================================================================
# 1. CONFIGURATION MACHINE  (reprise de EKO_6040_Mill.xml <Motor0..2>)
# =============================================================================
MACHINE = {
    #        pas/mm   vitesse mm/s   accel mm/s2   course min  course max (mm)
    "X": (640.0, 50.0, 100.0, 0.0, 390.0),
    "Y": (640.0, 50.0, 100.0, 0.0, 590.0),
    "Z": (640.0, 50.0, 100.0, -75.0, 0.0),
}
AXES = "XYZ"
AXES_ALL = "XYZABC"

# Inversion du sens d'un axe (equivalent du "Dir Low Active" / "Reverse" de Mach3).
# Tout est inverse au niveau de la carte : pas envoyes, jogs, position lue, limites.
# Le reste du programme (gSender, G-code, affichage) ne voit que des mm "normaux".
AXIS_INVERT = {"X": True, "Y": False, "Z": False}
DIR = [-1 if AXIS_INVERT.get(a, False) else 1 for a in AXES] + [1, 1, 1]

SHUTTLE_ACCEL = 512000       # <ShuttleAccel> du profil, p7 de la commande 0x82
HOME_FEED_PERCENT = 20       # <RefSpeed0..2>, vitesse de homing en % de la vitesse max

PERIOD_MS = 4
PERIOD_S = PERIOD_MS / 1000.0

KEEPALIVE_S = 0.15           # chien de garde ~500 ms : 150 ms garde une bonne marge
FLOW_LOW = 95
FEED_CHUNK = 24
JOG_LOOKAHEAD = 50           # blocs max dans la carte pendant un jog court (~200 ms)
JOG_CHUNK = 12
PROBE_LOOKAHEAD = 6          # palpage : ~24 ms d'avance dans la carte (depassement minime)
PROG_LOOKAHEAD = 119

# --- jog ---
JOG_PLANNER_MAX_MM = 10.0    # jog <= 10 mm : blocs planifies (distance exacte)
                             # jog  > 10 mm : jog materiel 0x6A, arret anticipe
JOG_STILL_S = 0.08           # immobile depuis 80 ms = arrete
JOG_STOP_TIMEOUT_S = 1.5     # ordre d'arret sans effet apres 1,5 s -> reset carte
JOG_TIME_MARGIN_S = 2.0      # duree max d'un jog = distance/vitesse + marge

DEFAULT_FEED = 600.0

DEFAULT_TCP_PORT = 2323
RECONNECT_DELAY_S = 2.0

GRBL_VERSION = "1.1h"
GRBL_SETTINGS = {
    0: 10, 1: 255, 2: 0,
    3: sum(1 << i for i, a in enumerate(AXES) if AXIS_INVERT.get(a, False)),   # inversion de sens
    4: 0, 5: 0, 6: 0, 10: 1, 11: 0.010,
    12: 0.002, 13: 0, 20: 1, 21: 0, 22: 0, 23: 0, 24: 25.0, 25: 500.0,
    26: 250.0, 27: 1.0, 28: 1.0, 29: 1.0, 30: 1000.0, 31: 0, 32: 0,
    100: MACHINE["X"][0], 101: MACHINE["Y"][0], 102: MACHINE["Z"][0],
    110: MACHINE["X"][1] * 60, 111: MACHINE["Y"][1] * 60, 112: MACHINE["Z"][1] * 60,
    120: MACHINE["X"][2], 121: MACHINE["Y"][2], 122: MACHINE["Z"][2],
    130: MACHINE["X"][4] - MACHINE["X"][3], 131: MACHINE["Y"][4] - MACHINE["Y"][3],
    132: MACHINE["Z"][4] - MACHINE["Z"][3],
}
DEFAULT_SETTINGS = dict(GRBL_SETTINGS)
# reglages "entiers" dans grbl (affiches sans decimales)
INT_SETTINGS = {0, 1, 2, 3, 4, 5, 6, 10, 13, 20, 21, 22, 23, 30, 31, 32}
SETTINGS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reglages_grbl.json")



def fmt_setting(k, v):
    if k in INT_SETTINGS or (k not in DEFAULT_SETTINGS and float(v).is_integer()):
        return f"${k}={int(v)}"
    return f"${k}={float(v):.3f}"


def apply_settings_to_machine():
    """Recopie les reglages grbl dans MACHINE et DIR (pas/mm, vitesses, accel,
    courses, inversion de sens $3)."""
    for i, a in enumerate(AXES):
        spu, vel, acc, cmin, cmax = MACHINE[a]
        spu = float(GRBL_SETTINGS.get(100 + i, spu))
        vel = float(GRBL_SETTINGS.get(110 + i, vel * 60)) / 60.0
        acc = float(GRBL_SETTINGS.get(120 + i, acc))
        travel = abs(float(GRBL_SETTINGS.get(130 + i, cmax - cmin)))
        # meme convention que le profil : Z vers le bas (course negative), X/Y positives
        if cmin < 0 and cmax <= 0:
            cmin, cmax = -travel, 0.0
        else:
            cmin, cmax = 0.0, travel
        MACHINE[a] = (spu, vel, acc, cmin, cmax)
        DIR[i] = -1 if (int(GRBL_SETTINGS.get(3, 0)) >> i) & 1 else 1


def load_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        for k, v in data.items():
            GRBL_SETTINGS[int(k)] = v
    except (OSError, ValueError, TypeError):
        pass
    apply_settings_to_machine()


def save_settings():
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump({str(k): v for k, v in sorted(GRBL_SETTINGS.items())}, f, indent=1)
    except OSError:
        pass


CFG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config_passerelle.json")
CFG = {
    "probe_bit": None,        # bit d'entree de la sonde (appris depuis la fenetre)
    "probe_active": 1,        # niveau du bit quand la sonde touche
    "flood_bit": None,        # bit de sortie arrosage (M8), None = non cable
    "mist_bit": None,         # bit de sortie brouillard (M7)
    "out_active_low": True,   # sorties actives a 0 (masque initial 0xEFFF)
}


def load_cfg():
    try:
        with open(CFG_FILE, encoding="utf-8") as f:
            CFG.update(json.load(f))
    except (OSError, ValueError):
        pass


def save_cfg():
    try:
        with open(CFG_FILE, "w", encoding="utf-8") as f:
            json.dump(CFG, f, indent=1)
    except OSError:
        pass


CMD_INIT = 0x04
CMD_END_TRAJ = 0x03
CMD_FREQ = 0x0B
CMD_JOG_PARAMS = 0x3F
CMD_JOG_START = 0x6A
CMD_PROBE = 0x6C
CMD_SOFTLIM_MIN = 0x7D
CMD_SOFTLIM_MAX = 0x7E
CMD_BACKLASH = 0x7F
CMD_VELOCITY = 0x81
CMD_STEPS_UNIT = 0x82
CMD_ACCEL = 0x83
CMD_SET_POS = 0xA0
CMD_HOME_MOVE = 0xA6
CMD_HOME_DONE = 0x17
CMD_OUTPUTS = 0xAF
CMD_SPINDLE = 0xB0
CMD_HOME_LIM_EN = 0xB1
CMD_INPUT_CFG = 0xC8
CMD_JOG_STOP = 0xC9
CMD_RESET = 0xCA

BLOCK_TAG = 0x69

FLAG_ERROR = 0x02
FLAG_RESET = 0x10
FLAG_BUF_FULL = 0x20
FLAG_MOVING = 0x40
FLAG_HOLD = 0x80

# octets temps reel grbl
RT_STATUS = 0x3F      # ?
RT_HOLD = 0x21        # !
RT_RESUME = 0x7E      # ~
RT_RESET = 0x18       # Ctrl-X
RT_JOG_CANCEL = 0x85

VID, PID = 0x10CE, 0xEB73


# =============================================================================
# 2. COUCHE CARTE XHC MKX
# =============================================================================
class MKXCard:
    """Transport HID vers la carte : trames de 51 octets, etat en continu."""

    def __init__(self):
        self.h_out = self.h_in = self.h_feat = None
        self.seq = 0
        self.t_last_tx = 0.0
        self.outputs = 0xEFFF
        self._status = {"valid": False, "flags": 0, "pos": [0] * 6, "buffer": 0, "line": 0,
                        "inputs": None, "spindle_raw": 0}
        self._lock = threading.RLock()
        self._running = False
        self.diag_reset()
        self.stat_ack_cc = 0          # accuses 0xCC recus (trame renvoyee)
        self.stat_ack_bad = 0         # accuses illisibles (trame renvoyee)
        self.stat_frames_lost = 0     # trames abandonnees apres 50 essais

    def open(self):
        self.h_out = self.h_in = self.h_feat = None
        devs = hid.enumerate(VID, PID)
        if not devs:
            raise RuntimeError("Carte XHC (10CE:EB73) introuvable. Mach3 est-il ferme ?")
        mi0 = [d for d in devs if d.get("interface_number") == 0]
        mi1 = [d for d in devs if d.get("interface_number") == 1]
        if not mi1:
            raise RuntimeError("Interface mi_01 (sortie) introuvable")
        self.h_out = hid.device()
        self.h_out.open_path(mi1[0]["path"])
        for d in mi0:
            h = hid.device()
            h.open_path(d["path"])
            try:
                r = h.get_feature_report(6, 5)
                ok = len(r) >= 2
            except (IOError, OSError, ValueError):
                ok = False
            if ok and self.h_feat is None:
                self.h_feat = h
            elif self.h_in is None:
                self.h_in = h
        if self.h_in is None:
            self.h_in = self.h_feat
        if self.h_feat is None:
            self.h_feat = self.h_in
        if self.h_in is None:
            raise RuntimeError("Aucune collection mi_00 exploitable")
        self.h_in.set_nonblocking(1)

    def start_reader(self):
        self._running = True
        self._thread = threading.Thread(target=self._reader, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        th = getattr(self, "_thread", None)
        if th is not None and th is not threading.current_thread():
            th.join(timeout=0.5)
        self._thread = None

    def close(self):
        with self._lock:
            for h in {id(x): x for x in (self.h_out, self.h_in, self.h_feat) if x}.values():
                try:
                    h.close()
                except Exception:
                    pass
            self.h_out = self.h_in = self.h_feat = None

    def reopen(self):
        """Ferme et rouvre la carte USB (apres debranchement, erreur HID...)."""
        self.stop()
        self.close()
        self._status = {"valid": False, "flags": 0, "pos": [0] * 6, "buffer": 0, "line": 0,
                        "inputs": None, "spindle_raw": 0}
        self.seq = 0
        self.t_last_tx = 0.0
        time.sleep(0.2)
        self.open()
        self.start_reader()

    def send_payload(self, payload: bytes, retry=False):
        payload = payload.ljust(48, b"\0")
        # verrou sur ecriture + accuse : la GUI et la boucle principale
        # peuvent envoyer en meme temps, l'accuse doit suivre sa trame
        with self._lock:
            if not retry:
                self.seq = (self.seq + 1) & 0xFF
                if self.seq == 0xA5:
                    self.seq = 0xA6
            cks = (self.seq + sum(payload)) & 0xFF
            frame = bytes([0x00, self.seq]) + payload + bytes([cks])
            t0 = time.perf_counter()
            n = self.h_out.write(frame)
            if n is not None and n < 0:
                raise IOError("Echec ecriture HID")
            t1 = time.perf_counter()
            ack = self.read_ack()
            t2 = time.perf_counter()
            # statistiques pour le diagnostic des a-coups
            self.diag_frames += 1
            self.diag_write += t1 - t0
            self.diag_ack += t2 - t1
            self.diag_max = max(self.diag_max, t2 - t0)
            return ack

    def diag_reset(self):
        self.diag_frames = 0
        self.diag_write = 0.0
        self.diag_ack = 0.0
        self.diag_max = 0.0

    def read_ack(self):
        try:
            r = self.h_feat.get_feature_report(6, 5)
        except Exception:
            return None
        if len(r) < 5 or r[1] not in (0xAA, 0xCC):
            return None
        self.t_last_tx = time.time()
        return {"ack": r[1], "buffer": r[2] | (r[3] << 8), "flags": r[4]}

    def cmd(self, code, p=None):
        p = list(p or []) + [0] * 10
        payload = bytes([code]) + struct.pack("<10i", *[int(v) for v in p[:10]])
        return self.send_payload(payload)

    def send_blocks(self, blocks):
        """Envoie les blocs par trames de 3.
        Accuse illisible -> trame renvoyee avec le MEME numero de sequence (comme
        NcUsbPod.dll), 5 essais max. Un accuse 0xCC est compte mais considere comme
        accepte : sa signification n'est pas confirmee, et le traiter comme un refus
        bloquait la machine. Le controle de position en fin de mouvement dira si
        des blocs se perdent."""
        last = None
        for i in range(0, len(blocks), 3):
            payload = b""
            for line, d in blocks[i:i + 3]:
                payload += bytes([BLOCK_TAG, (line >> 16) & 0xFF, line & 0xFF, (line >> 8) & 0xFF])
                payload += struct.pack("<6h", *[d[k] * DIR[k] for k in range(6)])
            ack = self.send_payload(payload)
            tries = 0
            while ack is None and tries < 5:
                tries += 1
                self.stat_ack_bad += 1
                time.sleep(0.002)
                ack = self.send_payload(payload, retry=True)
            if ack is None:
                self.stat_frames_lost += 1
            elif ack["ack"] == 0xCC:
                self.stat_ack_cc += 1
            last = ack
        return last

    def keepalive(self, period=KEEPALIVE_S):
        if time.time() - self.t_last_tx > period:
            return self.cmd(CMD_OUTPUTS, [0, self.outputs, 0])
        return None

    def _reader(self):
        while self._running:
            try:
                r = self.h_in.read(64, 20)
            except Exception:
                time.sleep(0.01)
                continue
            if not r:
                continue
            b = list(r)
            if len(b) == 38:
                b = [0] + b
            if len(b) < 39 or b[1] != 0xC9:
                continue
            if (sum(b[1:38]) & 0xFF) != b[38]:
                continue
            pos = [struct.unpack(">i", bytes(b[6 + 4 * i:10 + 4 * i]))[0] * DIR[i] for i in range(6)]
            self._status = {
                "valid": True,
                "flags": b[2],
                "line": (b[3] << 16) | (b[4] << 8) | b[5],
                "pos": pos,
                "inputs": ((b[32] << 8) | b[33]) if (b[30], b[31]) == (0xAB, 0xAC) else None,
                "spindle_raw": (b[34] << 8) | b[35],
                "buffer": (b[36] << 8) | b[37],
            }

    def status(self):
        return dict(self._status)

    def configure(self):
        spu = [MACHINE[a][0] for a in AXES] + [0.0, 0.0, 0.0]
        vel = [MACHINE[a][1] for a in AXES] + [0.0, 0.0, 0.0]
        acc = [MACHINE[a][2] for a in AXES] + [0.0, 0.0, 0.0]
        self.cmd(CMD_RESET, [0, 3, 3, 3])
        time.sleep(0.1)
        self.cmd(CMD_INIT)
        rates = [s * v for s, v in zip(spu, vel)]
        fmax = int(max(rates))
        fmax_ab = int(max(rates[2:]))
        table = [15000, 28000, 45000, 85000, 150000, 250000, 350000, 2500000]
        idx = next((i for i, t in enumerate(table) if fmax <= t), 7)
        self.cmd(CMD_FREQ, [0, PERIOD_MS, idx, max(1, fmax // 1000), 12,
                            max(1, fmax_ab // 1000), 0])
        self.cmd(CMD_INPUT_CFG, [0, 0, 0, 0, 0, 0, 0])
        self.cmd(CMD_SET_POS, [0, 0, 0, 0, 0, 0, 0, 0])
        self.cmd(CMD_VELOCITY, [0] + [int(v) for v in vel])
        self.cmd(CMD_STEPS_UNIT, [0] + [int(s) for s in spu] + [SHUTTLE_ACCEL])
        self.cmd(CMD_BACKLASH, [0, 0, 0, 0, 0, 0, 0, 0])
        self.cmd(CMD_ACCEL, [0] + [int(a) for a in acc])
        self.cmd(CMD_OUTPUTS, [0, self.outputs, 0])
        time.sleep(0.15)

    def set_soft_limits(self, enabled=True):
        lo, hi = [], []
        for i, a in enumerate(AXES):
            spu, _, _, cmin, cmax = MACHINE[a]
            if DIR[i] < 0:                 # axe inverse : bornes en coordonnees carte
                cmin, cmax = -cmax, -cmin
            lo.append(int(round(cmin * spu)))
            hi.append(int(round(cmax * spu)))
        lo += [0, 0, 0]
        hi += [0, 0, 0]
        self.cmd(CMD_SOFTLIM_MIN, [0] + lo + [1 if enabled else 0])
        self.cmd(CMD_SOFTLIM_MAX, [0] + hi + [1 if enabled else 0])

    def set_position_mm(self, xyz):
        p = [int(round(xyz[i] * MACHINE[a][0])) * DIR[i] for i, a in enumerate(AXES)] + [0, 0, 0]
        self.cmd(CMD_SET_POS, [0] + p + [0, 0])

    def estop(self):
        self.cmd(CMD_RESET, [0, 3, 3, 3])

    def spindle(self, on, percent=0):
        self.cmd(CMD_SPINDLE, [0, int(percent), 1 if on else 0, 0, 0])

    def jog_start(self, axis_idx, speed_mm_s):
        spu, _, acc, _, _ = MACHINE[AXES[axis_idx]]
        axis = AXES_ALL.index(AXES[axis_idx])
        self.cmd(CMD_JOG_PARAMS, [0, axis, int(acc), int(acc * spu * PERIOD_S * PERIOD_S), int(spu)])
        v = max(1, int(abs(speed_mm_s) + 0.5)) * (1 if speed_mm_s > 0 else -1) * DIR[axis_idx]
        target = 99999999 if v > 0 else -99999999
        self.cmd(CMD_JOG_START, [0, axis, v, target])

    def jog_stop(self, axis_idx):
        axis = AXES_ALL.index(AXES[axis_idx])
        self.cmd(CMD_JOG_STOP, [0, axis])

    def home_axis(self, axis_idx, speed_mm_s):
        spu, _, acc, _, _ = MACHINE[AXES[axis_idx]]
        axis = AXES_ALL.index(AXES[axis_idx])
        self.cmd(CMD_INPUT_CFG, [0, 0, 0, 0, 0, 0, 1 << axis])
        self.cmd(CMD_JOG_PARAMS, [0, axis, int(acc), int(acc * spu * PERIOD_S * PERIOD_S), int(spu)])
        v = max(1, int(abs(speed_mm_s) + 0.5)) * (1 if speed_mm_s > 0 else -1) * DIR[axis_idx]
        self.cmd(CMD_HOME_MOVE, [0, axis, v, 99999999 if v > 0 else -99999999])


# =============================================================================
# 3. INTERPRETEUR G-CODE
# =============================================================================
class GCodeError(Exception):
    pass


class Interpreter:
    """Interpreteur G-code : jeu grbl 1.1 complet + cycles de percage.

    Rend, pour chaque ligne, une liste ordonnee d'elements :
      - segments de mouvement {"start","end","vmax","type"} en coordonnees machine (mm)
      - commandes {"cmd": ...} executees a leur place dans la file :
        spindle, coolant, dwell, pause (M0/M1/M6), end (M2/M30), probe (G38.x)

    Gere : G0 G1 G2 G3 (I/J/K ou R, plans G17/G18/G19, helices, cercles complets),
    G4, G10 L2/L20, G17-19, G20/21, G28/G28.1, G30/G30.1, G38.2-38.5, G40,
    G43.1/G49, G53, G54-G59, G61/G64, G80, G81/G82/G83/G73/G85/G89 + G98/G99,
    G90/G91, G90.1/G91.1, G92/G92.1, G93/G94, M0 M1 M2 M30 M3 M4 M5 M6 M7 M8 M9, F S T.
    """

    OFFSETS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "origines_piece.json")

    # codes G acceptes (x10). Tout autre code G -> erreur, comme grbl.
    G_OK = {0, 10, 20, 30, 40, 100, 170, 180, 190, 200, 210, 280, 281, 300, 301,
            382, 383, 384, 385, 400, 431, 490, 530, 540, 550, 560, 570, 580, 590,
            610, 611, 640, 800, 730, 810, 820, 830, 850, 890, 900, 901, 910, 911,
            920, 921, 930, 940, 980, 990}
    MOTION = {0, 10, 20, 30, 382, 383, 384, 385, 800, 730, 810, 820, 830, 850, 890}
    CYCLES = {730, 810, 820, 830, 850, 890}

    def __init__(self):
        self.wcs = {n: [0.0, 0.0, 0.0] for n in range(1, 7)}   # 1 = G54 ... 6 = G59
        self.g28 = [0.0, 0.0, 0.0]      # positions machine memorisees (G28.1 / G30.1)
        self.g30 = [0.0, 0.0, 0.0]
        self.prb = [0.0, 0.0, 0.0]      # dernier palpage (machine)
        self.prb_ok = False
        self.mpos = [0.0, 0.0, 0.0]     # position machine (fin de la file)
        self.reset_modal()
        self.cur_wcs = 1
        self.g92 = [0.0, 0.0, 0.0]
        self.tlo = 0.0
        self.pos = [0.0, 0.0, 0.0]
        self.load_offsets()
        self._refresh_pos()

    def reset_modal(self, full=True):
        """Etat modal par defaut (demarrage, et M2/M30 comme grbl)."""
        self.motion = 0 if full else 10    # x10 : G0 au demarrage, G1 apres M2
        self.plane = 17
        self.units = 1.0
        self.absolute = True
        self.arc_abs = False               # G91.1 (I/J/K relatifs) par defaut
        self.inverse_time = False          # G94
        self.retract_r = False             # G98 par defaut
        self.spindle_on = False
        self.spindle_dir = 3
        self.mist = False
        self.flood = False
        if full:
            self.feed = DEFAULT_FEED / 60.0
            self.spindle_s = 0.0
            self.tool = 0
        else:
            self.cur_wcs = 1
        self.cycle = None                  # parametres modaux du cycle (R, Z, Q, P)
        self.cycle_z0 = None

    # ---------------------------------------------------------------- reperes
    @property
    def last_g(self):                      # compatibilite
        return self.motion // 10 if self.motion in (0, 10, 20, 30) else 1

    @property
    def offset(self):
        w = self.wcs[self.cur_wcs]
        return [w[0] + self.g92[0], w[1] + self.g92[1], w[2] + self.g92[2] + self.tlo]

    def load_offsets(self):
        try:
            with open(self.OFFSETS_FILE, encoding="utf-8") as f:
                data = json.load(f)
            for k, v in data.get("wcs", {}).items():
                n = int(k)
                if 1 <= n <= 6 and len(v) == 3:
                    self.wcs[n] = [float(c) for c in v]
            cur = int(data.get("cur", 1))
            self.cur_wcs = cur if 1 <= cur <= 6 else 1
            for key in ("g28", "g30"):
                v = data.get(key)
                if isinstance(v, list) and len(v) == 3:
                    setattr(self, key, [float(c) for c in v])
        except (OSError, ValueError, TypeError):
            pass

    def save_offsets(self):
        try:
            with open(self.OFFSETS_FILE, "w", encoding="utf-8") as f:
                json.dump({"wcs": {str(k): v for k, v in self.wcs.items()},
                           "cur": self.cur_wcs, "g28": self.g28, "g30": self.g30}, f, indent=1)
        except OSError:
            pass

    def _refresh_pos(self):
        off = self.offset
        self.pos = [self.mpos[i] - off[i] for i in range(3)]

    # ---------------------------------------------------------------- lecture
    @staticmethod
    def _words(line):
        out = []
        i = 0
        n = len(line)
        while i < n:
            c = line[i]
            if c.isalpha():
                j = i + 1
                while j < n and line[j] in " \t":
                    j += 1                      # "X 10" tolere
                k = j
                while k < n and (line[k].isdigit() or line[k] in "+-."):
                    k += 1
                try:
                    out.append((c.upper(), float(line[j:k])))
                except ValueError:
                    raise GCodeError(f"mot invalide '{c}'")
                i = k
            else:
                i += 1
        return out

    @staticmethod
    def clean(line):
        line = re.sub(r"\([^)]*\)", " ", line.split(";")[0])
        return line.replace("%", " ").strip()

    def parse_and_plan(self, line):
        line = self.clean(line)
        if not line:
            return []
        words = self._words(line)
        gs = [int(round(v * 10)) for k, v in words if k == "G"]
        ms = [int(round(v)) for k, v in words if k == "M"]
        val = {}
        for k, v in words:
            if k not in "GM":
                if k in val and k != "N":
                    raise GCodeError(f"mot {k} repete")
                val[k] = v
        for gi in gs:
            if gi not in self.G_OK:
                raise GCodeError(f"G{gi / 10:g} non gere")
        for gi in (410, 420):
            if gi in gs:
                raise GCodeError("compensation de rayon G41/G42 non geree (comme grbl)")
        u = self.units if 210 not in gs and 200 not in gs else (25.4 if 200 in gs else 1.0)
        items = []

        # 2-3. mode d'avance + F
        if 930 in gs:
            self.inverse_time = True
        if 940 in gs:
            self.inverse_time = False
        # 12. unites (avant F/axes de la meme ligne)
        if 200 in gs:
            self.units = 25.4
        if 210 in gs:
            self.units = 1.0
        u = self.units
        f_word = val.get("F")
        if f_word is not None and not self.inverse_time:
            self.feed = abs(f_word) * u / 60.0
        # 4-5. S, T
        if "S" in val:
            new_s = abs(val["S"])
            if new_s != self.spindle_s:
                self.spindle_s = new_s
                if self.spindle_on and not any(m in (3, 4, 5) for m in ms):
                    items.append({"cmd": "spindle", "on": True, "dir": self.spindle_dir,
                                  "rpm": self.spindle_s})
        if "T" in val:
            self.tool = int(val["T"])
        # 6. M6
        if 6 in ms:
            # comme grbl : M6 est accepte et ignore (gSender gere le changement
            # d'outil lui-meme selon ses reglages) - simple trace dans le journal
            items.append({"cmd": "toolchange", "tool": self.tool})
        # 7. broche
        for m in ms:
            if m in (3, 4):
                self.spindle_on, self.spindle_dir = True, m
                items.append({"cmd": "spindle", "on": True, "dir": m, "rpm": self.spindle_s})
            elif m == 5:
                self.spindle_on = False
                items.append({"cmd": "spindle", "on": False, "dir": 3, "rpm": 0.0})
        # 8. arrosage
        if 7 in ms or 8 in ms or 9 in ms:
            if 9 in ms:
                self.mist = self.flood = False
            if 7 in ms:
                self.mist = True
            if 8 in ms:
                self.flood = True
            items.append({"cmd": "coolant", "mist": self.mist, "flood": self.flood})
        # 10. tempo G4 (P en secondes, comme grbl)
        if 40 in gs:                       # G4 (x10 = 40 ; G40 = 400)
            p = val.get("P")
            if p is None or p < 0:
                raise GCodeError("G4 sans P")
            items.append({"cmd": "dwell", "s": float(p)})
        # 11. plan, 13. G40, 14. longueur d'outil
        for gi in gs:
            if gi in (170, 180, 190):
                self.plane = gi // 10
        if 431 in gs:
            if "Z" not in val:
                raise GCodeError("G43.1 sans Z")
            self.tlo = val["Z"] * u
            self._refresh_pos()
        if 490 in gs:
            self.tlo = 0.0
            self._refresh_pos()
        # 15. repere piece
        for gi in gs:
            if gi in (540, 550, 560, 570, 580, 590):
                self.cur_wcs = gi // 10 - 53
                self._refresh_pos()
                self.save_offsets()
        # 17. distances
        if 900 in gs:
            self.absolute = True
        if 910 in gs:
            self.absolute = False
        if 901 in gs:
            self.arc_abs = True
        if 911 in gs:
            self.arc_abs = False
        # 18. retrait des cycles
        if 980 in gs:
            self.retract_r = False
        if 990 in gs:
            self.retract_r = True

        axes_words = {AXES.index(k): v * u for k, v in val.items() if k in AXES}

        # 19. commandes non modales
        if 100 in gs:                                           # G10
            L = int(val.get("L", -1))
            P = int(val.get("P", 0)) or self.cur_wcs
            if L not in (2, 20) or not 1 <= P <= 6:
                raise GCodeError("G10 : seuls L2 / L20 avec P0..P6 sont geres")
            for i, v in axes_words.items():
                if L == 20:
                    tl = self.tlo if i == 2 else 0.0
                    self.wcs[P][i] = self.mpos[i] - self.g92[i] - tl - v
                else:
                    self.wcs[P][i] = v
            self.save_offsets()
            self._refresh_pos()
            return items
        if 281 in gs or 301 in gs:                              # G28.1 / G30.1
            setattr(self, "g28" if 281 in gs else "g30", list(self.mpos))
            self.save_offsets()
            return items
        if 920 in gs:                                           # G92
            if not axes_words:
                raise GCodeError("G92 sans axe")
            for i, v in axes_words.items():
                tl = self.tlo if i == 2 else 0.0
                self.g92[i] = self.mpos[i] - self.wcs[self.cur_wcs][i] - tl - v
            self._refresh_pos()
            return items
        if 921 in gs:                                           # G92.1
            self.g92 = [0.0, 0.0, 0.0]
            self._refresh_pos()
            return items
        if 280 in gs or 300 in gs:                              # G28 / G30
            home = self.g28 if 280 in gs else self.g30
            mid = list(self.mpos)
            for i, v in axes_words.items():
                mid[i] = self._abs_target(i, v)
            end = list(mid)
            for i in (axes_words or {0: 0, 1: 0, 2: 0}):
                end[i] = home[i]
            items += self._line(mid, True) + self._line(end, True)
            return items

        # 20. mouvement
        new_motion = [gi for gi in gs if gi in self.MOTION]
        if len(new_motion) > 1:
            raise GCodeError("plusieurs modes de mouvement sur la ligne")
        if new_motion:
            nm = new_motion[0]
            if nm == 800:
                self.cycle = None
                self.cycle_z0 = None
                self.motion = 800
            elif nm in self.CYCLES:
                if self.motion not in self.CYCLES:
                    self.cycle_z0 = self.mpos[2]        # niveau initial (G98)
                self.motion = nm
                self.cycle = {}
            else:
                self.motion = nm
        if self.motion in self.CYCLES and self.cycle is not None:
            for k in ("R", "Z", "Q", "P"):
                if k in val:
                    self.cycle[k] = val[k] * (u if k != "P" else 1.0)

        if 530 in gs:                                           # G53 : machine, cette ligne
            if self.motion not in (0, 10):
                raise GCodeError("G53 seulement avec G0/G1")
            end = list(self.mpos)
            for i, v in axes_words.items():
                end[i] = v
            items += self._line(end, self.motion == 0, f_word)
        elif axes_words or (self.motion in (20, 30) and any(k in val for k in "IJKR")):
            if self.motion == 800:
                raise GCodeError("axes sans mode de mouvement (G80 actif)")
            if self.motion in (382, 383, 384, 385):
                end = list(self.mpos)
                for i, v in axes_words.items():
                    end[i] = self._abs_target(i, v)
                if f_word is None and self.feed <= 0:
                    raise GCodeError("palpage sans F")
                items.append({"cmd": "probe", "mode": self.motion, "start": list(self.mpos),
                              "end": end, "feed": self.feed})
                self.mpos = end                     # recale par la passerelle apres palpage
                self._refresh_pos()
            elif self.motion in self.CYCLES:
                items += self._canned_cycle(axes_words, val)
            elif self.motion in (20, 30):
                items += self._arc(axes_words, val, u, f_word)
            else:
                end = list(self.mpos)
                for i, v in axes_words.items():
                    end[i] = self._abs_target(i, v)
                items += self._line(end, self.motion == 0, f_word)

        # 21. fin / arret programme
        if 0 in ms or 1 in ms:
            items.append({"cmd": "pause", "why": "M0" if 0 in ms else "M1"})
        if 2 in ms or 30 in ms:
            self.reset_modal(full=False)
            self.g92 = self.g92                       # grbl garde G92
            self._refresh_pos()
            items.append({"cmd": "end"})
        return items

    def _abs_target(self, i, v):
        """Cible machine d'un axe selon G90/G91 (v deja en mm)."""
        if self.absolute:
            return v + self.offset[i]
        return self.mpos[i] + v

    def _inv_time_vmax(self, length, f_word, rapid):
        if rapid:
            return 1e9
        if self.inverse_time:
            if f_word is None or f_word <= 0:
                raise GCodeError("G93 : F obligatoire sur chaque ligne")
            return length * f_word / 60.0         # F = 1/duree en minutes
        if self.feed <= 0:
            raise GCodeError("avance F nulle")
        return self.feed

    def _line(self, end_mpos, rapid, f_word=None):
        start = list(self.mpos)
        length = math.sqrt(sum((end_mpos[i] - start[i]) ** 2 for i in range(3)))
        self.mpos = list(end_mpos)
        self._refresh_pos()
        if length < 1e-9:
            return []
        return [{"type": "rapid" if rapid else "feed", "start": start, "end": list(end_mpos),
                 "vmax": self._inv_time_vmax(length, f_word, rapid)}]

    # ---------------------------------------------------------------- arcs
    def _arc(self, axes_words, val, u, f_word):
        a0i, a1i, lin = {17: (0, 1, 2), 18: (2, 0, 1), 19: (1, 2, 0)}[self.plane]
        off_letter = {0: "I", 1: "J", 2: "K"}
        start = list(self.mpos)
        end = list(self.mpos)
        for i, v in axes_words.items():
            end[i] = self._abs_target(i, v)
        is_cw = self.motion == 20
        sx, sy = start[a0i], start[a1i]
        ex, ey = end[a0i], end[a1i]
        if "R" in val:
            r = val["R"] * u
            dx, dy = ex - sx, ey - sy
            d2 = dx * dx + dy * dy
            if d2 < 1e-12:
                raise GCodeError("arc R : debut = fin")
            h2 = r * r - d2 / 4.0
            if h2 < -1e-6 * r * r:
                raise GCodeError("arc R : rayon trop petit pour la corde")
            h = math.sqrt(max(0.0, h2))
            # centre a gauche de la corde pour G3, a droite pour G2 ; R<0 : grand arc
            sgn = -1.0 if is_cw else 1.0
            if r < 0:
                sgn = -sgn
            mx, my = (sx + ex) / 2.0, (sy + ey) / 2.0
            ln = math.sqrt(d2)
            cx = mx - sgn * h * dy / ln
            cy = my + sgn * h * dx / ln
            r = abs(r)
        else:
            oi = val.get(off_letter[a0i], 0.0) * u
            oj = val.get(off_letter[a1i], 0.0) * u
            if self.arc_abs:
                cx, cy = oi + self.offset[a0i], oj + self.offset[a1i]
            else:
                cx, cy = sx + oi, sy + oj
            r = math.hypot(sx - cx, sy - cy)
            if r < 1e-6:
                raise GCodeError("arc sans centre (I/J/K ou R manquant)")
            r_end = math.hypot(ex - cx, ey - cy)
            if abs(r_end - r) > max(0.005, 0.001 * r):
                raise GCodeError(f"arc : fin hors du cercle (ecart {abs(r_end - r):.3f} mm)")
        t0 = math.atan2(sy - cy, sx - cx)
        t1 = math.atan2(ey - cy, ex - cx)
        if is_cw:
            if t1 >= t0 - 1e-9:
                t1 -= 2 * math.pi
        else:
            if t1 <= t0 + 1e-9:
                t1 += 2 * math.pi
        sweep = t1 - t0
        # cercle complet : debut = fin avec I/J/K -> 360 degres
        if "R" not in val and math.hypot(ex - sx, ey - sy) < 1e-6:
            sweep = -2 * math.pi if is_cw else 2 * math.pi
        # decoupage selon la tolerance d'arc $12 (comme grbl)
        tol = max(1e-4, float(GRBL_SETTINGS.get(12, 0.002)))
        dth = 2 * math.acos(max(-1.0, min(1.0, 1 - tol / r))) if r > tol else math.pi / 4
        n = max(2, int(math.ceil(abs(sweep) / max(dth, 1e-4))))
        n = min(n, 20000)
        arc_len = math.hypot(abs(sweep) * r, end[lin] - start[lin])
        vmax = self._inv_time_vmax(arc_len, f_word, False)
        # acceleration centripete v^2/r bornee a l'acceleration machine
        a_pl = min(MACHINE[AXES[a0i]][2], MACHINE[AXES[a1i]][2])
        vmax = min(vmax, math.sqrt(a_pl * r))
        segs = []
        prev = list(start)
        for k in range(1, n + 1):
            th = t0 + sweep * k / n
            pt = [0.0, 0.0, 0.0]
            pt[a0i] = cx + r * math.cos(th)
            pt[a1i] = cy + r * math.sin(th)
            pt[lin] = start[lin] + (end[lin] - start[lin]) * k / n
            if k == n:
                pt = list(end)
            segs.append({"type": "feed", "start": prev, "end": pt, "vmax": vmax})
            prev = pt
        self.mpos = list(end)
        self._refresh_pos()
        return segs

    # ---------------------------------------------------------------- cycles
    def _canned_cycle(self, axes_words, val):
        """G81 G82 G83 G73 G85 G89 (plan G17, axe Z), retrait G98/G99."""
        if self.plane != 17:
            raise GCodeError("cycles de percage seulement en G17")
        c = self.cycle
        if "R" not in c or "Z" not in c:
            raise GCodeError("cycle : R et Z obligatoires")
        if self.motion in (830, 730) and c.get("Q", 0) <= 0:
            raise GCodeError("G83/G73 : Q (profondeur de passe) obligatoire")
        items = []
        z_init = self.cycle_z0 if self.cycle_z0 is not None else self.mpos[2]
        oz = self.offset[2]
        if self.absolute:
            r_m = c["R"] + oz
            z_m = c["Z"] + oz
        else:                                   # G91 : R depuis Z initial, Z depuis R
            r_m = z_init + c["R"]
            z_m = r_m + c["Z"]
        if z_m > r_m:
            raise GCodeError("cycle : Z au-dessus de R")
        clear = max(z_init, r_m) if not self.retract_r else r_m
        reps = max(1, int(val.get("L", 1)))
        for _ in range(reps):
            # position XY du trou (en G91, chaque repetition decale encore de X/Y)
            xy = list(self.mpos)
            for i in (0, 1):
                if i in axes_words:
                    xy[i] = self._abs_target(i, axes_words[i])
            if self.mpos[2] < r_m:                      # trop bas : on remonte d'abord
                items += self._line([self.mpos[0], self.mpos[1], r_m], True)
            items += self._line([xy[0], xy[1], self.mpos[2]], True)
            items += self._line([xy[0], xy[1], r_m], True)
            m = self.motion
            if m in (810, 820):
                items += self._feed_z(z_m)
                if m == 820 and c.get("P", 0) > 0:
                    items.append({"cmd": "dwell", "s": c["P"]})
                items += self._line([xy[0], xy[1], clear], True)
            elif m in (830, 730):
                q = c["Q"]
                depth = r_m
                back = 0.2                                # degagement avant reprise (mm)
                while depth > z_m + 1e-9:
                    nxt = max(z_m, depth - q)
                    if depth < r_m - 1e-9:
                        # reprise rapide juste au-dessus du fond precedent
                        items += self._line([xy[0], xy[1], depth + back], True)
                    items += self._feed_z(nxt)
                    depth = nxt
                    if depth > z_m + 1e-9:
                        if m == 830:
                            items += self._line([xy[0], xy[1], r_m], True)      # sortie complete
                        else:
                            items += self._line([xy[0], xy[1], depth + back], True)  # brise-copeau
                items += self._line([xy[0], xy[1], clear], True)
            elif m in (850, 890):
                items += self._feed_z(z_m)
                if m == 890 and c.get("P", 0) > 0:
                    items.append({"cmd": "dwell", "s": c["P"]})
                items += self._feed_z(r_m)
                if clear > r_m:
                    items += self._line([xy[0], xy[1], clear], True)
        return items

    def _feed_z(self, z):
        return self._line([self.mpos[0], self.mpos[1], z], False)

    # ---------------------------------------------------------------- $G, $#
    def parse_query(self, line):
        s = self.clean(line).upper()
        if s in ("$I",):
            return f"[VER:{GRBL_VERSION}:XHC MKX bridge]\n[OPT:VNM,15,128]"
        if s == "$$":
            return "\n".join(fmt_setting(k, v) for k, v in sorted(GRBL_SETTINGS.items()))
        if s.startswith("$#"):
            f = lambda v: ",".join(f"{c:.3f}" for c in v)
            out = [f"[G{53 + n}:{f(w)}]" for n, w in sorted(self.wcs.items())]
            out += [f"[G28:{f(self.g28)}]", f"[G30:{f(self.g30)}]", f"[G92:{f(self.g92)}]",
                    f"[TLO:{self.tlo:.3f}]", f"[PRB:{f(self.prb)}:{1 if self.prb_ok else 0}]"]
            return "\n".join(out)
        if s == "$G":
            mo = {0: "G0", 10: "G1", 20: "G2", 30: "G3", 382: "G38.2", 383: "G38.3",
                  384: "G38.4", 385: "G38.5", 800: "G80", 730: "G73", 810: "G81", 820: "G82",
                  830: "G83", 850: "G85", 890: "G89"}.get(self.motion, "G0")
            sp = ("M3" if self.spindle_dir == 3 else "M4") if self.spindle_on else "M5"
            cool = " ".join(x for x, on in (("M7", self.mist), ("M8", self.flood)) if on) or "M9"
            return (f"[GC:{mo} G{53 + self.cur_wcs} G{self.plane} "
                    f"{'G20' if self.units != 1.0 else 'G21'} {'G90' if self.absolute else 'G91'} "
                    f"{'G93' if self.inverse_time else 'G94'} {sp} {cool} T{self.tool} "
                    f"F{self.feed * 60 / self.units:.0f} S{self.spindle_s:.0f}]")
        return None


# =============================================================================
# 4. PLANIFICATEUR : vitesses de passage + decoupage en blocs de 4 ms
# =============================================================================
class Planner:
    """File de segments avec anticipation (look-ahead), puis blocs de 4 ms.

    Avant : chaque segment etait planifie seul, depart a 0 et arrivee a 0.
    La machine s'arretait donc a chaque ligne de G-code et a chaque petit
    segment d'arc : avance par a-coups.

    Maintenant :
      - les segments sont stockes bruts et planifies seulement au moment de
        les emettre, en connaissant ceux qui suivent ;
      - vitesse de jonction entre deux segments a la maniere de grbl
        (deviation de jonction $11), bornee par les vitesses des deux segments ;
      - passe arriere sur la file : la sortie d'un segment ne depasse jamais la
        vitesse qui permet encore de s'arreter a la fin de ce qui est connu ;
      - l'entree d'un segment = la vitesse reellement atteinte en fin du precedent.
    """

    LOOKAHEAD_SEGS = 200              # segments examines par la passe arriere

    def __init__(self, card):
        self.card = card
        self.pending = []             # segments bruts en attente
        self.run = None               # segment en cours d'emission
        self.v_last = 0.0             # vitesse atteinte en fin du dernier segment emis
        self.carry = 0.0              # distance deja faite dans le segment suivant
        self.lock = threading.RLock()
        self.emitted = [0.0] * 6      # position en pas deja envoyee a la carte
        self.action_ready = None      # rappel : la carte a-t-elle fini ses blocs ?
        self.gate = None              # rappel : le segment de tete peut-il partir ?
        self.state = "Idle"
        self.paused = False
        # pause d'avance (feed hold) : on decelere sur le trajet, sans rien perdre
        self.hold = False             # pause demandee
        self.held = False             # machine arretee en pause
        self.hold_until = 0.0         # tempo G4 / P de cycle
        self.v_cur = 0.0              # vitesse du dernier bloc emis
        self.last_pt = None           # dernier point emis (mm machine)
        # surcharges (overrides) en temps reel
        self.feed_ov = 1.0
        self.rapid_ov = 1.0

    class _Run:
        __slots__ = ("pts", "vels", "i", "line", "seg")
        def __init__(self, pts, vels, line, seg):
            self.pts = pts
            self.vels = vels
            self.i = 0
            self.line = line
            self.seg = seg
        def done(self):
            return self.i >= len(self.pts)

    # compatibilite avec le reste du code (len(planner.queue))
    @property
    def queue(self):
        return self.pending + ([self.run] if self.run is not None and not self.run.done() else [])

    @staticmethod
    def _accel():
        return min(MACHINE[a][2] for a in AXES)

    def _vm(self, seg):
        """Vitesse max effective : programmee x surcharge, bornee par les axes."""
        ov = self.rapid_ov if seg.get("type") == "rapid" else self.feed_ov
        return min(seg["vprog"] * ov, seg["vaxis"])

    @staticmethod
    def _prepare(seg):
        """Calcule longueur, direction unitaire et vitesse max d'un segment brut."""
        p0, p1 = seg["start"], seg["end"]
        d = [p1[i] - p0[i] for i in range(3)]
        length = math.sqrt(sum(c * c for c in d))
        if length < 1e-9:
            return None
        vaxis = 1e9
        for i, a_name in enumerate(AXES):
            if abs(d[i]) > 1e-12:
                vaxis = min(vaxis, MACHINE[a_name][1] * length / abs(d[i]))
        seg = dict(seg)
        seg["len"] = length
        seg["u"] = [c / length for c in d]
        seg["vprog"] = seg["vmax"]
        seg["vaxis"] = vaxis
        seg["vmax"] = min(seg["vmax"], vaxis)
        return seg

    def _junction(self, s1, s2):
        """Vitesse max au passage s1 -> s2 (deviation de jonction de grbl)."""
        cos_t = -sum(s1["u"][i] * s2["u"][i] for i in range(3))   # angle interieur
        vmax = min(self._vm(s1), self._vm(s2))
        if cos_t < -0.999999:            # tout droit
            return vmax
        if cos_t > 0.999999:             # demi-tour
            return 0.0
        sin_half = math.sqrt(0.5 * (1.0 - cos_t))
        dev = float(GRBL_SETTINGS.get(11, 0.01)) or 0.01   # $11 deviation de jonction
        v2 = self._accel() * dev * sin_half / (1.0 - sin_half)
        return min(vmax, math.sqrt(max(0.0, v2)))

    def _exit_speed_of_head(self):
        """Vitesse de sortie autorisee pour pending[0] (passe arriere)."""
        a = self._accel()
        segs = []
        for x in self.pending[:self.LOOKAHEAD_SEGS]:
            if "action" in x:            # arret obligatoire avant une action
                break
            segs.append(x)
        if len(segs) < 2:
            return 0.0
        # on part de l'arret a la fin du dernier segment connu et on remonte
        v_next_entry_max = 0.0
        for k in range(len(segs) - 1, 0, -1):
            s = segs[k]
            # vitesse max a l'entree de s pour pouvoir sortir a <= v_next_entry_max
            v_in = math.sqrt(v_next_entry_max ** 2 + 2 * a * s["len"])
            v_in = min(v_in, self._vm(s), self._junction(segs[k - 1], s))
            v_next_entry_max = v_in
        return v_next_entry_max

    def _plan_points(self, seg, v_entry, v_exit, start=0.0):
        """Points tous les 4 ms ; rend (points, vitesse reelle de sortie, report).

        Continuite entre segments : avant, chaque segment se terminait par un
        bloc incomplet (on s'arretait pile au bout). Sur des arcs decoupes en
        petits segments, la vitesse alternait 20 / 10 mm/s toutes les 4 ms ->
        vibration a 125 Hz, bruit dans les moteurs. Maintenant, quand on
        enchaine sans s'arreter, le bloc qui deborde se termine DANS le segment
        suivant : 'report' = distance deja parcourue dans le suivant."""
        p0, p1 = seg["start"], seg["end"]
        length = seg["len"]
        u = seg["u"]
        a = self._accel()
        vm = self._vm(seg)
        # entree : on ne peut pas sauter de vitesse ; si elle depasse la nouvelle
        # vitesse max (surcharge baissee), on decelere des le debut
        v_exit = min(v_exit, vm, math.sqrt(v_entry * v_entry + 2 * a * length))
        vp = min(vm, math.sqrt(max(0.0, (2 * a * length + v_entry ** 2 + v_exit ** 2) / 2)))
        if start >= length - 1e-9:
            # segment entierement couvert par le bloc precedent
            return [], [], v_entry, start - length
        pts = []
        vels = []
        pos = start
        v = v_entry
        if start > 0:
            pts.append([p0[i] + u[i] * pos for i in range(3)])
            vels.append(v)
        v_min = a * PERIOD_S * 0.5
        carry_ok = v_exit > 1e-6          # on enchaine sans arret sur le suivant
        overflow = 0.0
        while pos < length - 1e-9 and len(pts) < 2_000_000:
            remain = length - pos
            v_dec = math.sqrt(max(0.0, v_exit * v_exit + 2 * a * remain))
            v_up = v + a * PERIOD_S
            v_next = max(v_min, min(max(vp, v - a * PERIOD_S), v_up, v_dec))
            ds = (v + v_next) / 2 * PERIOD_S
            if ds <= 0:
                ds = v_min * PERIOD_S
            if ds >= remain:
                if carry_ok:
                    overflow = ds - remain
                    v = v_next
                    break
                ds = remain
            pos += ds
            v = v_next
            pts.append([p0[i] + u[i] * pos for i in range(3)])
            vels.append(v)
        if not carry_ok and pts:
            pts[-1] = list(p1)
            vels[-1] = 0.0
        return pts, vels, (min(v, v_exit) if carry_ok else 0.0), overflow

    def _plan_decel(self, seg, v, start):
        """Pause d'avance : deceleration maximale le long du trajet.
        Rend (points, vitesses, v_fin, report, arret) ; arret = position d'arret
        dans le segment, ou None si on deborde encore sur le suivant."""
        p0 = seg["start"]
        length = seg["len"]
        u = seg["u"]
        a = self._accel()
        pts, vels = [], []
        if start >= length - 1e-9:
            return pts, vels, v, start - length, None
        pos = start
        if start > 0:
            pts.append([p0[i] + u[i] * pos for i in range(3)])
            vels.append(v)
        while True:
            v_next = max(0.0, v - a * PERIOD_S)
            ds = (v + v_next) / 2 * PERIOD_S
            if ds <= 1e-12:
                return pts, vels, 0.0, 0.0, pos
            if pos + ds >= length - 1e-9:
                if v_next > 0:
                    return pts, vels, v_next, pos + ds - length, None
                pts.append(list(seg["end"]))
                vels.append(0.0)
                return pts, vels, 0.0, 0.0, length
            pos += ds
            v = v_next
            pts.append([p0[i] + u[i] * pos for i in range(3)])
            vels.append(v)
            if v <= 0:
                return pts, vels, 0.0, 0.0, pos

    def _sub(self, seg, a_pt, b_pt):
        """Morceau de segment entre deux points (garde type et vitesse programmee)."""
        piece = {"type": seg.get("type"), "start": list(a_pt), "end": list(b_pt),
                 "vmax": seg["vprog"], "line": seg.get("line", 0)}
        for k in ("probe",):
            if k in seg:
                piece[k] = seg[k]
        return self._prepare(piece)

    def _split_current(self):
        """Remet la fin du segment en cours en tete de file (pour pause d'avance
        ou surcharge) ; on repartira du dernier point emis a la vitesse actuelle."""
        run = self.run
        if run is None or run.done() or self.last_pt is None:
            return False
        seg = run.seg
        head = []
        if run.i == 0:
            # rien emis de ce segment : le dernier point est encore dans le precedent
            p = self._sub(seg, self.last_pt, seg["start"])
            if p is not None:
                head.append(p)
            head.append(seg)
        else:
            p = self._sub(seg, self.last_pt, seg["end"])
            if p is not None:
                head.append(p)
        self.pending[0:0] = head
        self.run = None
        self.v_last = self.v_cur
        self.carry = 0.0
        return True

    def request_hold(self):
        with self.lock:
            if self.hold:
                return
            self.hold = True
            self.held = False
            if not self._split_current():
                if self.v_cur <= 1e-6:
                    self.held = True

    def resume(self):
        with self.lock:
            self.hold = False
            self.held = False
            self.v_last = 0.0
            self.carry = 0.0

    def set_overrides(self, feed=None, rapid=None):
        with self.lock:
            if feed is not None:
                self.feed_ov = feed
            if rapid is not None:
                self.rapid_ov = rapid
            if not self.hold:
                self._split_current()      # effet immediat sur le segment en cours

    def _start_next(self):
        """Planifie le segment en tete de file. Appele sous self.lock."""
        if self.hold:
            return self._start_next_hold()
        if time.time() < self.hold_until:
            return False
        while self.pending:
            seg = self.pending[0]
            if self.gate is not None and not self.gate(seg):
                self.run = None
                return False
            if "action" in seg:
                # on attend que la carte ait fini les blocs precedents
                if self.action_ready is None or not self.action_ready():
                    self.run = None
                    self.v_last = 0.0
                    self.carry = 0.0
                    return False
                self.pending.pop(0)
                try:
                    seg["action"]()
                except Exception as e:
                    print("[planner] action :", e)
                if self.hold or time.time() < self.hold_until:
                    return False           # pause (M0...) ou tempo demandee par l'action
                continue
            v_exit = self._exit_speed_of_head()
            v_entry = self.v_last
            pts, vels, v_real, overflow = self._plan_points(seg, v_entry, v_exit, self.carry)
            self.pending.pop(0)
            self.v_last = v_real
            self.carry = overflow if self.pending else 0.0
            if pts:
                self.run = self._Run(pts, vels, seg.get("line", 0), seg)
                return True
        self.run = None
        self.v_last = 0.0
        self.carry = 0.0
        return False

    def _start_next_hold(self):
        """Pause d'avance : on continue a decelerer le long de la file, puis
        on garde tout ce qui reste pour la reprise."""
        if self.held:
            return False
        while self.pending and "action" not in self.pending[0]:
            seg = self.pending.pop(0)
            pts, vels, v, ov, stop = self._plan_decel(seg, self.v_last, self.carry)
            if stop is not None:
                if stop < seg["len"] - 1e-6:
                    p0, u = seg["start"], seg["u"]
                    stop_pt = [p0[i] + u[i] * stop for i in range(3)]
                    rest = self._sub(seg, stop_pt, seg["end"])
                    if rest is not None:
                        self.pending.insert(0, rest)
                self.held = True
                self.v_last = 0.0
                self.carry = 0.0
            else:
                self.v_last = v
                self.carry = ov
            if pts:
                self.run = self._Run(pts, vels, seg.get("line", 0), seg)
                return True
            if self.held:
                return False
        self.held = True
        self.v_last = 0.0
        self.carry = 0.0
        return False

    def _next_block(self):
        with self.lock:
            if self.run is None or self.run.done():
                if not self._start_next():
                    if self.run is None or self.run.done():
                        self.v_cur = 0.0 if self.held or not self.pending else self.v_cur
                    return None
            run = self.run
            target = run.pts[run.i]
            self.v_cur = run.vels[run.i]
            self.last_pt = target
            run.i += 1
            line = run.line
        spu = [MACHINE[a][0] for a in AXES] + [0.0, 0.0, 0.0]
        deltas = []
        for ax in range(6):
            want = target[ax] * spu[ax] if ax < 3 else 0.0
            diff = want - self.emitted[ax]
            d = max(-32767, min(32767, int(round(diff))))
            self.emitted[ax] += d
            deltas.append(d)
        if all(d == 0 for d in deltas):
            return None
        return (line, deltas)

    def push_action(self, act):
        """Action (broche...) executee quand tous les mouvements precedents sont finis."""
        with self.lock:
            self.pending.append(act)

    def push(self, segments, line_no):
        prepared = []
        for seg in segments:
            p = self._prepare(seg)
            if p is not None:
                p["line"] = line_no
                prepared.append(p)
        with self.lock:
            self.pending.extend(prepared)

    def empty(self):
        with self.lock:
            return not self.pending and (self.run is None or self.run.done())

    def clear(self):
        with self.lock:
            self.pending.clear()
            self.run = None
            self.v_last = 0.0
            self.carry = 0.0
            self.v_cur = 0.0
            self.hold = False
            self.held = False
            self.hold_until = 0.0


# =============================================================================
# 5. TRANSPORT ETHERNET : socket TCP  (avec compteurs de debit)
# =============================================================================
class EthernetTransport:
    """Socket TCP cote passerelle.

    mode 'server' : ecoute sur (bind, port), accepte un client a la fois.
    mode 'client' : se connecte a (host, port), boucle de reconnexion.
    """

    def __init__(self, mode="server", bind="0.0.0.0", host="127.0.0.1",
                 port=DEFAULT_TCP_PORT, backlog=2, reconnect_delay=RECONNECT_DELAY_S):
        self.mode = mode
        self.bind = bind
        self.host = host
        self.port = port
        self.backlog = backlog
        self.reconnect_delay = reconnect_delay
        self.sock = None
        self.conn = None
        self.srv = None
        self.connected = False
        self.peer = None
        self._lock = threading.Lock()
        self._rx = b""
        self.rx_bytes = 0
        self.tx_bytes = 0
        self._win_t = time.time()
        self._win_rx = 0
        self._win_tx = 0
        self.rx_rate = 0.0
        self.tx_rate = 0.0
        self.log = print              # remplace par le journal de la passerelle

    def open_server(self):
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind((self.bind, self.port))
        self.srv.listen(self.backlog)
        self.srv.settimeout(0.2)

    def open(self):
        if self.mode == "server":
            self.open_server()
        else:
            self.try_connect()

    def try_connect(self):
        try:
            s = socket.create_connection((self.host, self.port), timeout=2.0)
        except OSError as e:
            self.log(f"[tcp] connexion a {self.host}:{self.port} impossible : {e}")
            return False
        self.connect_socket(s)
        return True

    def connect_socket(self, s):
        with self._lock:
            self.conn = s
            self.conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.conn.setblocking(False)
            self.connected = True
            self._rx = b""
        try:
            self.peer = s.getpeername()
            self.log(f"[tcp] client connecte : {self.peer[0]}:{self.peer[1]}")
        except OSError:
            self.peer = None

    def accept_if_pending(self):
        if self.mode != "server" or self.connected:
            return
        try:
            c, addr = self.srv.accept()
        except (socket.timeout, BlockingIOError):
            return
        except OSError:
            return
        self.connect_socket(c)

    def disconnect(self):
        with self._lock:
            if self.conn is not None:
                try:
                    self.conn.close()
                except OSError:
                    pass
            self.conn = None
            self.connected = False
            self.peer = None
            self._rx = b""

    def in_waiting(self):
        if not self.connected:
            return 0
        try:
            data = self.conn.recv(4096)
        except BlockingIOError:
            return 0
        except (ConnectionResetError, OSError):
            self.log("[tcp] deconnexion du client")
            self.disconnect()
            return 0
        if not data:
            self.log("[tcp] client parti")
            self.disconnect()
            return 0
        self._rx += data
        self.rx_bytes += len(data)
        self._win_rx += len(data)
        return len(self._rx)

    def read(self, n=1):
        if not self._rx:
            return b""
        out = self._rx[:n]
        self._rx = self._rx[n:]
        return out

    def write(self, data: bytes):
        if not self.connected:
            return 0
        try:
            self.conn.sendall(data)
            self.tx_bytes += len(data)
            self._win_tx += len(data)
            return len(data)
        except (BrokenPipeError, ConnectionResetError, OSError) as e:
            self.log(f"[tcp] erreur ecriture : {e}")
            self.disconnect()
            return 0

    def tick_rates(self, window_s=0.5):
        now = time.time()
        dt = now - self._win_t
        if dt >= window_s:
            self.rx_rate = self._win_rx / dt
            self.tx_rate = self._win_tx / dt
            self._win_t = now
            self._win_rx = 0
            self._win_tx = 0

    def stats(self):
        return {
            "connected": self.connected,
            "peer": self.peer,
            "rx_bytes": self.rx_bytes,
            "tx_bytes": self.tx_bytes,
            "rx_rate": self.rx_rate,
            "tx_rate": self.tx_rate,
        }

    def close(self):
        self.disconnect()
        if self.srv is not None:
            try:
                self.srv.close()
            except OSError:
                pass
            self.srv = None


# =============================================================================
# 6. PASSERELLE grbl
# =============================================================================
class GrblBridge:
    def __init__(self, transport, card):
        self.ser = transport
        self.card = card
        self.interp = Interpreter()
        self.planner = Planner(card)
        self.state = "Idle"
        self.running = True
        self.estop_flag = False
        self.paused = False
        self.buf_rx = b""
        self._last_conn = False
        self.lock = threading.RLock()     # GUI + boucle principale
        self.jog_queue = []               # jogs en attente : (delta_mm[3], feed mm/min)
        self.jog_ctx = None               # jog en cours
        self.traj_open = False            # blocs envoyes sans 0x03 final
        self.lines_in = 0
        self.lines_out = 0
        self.blocks_out = 0
        self.t_start = time.time()
        # journal partage avec la GUI (thread-safe)
        self.log_queue = queue.Queue()
        self.trace = True                 # trace des commandes recues dans le journal
        self.keep_position = True         # le reset general conserve la position
        self.card_error = None            # derniere erreur HID non resolue
        self.homed = False                # origine machine faite ($H) ?
        self.soft_limits_wanted = bool(GRBL_SETTINGS.get(20, 1))   # $20 : limites apres $H
        self.check_mode = False           # $C
        self.console = True               # copie du journal en console (coupee avec la GUI)
        self.underruns = 0
        self._t_underrun_log = 0.0
        self._last_ack = None
        self._t_ack = 0.0
        self._t_zero = None
        self._zero_counted = False
        # diagnostic des a-coups
        self.diag = True
        self._diag_t = time.time()
        self._diag_loop_max = 0.0
        self._diag_buf_min = None
        self._diag_buf_sum = 0
        self._diag_buf_n = 0
        self._diag_blocks0 = 0
        self._diag_under0 = 0
        # commandes de la fenetre, executees par la boucle principale (pas d'acces
        # USB depuis le fil de la fenetre : plus de blocage ni de melange de trames)
        self._gui_q = queue.Queue()
        # broche / arrosage / surcharges
        self.sp_on = False
        self.sp_dir = 3
        self.sp_rpm = 0.0
        self.sov = 1.0                    # surcharge broche
        self.sp_stopped_in_hold = False   # 0x9E : broche coupee pendant la pause
        self.mist = False
        self.flood = False
        # commandes synchrones (palpage) : pas de "ok" ni de nouvelle ligne avant la fin
        self.pending_ok = False
        self.deferred = []
        self.probe_ctx = None
        self.learn_ctx = None
        self.planner.gate = lambda seg: self.probe_ctx is None or bool(seg.get("probe"))
        # suivi d'immobilite et controle de position en fin de mouvement
        self._mv_pos = None
        self._mv_t = time.time()
        self._pos_checked = True
        self.pos_errors = 0
        self._t_wait = None
        self.planner.action_ready = self._motion_done
        self._reset_req = threading.Event()
        self.ser.log = self.log

    LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "passerelle_journal.txt")

    def _log_file(self, msg):
        try:
            if getattr(self, "_lf", None) is None:
                self._lf = open(self.LOG_FILE, "w", encoding="utf-8", buffering=1)
            self._lf.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
        except OSError:
            pass

    def log(self, msg):
        self._log_file(msg)
        # print dans la console Windows est lent (plusieurs ms) : avec la GUI
        # on ne l'utilise pas, sinon la boucle prend du retard -> a-coups
        if self.console:
            print(msg)
        else:
            self.log_queue.put(msg)

    def send(self, text):
        if text is None:
            return
        if not text.endswith("\n"):
            text += "\n"
        if self.trace and text.startswith(("error", "ALARM", "[MSG", "Grbl")):
            self.log("> " + text.rstrip())
        try:
            self.ser.write(text.encode("ascii", "replace"))
            self.lines_out += 1
        except Exception as e:
            self.log(f"[tcp] erreur ecriture : {e}")

    def banner(self):
        self.send(f"Grbl {GRBL_VERSION} ['$' for help]")
        self.send("[MSG:XHC MKX bridge ready]")

    def card_mpos(self):
        pos = self.card.status()["pos"]
        return [pos[i] / MACHINE[AXES[i]][0] for i in range(3)]

    def _sync_from_card(self):
        """Recale interpreteur et planificateur sur la position reelle de la carte."""
        pos = self.card.status()["pos"]
        with self.planner.lock:
            for i in range(3):
                self.planner.emitted[i] = float(pos[i])
        mm = [pos[i] / MACHINE[AXES[i]][0] for i in range(3)]
        self.interp.mpos = list(mm)
        self.interp._refresh_pos()
        self._pos_checked = True

    def _set_positions(self, mm):
        """Fixe la position machine (mm) cote interpreteur et planificateur."""
        self.interp.mpos = list(mm)
        self.interp._refresh_pos()
        with self.planner.lock:
            self.planner.emitted = [mm[i] * MACHINE[AXES[i]][0] for i in range(3)] + [0.0] * 3
        self._pos_checked = True
        self._t_wait = None

    def _reset_positions_zero(self):
        self._set_positions([0.0, 0.0, 0.0])

    def apply_soft_limits(self):
        """Limites logicielles : seulement apres un $H (origine machine connue)."""
        on = self.homed and self.soft_limits_wanted
        self.card.set_soft_limits(on)
        return on

    def _clear_sync(self):
        """Abandonne palpage / lignes differees (reset, arret d'urgence)."""
        self.probe_ctx = None
        self.pending_ok = False
        self.deferred.clear()
        self.sp_stopped_in_hold = False

    def _reinit_card(self, keep=None):
        """Reset + reconfiguration de la carte en GARDANT la position machine.
        (avant : $X et Ctrl-X remettaient la position a 0 -> origines faussees)"""
        if keep is None:
            st = self.card.status()
            keep = self.card_mpos() if st.get("valid") else list(self.interp.mpos)
        self.planner.clear()
        self._clear_sync()
        self.jog_queue.clear()
        self.jog_ctx = None
        self.traj_open = False
        self.card.estop()
        self.card.configure()              # remet la position carte a 0...
        self.card.set_position_mm(keep)    # ...qu'on restaure aussitot
        self.apply_soft_limits()
        self._set_positions(keep)
        self.estop_flag = False
        self.paused = False
        self.state = "Idle"

    def status_report(self):
        st = self.card.status()
        pos = st["pos"]
        mp = [pos[i] / MACHINE[AXES[i]][0] for i in range(3)] if st.get("valid") else [0.0, 0.0, 0.0]
        fl = st.get("flags", 0)
        if self.estop_flag or (fl & FLAG_ERROR):
            state = "Alarm"
        elif self.check_mode:
            state = "Check"           # grbl : mode verification $C, rien ne bouge
        elif self.jog_ctx is not None or self.jog_queue:
            state = "Jog"
        elif self.paused:
            state = "Hold:0" if (self.planner.held and self._still(0.1)) else "Hold:1"
        elif (fl & FLAG_MOVING or not self.planner.empty() or self.probe_ctx is not None
              or self.traj_open or not self._still(0.15)):
            # Run tant que la carte bouge : elle a jusqu'a ~0,4 s de blocs d'avance
            # (avant : Idle des la fin de l'envoi -> gSender croyait le job fini)
            state = "Run"
        else:
            state = "Idle"
        wco = self.interp.offset
        feed = self.planner.v_cur * 60 if not self._still(0.1) else 0.0
        spd = self.sp_rpm * self.sov if (self.sp_on and not self.sp_stopped_in_hold) else 0.0
        fields = [f"<{state}|MPos:{mp[0]:.3f},{mp[1]:.3f},{mp[2]:.3f}"
                  f"|Bf:15,128|FS:{feed:.0f},{spd:.0f}"
                  f"|WCO:{wco[0]:.3f},{wco[1]:.3f},{wco[2]:.3f}"]
        pn = "P" if self.probe_state() else ""
        if pn:
            fields.append(f"|Pn:{pn}")
        fields.append(f"|Ov:{round(self.planner.feed_ov * 100)},{round(self.planner.rapid_ov * 100)},"
                      f"{round(self.sov * 100)}")
        acc = ""
        if self.sp_on and not self.sp_stopped_in_hold:
            acc += "S" if self.sp_dir == 3 else "C"
        if self.flood:
            acc += "F"
        if self.mist:
            acc += "M"
        if acc:
            fields.append(f"|A:{acc}")
        return "".join(fields) + ">"

    # ------------------------------------------------------------ temps reel
    def handle_realtime(self, b):
        """b : octet temps reel (int)."""
        if b == RT_JOG_CANCEL:
            if self.jog_ctx is not None or self.jog_queue:
                self.log("jog annule (0x85)")
            self.jog_cancel()
            return
        if b >= 0x80:
            self.handle_override(b)
            return
        if b == RT_HOLD:
            self.feed_hold("!")
        elif b == RT_RESUME:
            if self.paused and not self.estop_flag:
                self.planner.resume()
                self.paused = False
                if self.sp_stopped_in_hold:
                    self.sp_stopped_in_hold = False
                    self._apply_spindle()
                self.state = "Run" if not self.planner.empty() else "Idle"
                self.log("reprise (~)")
        elif b == RT_RESET:
            self.log("Reset grbl (Ctrl-X)")
            self.software_reset()
        elif b == RT_STATUS:
            self.send(self.status_report())

    def feed_hold(self, why):
        """Pause d'avance comme grbl : la machine decelere sur son trajet et
        s'arrete ; ~ reprend exactement ou elle s'etait arretee.
        (avant : la file etait videe -> le reste du programme etait perdu)"""
        with self.lock:
            if self.jog_ctx is not None or self.jog_queue:
                # grbl : feed hold pendant un jog = annulation du jog
                self.log(f"jog annule ({why})")
                self.jog_cancel()
                return
        if self.planner.empty() and self._still(0.1):
            return                              # rien en cours
        self.planner.request_hold()
        self.paused = True
        self.state = "Hold"
        self.log(f"pause d'avance ({why})")

    def handle_override(self, b):
        """Surcharges temps reel grbl 0x90-0xA1 ; 0x84 porte de securite."""
        pl = self.planner
        f, r, sp = pl.feed_ov, pl.rapid_ov, self.sov
        clamp = lambda v: max(0.10, min(2.00, round(v, 2)))
        if b == 0x84:
            self.feed_hold("porte de securite")
            return
        if b == 0x90:
            f = 1.0
        elif b == 0x91:
            f = clamp(f + 0.10)
        elif b == 0x92:
            f = clamp(f - 0.10)
        elif b == 0x93:
            f = clamp(f + 0.01)
        elif b == 0x94:
            f = clamp(f - 0.01)
        elif b == 0x95:
            r = 1.0
        elif b == 0x96:
            r = 0.5
        elif b == 0x97:
            r = 0.25
        elif b == 0x99:
            sp = 1.0
        elif b == 0x9A:
            sp = clamp(sp + 0.10)
        elif b == 0x9B:
            sp = clamp(sp - 0.10)
        elif b == 0x9C:
            sp = clamp(sp + 0.01)
        elif b == 0x9D:
            sp = clamp(sp - 0.01)
        elif b == 0x9E:
            if self.paused and self.sp_on:          # arret broche pendant la pause
                self.sp_stopped_in_hold = not self.sp_stopped_in_hold
                self.card.spindle(not self.sp_stopped_in_hold and self.sp_on,
                                  self._spindle_pct())
            return
        elif b == 0xA0:
            self.flood = not self.flood
            self._apply_coolant()
            return
        elif b == 0xA1:
            self.mist = not self.mist
            self._apply_coolant()
            return
        else:
            return
        if (f, r) != (pl.feed_ov, pl.rapid_ov):
            pl.set_overrides(feed=f, rapid=r)
        if sp != self.sov:
            self.sov = sp
            if self.sp_on:
                self._apply_spindle()
        self.log(f"surcharges : avance {round(f * 100)} %, rapide {round(r * 100)} %, "
                 f"broche {round(sp * 100)} %")

    # ------------------------------------------------------------ broche / arrosage
    def _spindle_pct(self):
        smax = float(GRBL_SETTINGS.get(30, 1000)) or 1000.0
        return max(0, min(100, int(round(100 * self.sp_rpm * self.sov / smax))))

    def _apply_spindle(self):
        on = self.sp_on and not self.sp_stopped_in_hold
        self.card.spindle(on, self._spindle_pct() if on else 0)

    def _set_spindle(self, on, d, rpm):
        if on and d == 4 and not getattr(self, "_warned_m4", False):
            self._warned_m4 = True
            self.log("M4 : pas de sortie de sens de rotation connue, broche en sens normal")
        self.sp_on, self.sp_dir, self.sp_rpm = on, d, rpm
        self._apply_spindle()
        self.log(f"broche {'ON' if on else 'OFF'}"
                 + (f" S{rpm:.0f} ({self._spindle_pct()} %)" if on else ""))

    def _apply_coolant(self):
        changed = False
        for name, on in (("flood_bit", self.flood), ("mist_bit", self.mist)):
            bit = CFG.get(name)
            if bit is None:
                continue
            level = (not on) if CFG.get("out_active_low", True) else on
            mask = 1 << int(bit)
            new = (self.card.outputs | mask) if level else (self.card.outputs & ~mask)
            if new != self.card.outputs:
                self.card.outputs = new
                changed = True
        if changed:
            self.card.cmd(CMD_OUTPUTS, [0, self.card.outputs, 0])
        self.log(f"arrosage : M8 {'ON' if self.flood else 'OFF'}, M7 {'ON' if self.mist else 'OFF'}"
                 + ("" if CFG.get("flood_bit") is not None or CFG.get("mist_bit") is not None
                    else " (aucune sortie configuree)"))

    def _set_coolant(self, mist, flood):
        self.mist, self.flood = mist, flood
        self._apply_coolant()

    # ------------------------------------------------------------ sonde
    def probe_state(self):
        """True si la sonde touche, False sinon, None si inconnue."""
        bit = CFG.get("probe_bit")
        if bit is None:
            return None
        inp = self.card.status().get("inputs")
        if inp is None:
            return None
        return ((inp >> int(bit)) & 1) == int(CFG.get("probe_active", 1))

    def _release_sync(self, *lines):
        for l in lines:
            self.send(l)
        self.pending_ok = False

    def _probe_start(self, item):
        mode = item["mode"]
        state = self.probe_state()
        name = f"G{mode / 10:g}"
        if state is None:
            self.log(f"{name} : sonde non configuree ou entrees non lues -> "
                     "bouton 'Apprendre la sonde' dans la fenetre")
            self._release_sync("[MSG:Sonde non configuree (fenetre de la passerelle)]", "error:20")
            return
        want_contact = mode in (382, 383)
        if state == want_contact:
            # sonde deja dans l'etat cherche : comme grbl, alarme 4
            self.estop_flag = True
            self.state = "Alarm"
            self.log(f"{name} : sonde deja {'en contact' if state else 'hors contact'} -> ALARM:4")
            self._release_sync("ALARM:4", "ok")
            return
        spu = [MACHINE[a][0] for a in AXES]
        start = [self.planner.emitted[i] / spu[i] for i in range(3)]
        seg = self.planner._prepare({"type": "feed", "start": start, "end": item["end"],
                                     "vmax": item["feed"], "probe": True, "line": 0})
        if seg is None:
            self._release_sync("ok")
            return
        self.planner.pending.insert(0, seg)
        self.probe_ctx = {"mode": mode, "want": want_contact, "hit": None, "t0": time.time()}
        self.log(f"{name} vers X{item['end'][0]:.3f} Y{item['end'][1]:.3f} Z{item['end'][2]:.3f} "
                 f"(machine) a {item['feed'] * 60:.0f} mm/min")

    def _probe_service(self):
        ctx = self.probe_ctx
        if ctx is None:
            return
        pl = self.planner
        if ctx["hit"] is None and self.probe_state() == ctx["want"]:
            ctx["hit"] = self.card_mpos()
            with pl.lock:                      # on abandonne le reste du segment de palpage
                if pl.run is not None and pl.run.seg.get("probe"):
                    pl.run = None
                pl.pending = [x for x in pl.pending if not x.get("probe")]
                pl.v_last = 0.0
                pl.carry = 0.0
        with pl.lock:
            probe_left = (pl.run is not None and not pl.run.done() and pl.run.seg.get("probe")) \
                or any(x.get("probe") for x in pl.pending)
        if probe_left:
            return
        if not (self._at_emitted() and self._still(0.08)) and not self._still(1.0):
            return
        # fin du palpage (contact ou course finie) : la machine est arretee
        self.probe_ctx = None
        self._sync_from_card()
        ok = ctx["hit"] is not None
        prb = ctx["hit"] if ok else self.card_mpos()
        self.interp.prb, self.interp.prb_ok = list(prb), ok
        msg = f"[PRB:{prb[0]:.3f},{prb[1]:.3f},{prb[2]:.3f}:{1 if ok else 0}]"
        self.log(f"palpage {'OK' if ok else 'SANS CONTACT'} : {msg}")
        if not ok and ctx["mode"] in (382, 384):
            self.estop_flag = True
            self.state = "Alarm"
            self._release_sync("ALARM:5", msg, "ok")
        else:
            self._release_sync(msg, "ok")

    def _learn_service(self):
        ctx = self.learn_ctx
        if ctx is None:
            return
        inp = self.card.status().get("inputs")
        if inp is None:
            if time.time() - ctx["t0"] > 3:
                self.log("apprentissage sonde : la carte ne remonte pas ses entrees")
                self.learn_ctx = None
            return
        if ctx["base"] is None:
            ctx["base"] = inp
            return
        diff = inp ^ ctx["base"]
        if diff:
            bit = (diff & -diff).bit_length() - 1
            CFG["probe_bit"] = bit
            CFG["probe_active"] = (inp >> bit) & 1
            save_cfg()
            self.log(f"sonde apprise : entree bit {bit}, contact = {CFG['probe_active']}")
            self.learn_ctx = None
        elif time.time() - ctx["t0"] > 20:
            self.log("apprentissage sonde : aucun changement d'entree en 20 s")
            self.learn_ctx = None

    def set_check_mode(self, on, why=""):
        if self.check_mode == on:
            return
        self.check_mode = on
        if not on:
            self._sync_from_card()
        self.log(("*** MODE VERIFICATION ($C) ACTIF : le programme est lu, la machine NE BOUGE PAS"
                  if on else "mode verification ($C) coupe") + (f" ({why})" if why else ""))

    def software_reset(self):
        self.set_check_mode(False, "reset")
        self.sp_on = self.mist = self.flood = False
        self.planner.feed_ov = self.planner.rapid_ov = self.sov = 1.0
        with self.lock:
            self._reinit_card()
        self.send("Grbl " + GRBL_VERSION + " ['$' for help]")
        self.send("[MSG:Reset effectue]")

    # ------------------------------------------------------------ jog
    def jog(self, args, reply=True):
        """$J=... : distance finie, relative (G91) ou absolue (G90/G53).
        reply=False : jog lance depuis la fenetre, aucune reponse envoyee a gSender
        (avant : un "ok" parasite partait vers gSender et faussait son comptage)."""
        out = self.send if reply else self._gui_reply
        s = args.upper().replace("$J=", "")
        try:
            words = Interpreter._words(s)
        except GCodeError:
            out("error:2")
            return
        if self.estop_flag:
            out("error:9")           # verrouille par alarme
            return
        if not self.planner.empty() or self.paused:
            out("error:8")           # grbl n'accepte le jog qu'en Idle/Jog
            return
        gs = [int(round(v * 10)) for k, v in words if k == "G"]
        if 910 in gs:
            absolute = False
        elif 900 in gs or 530 in gs:
            absolute = True
        else:
            absolute = self.interp.absolute
        units = 25.4 if 200 in gs else 1.0
        feed = None
        delta = [0.0, 0.0, 0.0]
        has_axis = False
        with self.lock:
            # position de depart = fin du dernier jog en file, sinon position carte
            base = self.card_mpos()
            for d_prev, _ in self.jog_queue:
                base = [base[i] + d_prev[i] for i in range(3)]
            for k, v in words:
                if k in AXES:
                    i = AXES.index(k)
                    if not absolute:
                        delta[i] = v * units
                    elif 530 in gs:                       # G53 : coordonnees machine
                        delta[i] = v * units - base[i]
                    else:                                 # G90 : coordonnees piece
                        delta[i] = v * units + self.interp.offset[i] - base[i]
                    has_axis = True
                elif k == "F":
                    feed = abs(v) * units
            if not has_axis:
                out("error:8")
                return
            if not feed:
                feed = DEFAULT_FEED
            # on borne a la course machine, seulement si l'origine machine est faite :
            # avant $H la position de demarrage (0) ne correspond a rien de physique
            if self.homed and self.soft_limits_wanted:
                for i, a in enumerate(AXES):
                    _, _, _, cmin, cmax = MACHINE[a]
                    tgt = min(cmax, max(cmin, base[i] + delta[i]))
                    if abs(tgt - (base[i] + delta[i])) > 1e-6:
                        out(f"[MSG:Jog {a} borne a la course ({cmin:g}..{cmax:g} mm)]")
                    delta[i] = tgt - base[i]
            if math.sqrt(sum(c * c for c in delta)) > 1e-4:
                self.jog_queue.append((delta, feed))
                self.state = "Jog"
        out("ok")

    def _jog_begin(self, delta, feed_mm_min):
        """Demarre un jog de la file. Appele sous self.lock."""
        L = math.sqrt(sum(c * c for c in delta))
        f = feed_mm_min / 60.0
        moving = [i for i in range(3) if abs(delta[i]) > 1e-6]
        f = min(f, min(MACHINE[AXES[i]][1] * L / abs(delta[i]) for i in moving))
        now = time.time()
        st = self.card.status()
        ctx = {"t0": now, "deadline": now + L / max(f, 0.1) + JOG_TIME_MARGIN_S,
               "t_stop": None, "last_pos": tuple(st["pos"][:3]), "t_moved": now}

        if L <= JOG_PLANNER_MAX_MM:
            # jog court : blocs de 4 ms, distance exacte, arret par vidage
            self._sync_from_card()
            start = list(self.interp.mpos)
            end = [start[i] + delta[i] for i in range(3)]
            self.planner.push([{"type": "feed", "start": start, "end": end, "vmax": f}], 0)
            ctx["kind"] = "plan"
            ctx["target"] = [int(round(end[i] * MACHINE[AXES[i]][0])) for i in range(3)]
        else:
            # jog long : jog materiel (rampe gere par la carte), arret anticipe
            axes = {}
            for i in moving:
                spu, vmax, acc, _, _ = MACHINE[AXES[i]]
                v = max(1, int(f * abs(delta[i]) / L + 0.5))
                sign = 1 if delta[i] > 0 else -1
                axes[i] = {"start": st["pos"][i], "sign": sign,
                           "dist": abs(delta[i]) * spu,
                           "decel": v * v / (2.0 * acc) * spu,
                           "stopped": False}
                self.card.jog_start(i, sign * v)
            ctx["kind"] = "hw"
            ctx["axes"] = axes
        self.jog_ctx = ctx
        self.state = "Jog"
        txt = " ".join(f"{AXES[i]}{delta[i]:+.3f}" for i in moving)
        self.log(f"jog {txt} mm a {f * 60:.0f} mm/min "
                 f"({'blocs' if ctx['kind'] == 'plan' else 'materiel'})")

    def jog_cancel(self):
        """0x85 : arret du jog en cours et vidage de la file."""
        with self.lock:
            self.jog_queue.clear()
            ctx = self.jog_ctx
            if ctx is None:
                if self.state == "Jog":
                    self.state = "Idle"
                return
            if ctx["kind"] == "hw":
                for i, ax in ctx["axes"].items():
                    if not ax["stopped"]:
                        self.card.jog_stop(i)
                        ax["stopped"] = True
            else:
                # blocs non encore envoyes abandonnes ; la carte en a <= ~25 (100 ms)
                self.planner.clear()
                ctx["target"] = None
            if ctx["t_stop"] is None:
                ctx["t_stop"] = time.time()

    def _jog_service(self):
        """Appele a chaque tour de boucle : suit le jog en cours, enchaine la file."""
        with self.lock:
            ctx = self.jog_ctx
            if ctx is None:
                if self.jog_queue and self.planner.empty() and not self.estop_flag:
                    d, feed = self.jog_queue.pop(0)
                    self._jog_begin(d, feed)
                return
            now = time.time()
            st = self.card.status()
            pos = st["pos"]
            p3 = tuple(pos[:3])
            if p3 != ctx["last_pos"]:
                ctx["last_pos"] = p3
                ctx["t_moved"] = now
            still = (now - ctx["t_moved"]) > JOG_STILL_S

            if ctx["kind"] == "hw":
                for i, ax in ctx["axes"].items():
                    if ax["stopped"]:
                        continue
                    done = (pos[i] - ax["start"]) * ax["sign"]
                    if ax["dist"] - done <= ax["decel"] or now > ctx["deadline"]:
                        self.card.jog_stop(i)
                        ax["stopped"] = True
                all_stopped = all(ax["stopped"] for ax in ctx["axes"].values())
                if all_stopped and ctx["t_stop"] is None:
                    ctx["t_stop"] = now
                finished = all_stopped and still
            else:
                if now > ctx["deadline"] and ctx["t_stop"] is None:
                    self.planner.clear()
                    ctx["target"] = None
                    ctx["t_stop"] = now
                if ctx["target"] is not None:
                    finished = self.planner.empty() and list(p3) == ctx["target"]
                else:
                    finished = self.planner.empty() and not self.traj_open and still

            if finished:
                self.jog_ctx = None
                self._sync_from_card()
                mp = self.interp.mpos
                self.log(f"jog termine : X {mp[0]:.3f}  Y {mp[1]:.3f}  Z {mp[2]:.3f}")
                if not self.jog_queue:
                    self.state = "Idle"
                return

            if ctx["t_stop"] is not None and now - ctx["t_stop"] > JOG_STOP_TIMEOUT_S and not still:
                # la carte ne s'arrete pas : arret dur, comme l'arret d'urgence
                self.log("*** JOG : la carte ne s'arrete pas -> reset carte, Alarm ***")
                self.card.estop()
                self.planner.clear()
                self.jog_queue.clear()
                self.jog_ctx = None
                self.traj_open = False
                self.estop_flag = True
                self.paused = True
                self.state = "Alarm"
                self.send("ALARM:3")
                self.send("[MSG:Jog non arrete par la carte : reset, faire $X]")

    # ------------------------------------------------------------ divers
    def _gui_reply(self, text):
        if not text.startswith("ok"):
            self.log("fenetre : " + text)

    def homing(self, reply=True):
        out = self.send if reply else self._gui_reply
        out("[MSG:Homing virtuel : position courante = origine machine]")
        self.card.set_position_mm([0.0, 0.0, 0.0])
        time.sleep(0.2)
        self.homed = True
        on = self.apply_soft_limits()
        self._reset_positions_zero()
        self.log("origine machine faite ($H)" + (", limites logicielles actives" if on else ""))
        out("ok")

    def busy(self):
        return not self.planner.empty() or self.jog_ctx is not None or bool(self.jog_queue)

    def handle_system(self, up):
        """Commandes $ de reglage. Rend True si la commande a ete traitee."""
        up = up.replace(" ", "")
        # ---- $n=valeur : reglage grbl (bouton "Appliquer" de gSender)
        if len(up) > 1 and up[1].isdigit():
            if "=" not in up:
                self._unknown(up)
                return True
            key, val = up[1:].split("=", 1)
            try:
                k = int(key)
                v = float(val)
            except ValueError:
                self.send("error:2")
                return True
            if not 0 <= k <= 255:
                self._unknown(up)
                return True
            if k not in DEFAULT_SETTINGS:
                # reglage inconnu de cette passerelle : accepte et memorise, sans effet,
                # pour ne pas bloquer l'enregistrement des autres reglages dans gSender
                self.log(f"reglage ${k} inconnu : memorise sans effet")
            if self.busy():
                self.send("error:8")          # grbl : reglage refuse en mouvement
                return True
            if v < 0:
                self.send("error:4")
                return True
            if k in (100, 101, 102, 110, 111, 112, 120, 121, 122) and v <= 0:
                self.send("error:4")
                return True
            self.set_setting(k, int(v) if k in INT_SETTINGS else v)
            self.send("ok")
            return True
        # ---- $N : blocs de demarrage (non utilises)
        if up == "$N":
            self.send("$N0=")
            self.send("$N1=")
            self.send("ok")
            return True
        if up.startswith("$N0=") or up.startswith("$N1="):
            self.send("ok")
            return True
        # ---- $C : mode verification (le programme est lu, rien ne bouge)
        if up == "$C":
            if self.busy():
                self.send("error:8")
                return True
            self.set_check_mode(not self.check_mode, "commande $C de gSender")
            self.send("[MSG:Enabled]" if self.check_mode else "[MSG:Disabled]")
            self.send("ok")
            return True
        # ---- $RST : retour aux reglages par defaut
        if up in ("$RST=$", "$RST=*", "$RST=#"):
            if self.busy():
                self.send("error:8")
                return True
            if up in ("$RST=$", "$RST=*"):
                keep = self.card_mpos()
                GRBL_SETTINGS.clear()
                GRBL_SETTINGS.update(DEFAULT_SETTINGS)
                apply_settings_to_machine()
                save_settings()
                self._apply_card_settings(keep)
                self.log("reglages remis par defaut")
            if up in ("$RST=#", "$RST=*"):
                self.interp.wcs = {n: [0.0, 0.0, 0.0] for n in range(1, 7)}
                self.interp.g92 = [0.0, 0.0, 0.0]
                self.interp.save_offsets()
                self.interp._refresh_pos()
                self.log("origines piece effacees")
            self.send("ok")
            return True
        if up == "$SLP" or up.startswith("$I="):
            self.send("ok")
            return True
        return False

    def _unknown(self, cmd):
        """Commande $ non geree : on dit laquelle (console gSender + journal)."""
        self.log(f"commande non geree : {cmd}  -> error:3")
        self.send(f"[MSG:Commande non geree par la passerelle : {cmd}]")
        self.send("error:3")

    def set_setting(self, k, v):
        old = GRBL_SETTINGS.get(k)
        if old is not None and float(old) == float(v):
            return
        keep = self.card_mpos()          # position en mm, avec les anciens pas/mm et sens
        GRBL_SETTINGS[k] = v
        apply_settings_to_machine()
        save_settings()
        self.log(f"reglage {fmt_setting(k, v)} (avant {fmt_setting(k, old) if old is not None else '-'})")
        if k == 20:
            self.soft_limits_wanted = bool(v)
            self.apply_soft_limits()
        elif k in (3, 100, 101, 102, 110, 111, 112, 120, 121, 122, 130, 131, 132):
            self._apply_card_settings(keep)

    def _apply_card_settings(self, keep):
        """Renvoie la configuration a la carte, position machine (mm) conservee."""
        with self.lock:
            self._reinit_card(keep)
        self.send("[MSG:Reglage applique a la carte]")

    def handle_line(self, line):
        s = line.strip()
        if not s:
            self.send("ok")
            return
        self.lines_in += 1
        self._log_file("< " + s)          # toutes les lignes recues, dans le fichier seulement
        if self.trace and (self.planner.empty() or s.startswith("$")) and not self.console:
            self.log_queue.put("< " + s)           # fenetre seulement (fichier deja ecrit)
        up = s.upper()

        if up.startswith("$J="):
            self.jog(up)
            return
        if up == "$H" or up.startswith("$H "):
            self.homing()
            return
        if up in ("$X",):
            with self.lock:
                self.estop_flag = False
                self.paused = False
                self.jog_queue.clear()
                self.jog_ctx = None
                self.traj_open = False
                self._reinit_card()        # position conservee
            self.log("deverrouillage ($X)")
            self.send("ok")
            return
        if up.startswith("$"):
            if self.handle_system(up):
                return
            resp = self.interp.parse_query(s)
            if resp is not None:
                for l in resp.split("\n"):
                    self.send(l)
                self.send("ok")
            else:
                self._unknown(up)
            return

        # (avant : "M3 S12000 ..." etait traite a part et le reste de la ligne
        #  ignore ; "S12000 M3" ne demarrait pas la broche ; M5 arretait la broche
        #  tout de suite, pendant les derniers mouvements)
        if self.estop_flag and not self.check_mode:
            self.send("error:9")               # comme grbl : G-code bloque en alarme
            return
        try:
            items = self.interp.parse_and_plan(s)
        except GCodeError as e:
            self.log(f"G-code refuse : {s}  ({e})")
            self.send(f"[MSG:{e}]")
            self.send("error:20")
            return
        if self.check_mode:
            self.send("ok")
            return
        # chaque element a sa place dans la file : mouvements, broche, arrosage,
        # tempo, pause, palpage... (comme grbl)
        sync = False
        segs = []
        for it in items:
            if "cmd" not in it:
                segs.append(it)
                continue
            if segs:
                self.planner.push(segs, self.lines_in)
                segs = []
            act = self._make_action(it)
            if act is not None:
                self.planner.push_action({"action": act})
            if it["cmd"] == "probe":
                sync = True
        if segs:
            self.planner.push(segs, self.lines_in)
        if items:
            self.state = "Run"
        if sync:
            self.pending_ok = True             # "ok" envoye a la fin du palpage
        else:
            self.send("ok")

    def _make_action(self, it):
        c = it["cmd"]
        if c == "spindle":
            return lambda: self._set_spindle(it["on"], it["dir"], it["rpm"])
        if c == "coolant":
            return lambda: self._set_coolant(it["mist"], it["flood"])
        if c == "dwell":
            def dwell():
                self.planner.hold_until = time.time() + it["s"]
                self.log(f"tempo {it['s']:g} s")
            return dwell
        if c == "pause":
            def pause():
                self.planner.hold = True
                self.planner.held = True
                self.paused = True
                self.state = "Hold"
                self.log(f"pause programme ({it['why']}) : Reprendre (~) pour continuer")
                self.send(f"[MSG:Pause : {it['why']}]")
            return pause
        if c == "end":
            def end():
                self._set_spindle(False, 3, 0.0)
                if self.mist or self.flood:
                    self._set_coolant(False, False)
                self.planner.set_overrides(1.0, 1.0)
                self.sov = 1.0
                self.log("fin de programme (M2/M30)")
                self.send("[MSG:Pgm End]")
            return end
        if c == "probe":
            return lambda: self._probe_start(it)
        if c == "toolchange":
            self.log(f"M6 T{it['tool']} ignore (comme grbl) : changement d'outil gere par gSender")
            return None
        return None

    def feed_card(self):
        jogging = self.jog_ctx is not None
        limit = JOG_LOOKAHEAD if jogging else FLOW_LOW
        chunk = JOG_CHUNK if jogging else FEED_CHUNK
        if self.probe_ctx is not None:
            limit, chunk = PROBE_LOOKAHEAD, 3   # peu d'avance : arret rapide au contact
            jogging = True
        st = self.card.status()
        buf = st.get("buffer", 0)
        # le dernier accuse est plus frais que le rapport d'etat
        if self._last_ack is not None and time.time() - self._t_ack < 0.02:
            buf = self._last_ack.get("buffer", buf)
        # famine : la carte a vide son buffer alors qu'il restait des blocs a envoyer
        now = time.time()
        if not (self.traj_open and buf == 0 and not self.planner.empty()):
            self._t_zero = None
        elif self._t_zero is None:
            self._t_zero = now          # un 0 isole peut apparaitre en marche normale
        elif now - self._t_zero > 0.012 and not self._zero_counted:
            self._zero_counted = True
            self.underruns += 1
            if now - self._t_underrun_log > 2.0:
                self.log(f"! buffer carte vide en plein mouvement ({self.underruns} fois) "
                         "-> a-coups possibles")
                self._t_underrun_log = now
        if self._t_zero is None:
            self._zero_counted = False
        if self.traj_open or jogging:
            self._diag_buf_min = buf if self._diag_buf_min is None else min(self._diag_buf_min, buf)
            self._diag_buf_sum += buf
            self._diag_buf_n += 1
        if buf > limit:
            return
        n = min(chunk, limit + 3 - buf) if jogging else chunk
        blocks = []
        for _ in range(max(3, n)):
            b = self.planner._next_block()
            if b is None:
                if self.planner.empty():
                    break
                continue
            blocks.append(b)
        if blocks:
            self._pos_checked = False
            ack = self.card.send_blocks(blocks)
            if ack is not None:
                self._last_ack = ack
                self._t_ack = time.time()
            self.blocks_out += len(blocks)
            self.traj_open = True
        if (self.planner.empty() or self.planner.held) and self.traj_open:
            self.card.cmd(CMD_END_TRAJ)
            self.traj_open = False
            if self.state == "Run" and self.planner.empty():
                self.state = "Idle"

    # ------------------------------------------------------------ reset general
    def request_full_reset(self):
        """Appele par la GUI : le reset est execute par la boucle principale."""
        self._reset_req.set()

    def full_reset(self):
        """Reset complet sans relancer le programme : arret, reouverture USB,
        reconfiguration de la carte, levee de l'alarme, position conservee."""
        self.log("=== RESET GENERAL ===")
        self.set_check_mode(False, "reset general")
        keep = None
        if self.keep_position and self.card_error is None and self.card.status().get("valid"):
            keep = self.card_mpos()
        with self.lock:
            self.planner.clear()
            self._clear_sync()
            self.jog_queue.clear()
            self.jog_ctx = None
            self.traj_open = False
            self.buf_rx = b""
            try:
                self.card.estop()
            except Exception:
                pass
            try:
                self.card.reopen()
                self.log("carte USB rouverte")
                self.card.configure()
                if keep is not None:
                    self.card.set_position_mm(keep)
                else:
                    self.homed = False
                self.apply_soft_limits()
            except Exception as e:
                self.card_error = str(e)
                self.estop_flag = True
                self.paused = True
                self.state = "Alarm"
                self.log(f"*** reset general echoue : {e}")
                self.log("    carte branchee ? Mach3 ferme ? puis refaire Reset general")
                return
            self.card_error = None
            if keep is not None:
                self._set_positions(keep)
            else:
                self._reset_positions_zero()
            self.estop_flag = False
            self.paused = False
            self.state = "Idle"
        if keep is not None:
            self.log(f"position conservee : X {keep[0]:.3f}  Y {keep[1]:.3f}  Z {keep[2]:.3f}")
        else:
            self.log("position remise a 0 (faire $H si besoin)")
        self.banner()
        self.send("[MSG:Reset general effectue]")
        self.log("=== reset general termine ===")

    # ------------------------------------------------------------ boucle
    def _startup(self):
        try:
            self.card.start_reader()
            self.card.configure()
            self.apply_soft_limits()
            self.log("[grbl] machine configuree. Limites logicielles inactives tant que $H "
                     "(origine machine) n'est pas fait")
        except Exception as e:
            self.card_error = str(e)
            self.estop_flag = True
            self.state = "Alarm"
            self.log(f"*** carte non configuree : {e} -> Reset general")

    def _diag_tick(self, loop_dt):
        """Toutes les 2 s pendant un mouvement : debit USB, buffer carte, famines."""
        self._diag_loop_max = max(self._diag_loop_max, loop_dt)
        now = time.time()
        dt = now - self._diag_t
        if dt < 2.0:
            return
        c = self.card
        moving = self._diag_buf_n > 0
        if self.diag and moving and c.diag_frames:
            fr = c.diag_frames
            blocks = self.blocks_out - self._diag_blocks0
            self.log(
                f"diag : {blocks / dt:.0f} blocs/s envoyes (besoin {1000 / PERIOD_MS:.0f}) | "
                f"trame {1000 * (c.diag_write + c.diag_ack) / fr:.1f} ms moy "
                f"(ecriture {1000 * c.diag_write / fr:.1f} + accuse {1000 * c.diag_ack / fr:.1f}), "
                f"max {1000 * c.diag_max:.0f} ms | buffer carte min {self._diag_buf_min} "
                f"moy {self._diag_buf_sum / self._diag_buf_n:.0f} | boucle max "
                f"{1000 * self._diag_loop_max:.0f} ms | famines {self.underruns - self._diag_under0} | "
                f"accuses 0xCC {c.stat_ack_cc}, illisibles {c.stat_ack_bad}, "
                f"trames perdues {c.stat_frames_lost}")
        c.diag_reset()
        self._diag_t = now
        self._diag_loop_max = 0.0
        self._diag_buf_min = None
        self._diag_buf_sum = 0
        self._diag_buf_n = 0
        self._diag_blocks0 = self.blocks_out
        self._diag_under0 = self.underruns

    def _track_motion(self):
        p3 = tuple(self.card.status()["pos"][:3])
        if p3 != self._mv_pos:
            self._mv_pos = p3
            self._mv_t = time.time()

    def _still(self, dt=0.05):
        return time.time() - self._mv_t > dt

    def _check_position(self):
        """Fin de mouvement : la carte doit etre exactement la ou on l'a envoyee.
        Un ecart = des blocs perdus en route -> on le signale et on se recale
        (les mouvements suivants, en absolu, repartent de la vraie position)."""
        st = self.card.status()
        pos = st["pos"]
        bad = []
        with self.planner.lock:
            for i in range(3):
                want = int(round(self.planner.emitted[i]))
                if pos[i] != want:
                    bad.append((AXES[i], pos[i] - want))
        if bad:
            # diagnostic seulement : on ne recale plus (un recalage pendant que la
            # carte n'avait pas fini aurait fausse toute la suite)
            self.pos_errors += 1
            txt = ", ".join(f"{a} {d:+d} pas ({d / MACHINE[a][0]:+.3f} mm)" for a, d in bad)
            self.log(f"*** ECART de position : {txt} (buffer {st.get('buffer')}, "
                     f"flags 0x{st.get('flags', 0):02X})")
        return not bad

    def _at_emitted(self):
        pos = self.card.status()["pos"]
        with self.planner.lock:
            return all(pos[i] == int(round(self.planner.emitted[i])) for i in range(3))

    def _motion_done(self):
        """Rappel du planificateur avant une action (broche) : tous les blocs
        precedents sont-ils executes ? On regarde la POSITION de la carte (elle
        doit avoir atteint le dernier point envoye), pas son compteur de buffer
        (avant : on attendait buffer = 0, qui ne revient peut-etre jamais
        exactement a 0 -> file bloquee, la machine ne bougeait plus).
        Securite : apres 2 s d'immobilite on passe quand meme (ecart signale)."""
        now = time.time()
        if self.traj_open:
            self.card.cmd(CMD_END_TRAJ)
            self.traj_open = False
        if self._t_wait is None:
            self._t_wait = now
            st = self.card.status()
            self.log(f"broche : attente fin des mouvements (pos carte {st['pos'][:3]}, "
                     f"cible {[int(round(e)) for e in self.planner.emitted[:3]]}, "
                     f"buffer {st.get('buffer')}, flags 0x{st.get('flags', 0):02X})")
        if self._at_emitted() and self._still(0.03):
            ok = True
        elif now - self._t_wait > 2.0:
            # jamais bloquant : au pire 2 s d'attente
            self.log("broche : fin de mouvement non confirmee apres 2 s, on continue")
            ok = True
        else:
            ok = False
        if ok:
            self._t_wait = None
            self._check_position()
            self._pos_checked = True
        return ok

    def _end_of_motion_check(self):
        if self._pos_checked or self.traj_open or self.jog_ctx is not None:
            return
        if not self.planner.empty():
            return
        if not (self._at_emitted() and self._still(0.1)) and not self._still(1.0):
            return
        self._pos_checked = True
        self._check_position()

    def _stall_watch(self):
        """Des mouvements attendent mais la carte ne bouge pas : on ecrit tout."""
        now = time.time()
        if self.planner.empty() or not self._still(2.0):
            return
        if now - getattr(self, "_t_stall_log", 0) < 3.0:
            return
        self._t_stall_log = now
        st = self.card.status()
        head = self.planner.pending[0] if self.planner.pending else None
        kind = "aucun" if head is None else ("action broche" if "action" in head else "segment")
        self.log(
            f"!!! BLOQUE : mouvements en attente mais carte immobile depuis "
            f"{now - self._mv_t:.0f} s | etat {self.state} pause={self.paused} "
            f"alarme={self.estop_flag} erreur_carte={self.card_error} | carte valid={st.get('valid')} "
            f"pos={st['pos'][:3]} buffer={st.get('buffer')} flags=0x{st.get('flags', 0):02X} | "
            f"file={len(self.planner.pending)} tete={kind} run={'oui' if self.planner.run else 'non'} "
            f"traj_open={self.traj_open} blocs_envoyes={self.blocks_out} "
            f"emis={[int(round(e)) for e in self.planner.emitted[:3]]}")

    def _gui_call(self, fn, *args):
        self._gui_q.put((fn, args))

    def _run_gui_cmds(self):
        while True:
            try:
                fn, args = self._gui_q.get_nowait()
            except queue.Empty:
                return
            fn(*args)

    def _loop_once(self):
        self._run_gui_cmds()
        if self.ser.mode == "server":
            self.ser.accept_if_pending()
        elif not self.ser.connected:
            if not self.ser.try_connect():
                time.sleep(self.ser.reconnect_delay)

        if self.ser.connected and not self._last_conn:
            # nouvelle connexion = demarrage propre, comme une grbl qu'on rebranche
            self.set_check_mode(False, "nouvelle connexion")
            self.banner()
            self.send("[MSG:Machine configuree]" if self.homed
                      else "[MSG:Origine machine non faite : limites logicielles inactives]")
        if self._last_conn and not self.ser.connected:
            # client parti en plein jog : on arrete tout de suite
            self.jog_cancel()
        self._last_conn = self.ser.connected

        n = self.ser.in_waiting()
        if n:
            data = self.ser.read(n)
            for byte in data:
                if byte >= 0x80 or byte in (RT_STATUS, RT_HOLD, RT_RESUME, RT_RESET):
                    self.handle_realtime(byte)
                else:
                    self.buf_rx += bytes([byte])
                    if byte == 0x0A:
                        line = self.buf_rx.decode("ascii", "replace").rstrip("\r\n")
                        self.buf_rx = b""
                        if self.pending_ok or self.deferred:
                            self.deferred.append(line)   # attend la fin du palpage
                        else:
                            self.handle_line(line)

        if self.card_error is None:
            self._track_motion()
            self._jog_service()
            if not self.estop_flag:
                self.feed_card()            # continue pendant la pause : deceleration
                self._probe_service()
                self._end_of_motion_check()
            self._learn_service()
            # trame d'entretien : sans elle la carte s'arrete au bout de ~500 ms
            if time.time() - self._t_keep > KEEPALIVE_S:
                self.card.keepalive(KEEPALIVE_S)
                self._t_keep = time.time()
        while self.deferred and not self.pending_ok:
            self.handle_line(self.deferred.pop(0))

        self._stall_watch()
        self.ser.tick_rates()

    def run(self):
        self._startup()
        self._t_keep = time.time()
        while self.running:
            if self._reset_req.is_set():
                self._reset_req.clear()
                self.full_reset()
                self._t_keep = time.time()
            t_loop = time.perf_counter()
            try:
                self._loop_once()
                self._diag_tick(time.perf_counter() - t_loop)
            except Exception as e:
                # avant : toute erreur HID tuait la boucle sans rien dire
                if self.card_error is None:
                    self.log(f"*** ERREUR : {e!r}")
                    self.log("    machine en Alarm -> bouton Reset general")
                self.card_error = str(e)
                self.estop_flag = True
                self.paused = True
                self.state = "Alarm"
                self.jog_ctx = None
                self.jog_queue.clear()
                self.planner.clear()
                time.sleep(0.2)
            time.sleep(0.002)
        self.card.stop()

    # --- points d'entree appeles par la GUI (thread principal) ---

    def gui_hold(self):
        self._gui_call(self.handle_realtime, RT_HOLD)

    def gui_resume(self):
        self._gui_call(self.handle_realtime, RT_RESUME)

    def gui_reset(self):
        self._gui_call(self.software_reset)

    def gui_homing(self):
        self._gui_call(self.homing, False)

    def gui_jog(self, axis_idx, dist_mm, feed_mm_min):
        """Jog d'un pas fixe."""
        axis = AXES[axis_idx]
        cmd = f"$J=G91 G21 {axis}{dist_mm:+.3f} F{feed_mm_min:.0f}"
        self._gui_call(self.jog, cmd, False)

    def gui_jog_cont(self, axis_idx, sign, feed_mm_min):
        """Jog continu tant que le bouton est enfonce (comme gSender)."""
        self._gui_call(self._jog_cont, axis_idx, sign, feed_mm_min)

    def _jog_cont(self, axis_idx, sign, feed_mm_min):
        a = AXES[axis_idx]
        if self.homed and self.soft_limits_wanted:
            _, _, _, cmin, cmax = MACHINE[a]
            cur = self.card_mpos()[axis_idx]
            dist = (cmax - cur) if sign > 0 else (cmin - cur)
            if abs(dist) < 1e-3:
                self.log(f"jog {a} : deja en butee logicielle")
                return
        else:
            dist = 1000.0 * sign
        # >10 mm -> jog materiel : rampe d'acceleration et de deceleration par la carte
        self.jog(f"$J=G91 G21 {a}{dist:+.3f} F{feed_mm_min:.0f}", False)

    def gui_jog_stop(self):
        self._gui_call(self.jog_cancel)

    def gui_spindle(self, on):
        rpm = self.interp.spindle_s or float(GRBL_SETTINGS.get(30, 1000)) / 2
        self._gui_call(self._set_spindle, on, 3, rpm if on else 0.0)

    def gui_soft_limits(self, wanted):
        def f():
            self.set_setting(20, 1 if wanted else 0)   # meme reglage que $20 de gSender
            self.soft_limits_wanted = wanted
            on = self.apply_soft_limits()
            self.log("limites logicielles " + ("actives" if on else "coupees (ou $H non fait)"))
        self._gui_call(f)

    def gui_learn_probe(self):
        def f():
            self.learn_ctx = {"base": None, "t0": time.time()}
            self.log("apprentissage sonde : touche la sonde (ou la plaque) dans les 20 s")
        self._gui_call(f)

    def gui_check_off(self):
        self._gui_call(self.set_check_mode, False, "bouton de la fenetre")

    def gui_full_reset(self):
        self.request_full_reset()

    def gui_estop(self):
        """Arret d'urgence : appel direct a la carte, sans passer par la boucle."""
        with self.lock:
            self.planner.clear()
            self._clear_sync()
            self.jog_queue.clear()
            self.jog_ctx = None
            self.traj_open = False
            try:
                self.card.estop()
            except Exception as e:
                print("[estop] erreur carte :", e)
            self.estop_flag = True
            self.paused = True
            self.state = "Alarm"
        self.log("*** ARRET D'URGENCE (bouton) -> Reset general ou $X pour reprendre ***")

    def gui_snapshot(self):
        st = self.card.status()
        pos = st.get("pos", [0] * 6)
        mp = [pos[i] / MACHINE[AXES[i]][0] for i in range(3)]
        return {
            "card_valid": st.get("valid", False),
            "card_flags": st.get("flags", 0),
            "card_buffer": st.get("buffer", 0),
            "card_inputs": st.get("inputs"),
            "mpos": mp,
            "state": self.state,
            "paused": self.paused,
            "estop": self.estop_flag,
            "card_error": self.card_error,
            "check": self.check_mode,
            "probe": self.probe_state(),
            "probe_bit": CFG.get("probe_bit"),
            "ov": (self.planner.feed_ov, self.planner.rapid_ov, self.sov),
            "spindle": (self.sp_on, self.sp_rpm),
            "coolant": (self.flood, self.mist),
            "homed": self.homed,
            "soft_on": self.homed and self.soft_limits_wanted,
            "wco": list(self.interp.offset),
            "wcs": self.interp.cur_wcs,
            "jogging": self.jog_ctx is not None,
            "card_line": st.get("line", 0),
            "planner_len": len(self.planner.queue),
            "lines_in": self.lines_in,
            "lines_out": self.lines_out,
            "blocks_out": self.blocks_out,
            "uptime": time.time() - self.t_start,
            "net": self.ser.stats(),
        }


# =============================================================================
# 7. INTERFACE GRAPHIQUE
# =============================================================================
class BridgeGUI:
    """Fenetre compacte : etat, positions, jog, commandes, journal."""

    POLL_MS = 250
    MAX_LOG_LINES = 400

    def __init__(self, bridge: GrblBridge, transport: EthernetTransport):
        self.bridge = bridge
        self.net = transport
        self.root = tk.Tk()
        self.root.title("Passerelle grbl <-> XHC MKX")
        self.root.geometry("720x560")
        self.root.minsize(640, 480)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(3, weight=1)
        self._jog_held = False

        self._build_style()
        self._build_bandeau()
        self._build_machine()
        self._build_jog()
        self._build_commandes()
        self._build_journal()
        self.root.after(self.POLL_MS, self.refresh)

    # ------------------------------------------------------------------ style
    def _build_style(self):
        st = ttk.Style()
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure(".", padding=1)
        st.configure("TButton", padding=(6, 2))
        st.configure("TLabelframe", padding=4)
        st.configure("Ok.TLabel", foreground="#0a7d28")
        st.configure("Ko.TLabel", foreground="#b00020")
        st.configure("Warn.TLabel", foreground="#b06000")
        st.configure("Etat.TLabel", font=("TkDefaultFont", 11, "bold"))
        st.configure("Pos.TLabel", font=("Consolas", 10))
        st.configure("Estop.TButton", font=("TkDefaultFont", 10, "bold"), padding=(8, 4),
                     foreground="#ffffff", background="#b00020")
        st.map("Estop.TButton", background=[("active", "#d0002a")])
        st.configure("Reset.TButton", font=("TkDefaultFont", 9, "bold"), padding=(6, 4),
                     foreground="#ffffff", background="#1f5fa8")
        st.map("Reset.TButton", background=[("active", "#2a74c8")])
        st.configure("Jog.TButton", padding=(2, 2), width=4)

    # ------------------------------------------------------------------ bandeau
    def _build_bandeau(self):
        f = ttk.Frame(self.root, padding=(6, 4))
        f.grid(row=0, column=0, columnspan=2, sticky="we")
        f.columnconfigure(1, weight=1)
        self.lbl_conn = ttk.Label(f, text="gSender : -", style="Ko.TLabel")
        self.lbl_conn.grid(row=0, column=0, sticky="w")
        self.lbl_card = ttk.Label(f, text="carte : -", style="Ko.TLabel")
        self.lbl_card.grid(row=0, column=1, sticky="w", padx=12)
        self.var_net = tk.StringVar(value="")
        ttk.Label(f, textvariable=self.var_net, foreground="#666").grid(row=0, column=2, sticky="e")

    # ------------------------------------------------------------------ machine
    def _build_machine(self):
        f = ttk.LabelFrame(self.root, text="Machine")
        f.grid(row=1, column=0, sticky="nsew", padx=(6, 3), pady=2)
        f.columnconfigure(1, weight=1)
        self.var_state = tk.StringVar(value="Idle")
        self.lbl_state = ttk.Label(f, textvariable=self.var_state, style="Etat.TLabel")
        self.lbl_state.grid(row=0, column=0, columnspan=2, sticky="w")
        self.var_pos = tk.StringVar()
        self.var_wpos = tk.StringVar()
        ttk.Label(f, text="Machine").grid(row=1, column=0, sticky="w")
        ttk.Label(f, textvariable=self.var_pos, style="Pos.TLabel").grid(row=1, column=1, sticky="w")
        self.lbl_wcs = ttk.Label(f, text="Piece")
        self.lbl_wcs.grid(row=2, column=0, sticky="w")
        ttk.Label(f, textvariable=self.var_wpos, style="Pos.TLabel").grid(row=2, column=1, sticky="w")
        self.var_info = tk.StringVar()
        ttk.Label(f, textvariable=self.var_info).grid(row=3, column=0, columnspan=2, sticky="w")
        self.var_home = tk.StringVar()
        self.lbl_home = ttk.Label(f, textvariable=self.var_home, style="Warn.TLabel")
        self.lbl_home.grid(row=4, column=0, columnspan=2, sticky="w")
        self.var_probe = tk.StringVar()
        ttk.Label(f, textvariable=self.var_probe).grid(row=5, column=0, columnspan=2, sticky="w")
        self.btn_check = ttk.Button(f, text="Quitter le mode verification",
                                    command=self.bridge.gui_check_off)
        self.btn_check.grid(row=6, column=0, columnspan=2, sticky="w", pady=(2, 0))
        self.btn_check.grid_remove()

    # ------------------------------------------------------------------ jog
    def _build_jog(self):
        f = ttk.LabelFrame(self.root, text="Jog")
        f.grid(row=1, column=1, sticky="nsew", padx=(3, 6), pady=2)
        pad = dict(padx=1, pady=1)
        layout = (("Y+", 1, +1, 0, 1), ("X-", 0, -1, 1, 0), ("X+", 0, +1, 1, 2),
                  ("Y-", 1, -1, 2, 1), ("Z+", 2, +1, 0, 3), ("Z-", 2, -1, 2, 3))
        for txt, ax, sg, r, c in layout:
            b = ttk.Button(f, text=txt, style="Jog.TButton")
            b.grid(row=r, column=c, **pad)
            b.bind("<ButtonPress-1>", lambda e, ax=ax, sg=sg: self.jog_press(ax, sg))
            b.bind("<ButtonRelease-1>", lambda e: self.jog_release())
        ttk.Button(f, text="Stop", style="Jog.TButton",
                   command=self.do_jog_stop).grid(row=1, column=1, **pad)
        self.root.bind("<FocusOut>", lambda e: self.jog_release())
        g = ttk.Frame(f)
        g.grid(row=3, column=0, columnspan=4, sticky="we", pady=(4, 0))
        ttk.Label(g, text="pas").grid(row=0, column=0)
        self.var_step = tk.StringVar(value="continu")
        ttk.Combobox(g, textvariable=self.var_step, width=7, state="readonly",
                     values=("continu", "0.01", "0.1", "1.0", "5.0", "10.0")).grid(row=0, column=1, padx=2)
        ttk.Label(g, text="mm/min").grid(row=0, column=2)
        self.var_feed = tk.StringVar(value="600")
        ttk.Entry(g, textvariable=self.var_feed, width=6).grid(row=0, column=3, padx=2)

    # ------------------------------------------------------------------ commandes
    def _build_commandes(self):
        f = ttk.LabelFrame(self.root, text="Commandes")
        f.grid(row=2, column=0, columnspan=2, sticky="we", padx=6, pady=2)
        b = self.bridge
        for c in range(4):
            f.columnconfigure(c, weight=1, uniform="cmd")
        boutons = (("Pause (!)", b.gui_hold), ("Reprise (~)", b.gui_resume),
                   ("Reset", b.gui_reset), ("Origine $H", b.gui_homing),
                   ("Broche ON", self.spindle_on), ("Broche OFF", self.spindle_off),
                   ("Apprendre sonde", b.gui_learn_probe), ("Deconnecter gSender", self.net.disconnect))
        for i, (txt, cmd) in enumerate(boutons):
            ttk.Button(f, text=txt, command=cmd).grid(row=i // 4, column=i % 4, padx=1, pady=1,
                                                      sticky="we")
        ttk.Button(f, text="RESET GENERAL", style="Reset.TButton",
                   command=self.do_full_reset).grid(row=2, column=0, columnspan=2, sticky="we",
                                                    padx=1, pady=(3, 1))
        ttk.Button(f, text="ARRET D'URGENCE", style="Estop.TButton",
                   command=self.do_estop).grid(row=2, column=2, columnspan=2, sticky="we",
                                               padx=1, pady=(3, 1))
        o = ttk.Frame(f)
        o.grid(row=3, column=0, columnspan=4, sticky="w")
        self.var_keep = tk.BooleanVar(value=b.keep_position)
        self.var_soft = tk.BooleanVar(value=b.soft_limits_wanted)
        self.var_trace = tk.BooleanVar(value=b.trace)
        ttk.Checkbutton(o, text="garder la position au reset", variable=self.var_keep,
                        command=self._opts).grid(row=0, column=0, padx=(0, 8))
        ttk.Checkbutton(o, text="limites logicielles ($20)", variable=self.var_soft,
                        command=self._soft).grid(row=0, column=1, padx=(0, 8))
        ttk.Checkbutton(o, text="tracer les commandes", variable=self.var_trace,
                        command=self._opts).grid(row=0, column=2)

    # ------------------------------------------------------------------ journal
    def _build_journal(self):
        f = ttk.LabelFrame(self.root, text="Journal")
        f.grid(row=3, column=0, columnspan=2, sticky="nsew", padx=6, pady=(2, 6))
        f.rowconfigure(0, weight=1)
        f.columnconfigure(0, weight=1)
        self.txt = tk.Text(f, height=6, wrap="none", state="disabled",
                           background="#101418", foreground="#c8d0d8",
                           insertbackground="#c8d0d8", font=("Consolas", 9))
        self.txt.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(f, orient="vertical", command=self.txt.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.txt.configure(yscrollcommand=sb.set)
        ttk.Button(f, text="Effacer", command=self.clear_log).grid(row=1, column=0, sticky="e")

    # ------------------------------------------------------------------ actions
    def jog_press(self, axis_idx, sign):
        try:
            feed = float(self.var_feed.get())
        except ValueError:
            self.log("jog : avance invalide")
            return
        step = self.var_step.get()
        if step == "continu":
            self._jog_held = True
            self.bridge.gui_jog_cont(axis_idx, sign, feed)
        else:
            self.bridge.gui_jog(axis_idx, sign * float(step), feed)

    def jog_release(self):
        if self._jog_held:
            self._jog_held = False
            self.bridge.gui_jog_stop()

    def _opts(self):
        self.bridge.keep_position = bool(self.var_keep.get())
        self.bridge.trace = bool(self.var_trace.get())

    def _soft(self):
        self.bridge.gui_soft_limits(bool(self.var_soft.get()))

    def do_full_reset(self):
        self.bridge.gui_full_reset()

    def do_jog_stop(self):
        self.bridge.gui_jog_stop()

    def spindle_on(self):
        self.bridge.gui_spindle(True)

    def spindle_off(self):
        self.bridge.gui_spindle(False)

    def do_estop(self):
        self.bridge.gui_estop()

    def clear_log(self):
        self.txt.configure(state="normal")
        self.txt.delete("1.0", "end")
        self.txt.configure(state="disabled")

    def log(self, msg):
        ts = time.strftime("%H:%M:%S")
        self.txt.configure(state="normal")
        self.txt.insert("end", f"[{ts}] {msg}\n")
        n = int(self.txt.index("end-1c").split(".")[0])
        if n > self.MAX_LOG_LINES:
            self.txt.delete("1.0", f"{n - self.MAX_LOG_LINES}.0")
        self.txt.see("end")
        self.txt.configure(state="disabled")

    @staticmethod
    def _fmt_rate(v):
        return f"{v:.0f} o/s" if v < 1024 else f"{v / 1024:.1f} ko/s"

    # ------------------------------------------------------------------ rafraichissement
    def refresh(self):
        try:
            self._refresh()
        finally:
            self.root.after(self.POLL_MS, self.refresh)

    def _refresh(self):
        lines = []
        while True:
            try:
                lines.append(self.bridge.log_queue.get_nowait())
            except queue.Empty:
                break
        if len(lines) > 60:
            self.log(f"... {len(lines) - 60} messages non affiches")
            lines = lines[-60:]
        for m in lines:
            self.log(m)

        snap = self.bridge.gui_snapshot()
        net = snap["net"]
        if net["connected"]:
            peer = f" {net['peer'][0]}" if net["peer"] else ""
            self.lbl_conn.configure(text=f"gSender connecte{peer}", style="Ok.TLabel")
        else:
            where = (f"ecoute :{self.net.port}" if self.net.mode == "server"
                     else f"vers {self.net.host}:{self.net.port}")
            self.lbl_conn.configure(text=f"gSender deconnecte ({where})", style="Ko.TLabel")
        self.var_net.set(f"RX {self._fmt_rate(net['rx_rate'])}  TX {self._fmt_rate(net['tx_rate'])}")

        if snap["card_error"]:
            self.lbl_card.configure(text=f"carte : ERREUR -> Reset general", style="Ko.TLabel")
        elif snap["card_valid"]:
            fl = snap["card_flags"]
            self.lbl_card.configure(text=f"carte OK  flags 0x{fl:02X}  buffer {snap['card_buffer']}",
                                    style="Ko.TLabel" if fl & FLAG_ERROR else "Ok.TLabel")
        else:
            self.lbl_card.configure(text="carte : pas de donnees", style="Ko.TLabel")

        state = snap["state"]
        if snap["jogging"]:
            state = "Jog"
        if snap["check"]:
            state = "VERIFICATION ($C) - ne bouge pas"
            self.btn_check.grid()
        else:
            self.btn_check.grid_remove()
        if snap["paused"] and not snap["estop"]:
            state = "PAUSE - Reprise (~) pour continuer"
        self.var_state.set(state)
        self.lbl_state.configure(style="Ko.TLabel" if (snap["estop"] or snap["check"])
                                 else "Warn.TLabel" if snap["paused"] else "Etat.TLabel")

        mp = snap["mpos"]
        w = [mp[i] - snap["wco"][i] for i in range(3)]
        self.var_pos.set(f"X{mp[0]:9.3f}  Y{mp[1]:9.3f}  Z{mp[2]:9.3f}")
        self.lbl_wcs.configure(text=f"G{53 + snap['wcs']}")
        self.var_wpos.set(f"X{w[0]:9.3f}  Y{w[1]:9.3f}  Z{w[2]:9.3f}")

        fo, ro, so = snap["ov"]
        sp_on, rpm = snap["spindle"]
        flood, mist = snap["coolant"]
        acc = []
        if sp_on:
            acc.append(f"broche S{rpm:.0f}")
        if flood:
            acc.append("M8")
        if mist:
            acc.append("M7")
        self.var_info.set(f"surcharges F{fo * 100:.0f}% R{ro * 100:.0f}% S{so * 100:.0f}%"
                          + (f"  |  {', '.join(acc)}" if acc else "")
                          + f"  |  file {snap['planner_len']}")

        if snap["homed"]:
            self.var_home.set("origine machine faite" + ("  -  limites actives" if snap["soft_on"]
                                                         else "  -  limites coupees"))
            self.lbl_home.configure(style="Ok.TLabel")
        else:
            self.var_home.set("origine machine NON faite : jog libre, pas de limites")
            self.lbl_home.configure(style="Warn.TLabel")

        if snap["probe_bit"] is None:
            self.var_probe.set("sonde : non configuree")
        else:
            pr = snap["probe"]
            self.var_probe.set(f"sonde : entree bit {snap['probe_bit']}  -  "
                               + ("CONTACT" if pr else "libre" if pr is not None else "inconnue"))

    def on_close(self):
        self.bridge.running = False
        self.root.after(150, self.root.destroy)

    def run(self):
        self.log("interface prete")
        self.root.mainloop()


# =============================================================================
# 8. PROGRAMME PRINCIPAL
# =============================================================================
def main():
    ap = argparse.ArgumentParser(description="Passerelle grbl 1.1 <-> XHC MKX (Ethernet + GUI)")
    ap.add_argument("--mode", choices=("server", "client"), default="server",
                    help="server : la passerelle ecoute (defaut) ; client : elle se connecte")
    ap.add_argument("--bind", default="0.0.0.0",
                    help="adresse d'ecoute en mode serveur (defaut 0.0.0.0 = toutes interfaces)")
    ap.add_argument("--host", default="127.0.0.1",
                    help="adresse du serveur distant en mode client")
    ap.add_argument("--tcp-port", type=int, default=DEFAULT_TCP_PORT,
                    help=f"port TCP (defaut {DEFAULT_TCP_PORT})")
    ap.add_argument("--no-gui", action="store_true",
                    help="tourne en console, sans fenetre (utile en service)")
    args = ap.parse_args()

    print("Passerelle grbl <-> XHC MKX  [Ethernet]")
    if args.mode == "server":
        print(f"  mode       : serveur, ecoute sur {args.bind}:{args.tcp_port}")
    else:
        print(f"  mode       : client, se connecte a {args.host}:{args.tcp_port}")
    print("  SECURITE : arret d'urgence a portee de main, broche coupee.")
    print("Ctrl+C pour quitter.\n")

    load_settings()
    load_cfg()
    print(f"  reglages  : {SETTINGS_FILE}")
    card = MKXCard()
    card.open()
    print("  carte XHC ouverte")

    transport = EthernetTransport(mode=args.mode, bind=args.bind, host=args.host,
                                  port=args.tcp_port)
    transport.open()

    bridge = GrblBridge(transport, card)

    if args.no_gui:
        try:
            bridge.run()
        except KeyboardInterrupt:
            print("\nArret.")
        finally:
            _shutdown(bridge, card, transport)
        return

    bridge.console = False
    th = threading.Thread(target=bridge.run, daemon=True)
    th.start()

    gui = BridgeGUI(bridge, transport)
    try:
        gui.run()
    except KeyboardInterrupt:
        print("\nArret.")
    finally:
        _shutdown(bridge, card, transport)


def _shutdown(bridge, card, transport):
    try:
        card.estop()
    except Exception:
        pass
    card.stop()
    card.close()
    transport.close()


if __name__ == "__main__":
    main()

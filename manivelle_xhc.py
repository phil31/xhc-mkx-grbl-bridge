#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
manivelle_xhc.py - Manivelles XHC (HB04, WHB04B...) pour la passerelle grbl.

Le modele et le role des boutons se choisissent avec configurer_manivelle.py
(fenetre), qui ecrit config_manivelle.json. Ce fichier-ci ne change pas d'un
modele a l'autre.

Protocoles repris des pilotes libres LinuxCNC xhc-hb04 et xhc-whb04b-6.

  MODE TEST (sans la CNC) :  python manivelle_xhc.py --test [--modele CLE]
      affiche les codes des boutons, du selecteur, de la roue, et essaie les
      facons d'ecrire sur l'ecran (numero affiche = numero de l'essai).

  DANS LA PASSERELLE (via grbl_bridge_manivelle.py) :
      - machine a l'arret : roue = jog de l'axe choisi, boutons actifs ;
      - usinage en cours : SEUL l'arret d'urgence est pris en compte ;
      - ecran rafraichi en permanence.

JOG A LA ROUE (v2, deplacement suivi) :
  Avant : chaque paquet de crans partait comme un jog complet (depart a 0,
  arrivee a 0, attente de la fin, puis jog suivant) -> avance par a-coups.
  Maintenant : la roue deplace une CIBLE ; tant que la machine est en route,
  chaque nouveau cran prolonge le mouvement en cours a partir de sa vitesse
  actuelle, sans arret. La vitesse suit celle de la roue. La machine ne
  s'arrete que lorsque la roue s'arrete, exactement sur la cible.

SECURITE : arret d'urgence LOGICIEL (radio + PC + passerelle). Il ne remplace
pas le coup-de-poing cable sur la machine.
"""
import argparse
import json
import os
import struct
import sys
import threading
import time

try:
    import hid
except ImportError:
    sys.exit("Module 'hid' absent : pip install hidapi")


# =============================================================================
# 1. MODELES CONNUS
# =============================================================================
# fonctions que la passerelle sait faire, avec leur nom affiche dans la fenetre
FONCTIONS = [
    ("arret_urgence", "Arret d'urgence (toujours actif)"),
    ("deverrouiller", "Lever l'alarme ($X)"),
    ("pas_suivant", "Pas suivant de la roue"),
    ("mode_rapide", "Mode precis / rapide"),
    ("goto_xy0", "Aller a X0 Y0 piece (Z remonte)"),
    ("zero_x", "Origine piece X = ici"),
    ("zero_y", "Origine piece Y = ici"),
    ("zero_z", "Origine piece Z = ici"),
]

MODELES = {
    "hb04": {
        "nom": "XHC HB04 (WHB04 sans fil / LHB04 filaire) - USB 10CE:EB70",
        "court": "HB04 / WHB04 / LHB04",
        "reperes": "1 selecteur d'axe, bouton STEP,\necran 2 colonnes. Sans fil ou filaire.",
        "dessin": "hb04",
        "vid": 0x10CE, "pid": 0xEB70, "protocole": "hb04",
        "teste": True,
        "remarque": "Pas change par un bouton STEP. Clavier variable selon les series : "
                    "verifier les codes avec le test.",
        "boutons": {
            0x17: "RESET", 0x01: "Stop", 0x05: "GOTO XY 0", 0x0D: "STEP", 0x0E: "MODE",
            0x09: "X=0", 0x0A: "Y=0", 0x0B: "Z=0",
        },
        "defauts": {"arret_urgence": 0x01, "deverrouiller": 0x17, "pas_suivant": 0x0D,
                    "mode_rapide": 0x0E, "goto_xy0": 0x05,
                    "zero_x": 0x09, "zero_y": 0x0A, "zero_z": 0x0B},
    },
    "whb04b": {
        "nom": "XHC WHB04B-4 / WHB04B-6 (sans fil) - USB 10CE:EB93",
        "court": "WHB04B-4 / -6",
        "reperes": "2 boutons rotatifs (axe + pas),\nsans fil, dongle USB.",
        "dessin": "whb04b",
        "vid": 0x10CE, "pid": 0xEB93, "protocole": "whb04b",
        "teste": False,
        "remarque": "NON TESTE sur machine (codes du pilote LinuxCNC). Pas choisi au "
                    "bouton rotatif : 0.001 / 0.01 / 0.1 / 1, 60 % = 5 mm, "
                    "100 % = continu.",
        "boutons": {
            0x01: "RESET", 0x02: "STOP", 0x03: "Start/Pause", 0x04: "Feed+",
            0x05: "Feed-", 0x06: "Spindle+", 0x07: "Spindle-", 0x08: "M-HOME",
            0x09: "Safe-Z", 0x0A: "W-HOME", 0x0B: "S-ON/OFF", 0x0C: "Fn",
            0x0D: "Probe-Z", 0x0E: "Continuous", 0x0F: "Step", 0x10: "Macro-10",
        },
        "defauts": {"arret_urgence": 0x02, "deverrouiller": 0x01, "goto_xy0": 0x0A},
        # positions du bouton rotatif de pas -> mm par cran
        "codes_pas": {0x0D: 0.001, 0x0E: 0.01, 0x0F: 0.1, 0x10: 1.0, 0x1A: 5.0, 0x1B: "continu"},
    },
    "lhb04b": {
        "nom": "XHC LHB04B-4 / LHB04B-6 (filaire) - USB 10CE:EB93",
        "court": "LHB04B-4 / -6",
        "reperes": "Comme la WHB04B, mais avec\nun cable USB (pas de dongle).",
        "dessin": "lhb04b",
        "vid": 0x10CE, "pid": 0xEB93, "protocole": "whb04b",
        "teste": False,
        "remarque": "NON TESTE sur machine. Version filaire de la WHB04B, meme protocole "
                    "(USB HID 10CE:EB93).",
        "boutons": None, "defauts": None, "codes_pas": None,     # repris de la WHB04B
    },
}
for _k in ("boutons", "defauts", "codes_pas"):
    MODELES["lhb04b"][_k] = MODELES["whb04b"][_k]
MODELE_DEFAUT = "hb04"

SELECTEUR_VERS_AXE = {0x11: 0, 0x12: 1, 0x13: 2}
NOMS_SELECTEUR = {0x00: "Off", 0x06: "Off", 0x11: "X", 0x12: "Y", 0x13: "Z", 0x14: "A",
                  0x15: "B", 0x16: "C", 0x18: "A"}

CFG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config_manivelle.json")
CFG_COMMUN = {
    "pas_mm": [0.01, 0.1, 1.0, "continu"],
    "pas_rapide_mm": [0.5, 1.0],       # l'ecran HB04 n'affiche pas de pas > 1 mm
    "max_par_envoi_mm": 10.0,          # course maxi apres le dernier cran (crans en trop ignores)
    "max_par_envoi_rapide_mm": 20.0,
    "z_securite_mm": 5.0,              # hauteur piece minimale avant GOTO XY 0
    "vitesse_goto_mm_min": 1500.0,
    "duree_cran_s": 0.12,              # (plus utilise depuis le deplacement suivi, garde pour compatibilite)
    "vitesse_continu_mm_min": 3000.0,  # pas "continu" : vitesse maxi (bornee a celle de l'axe)
    "arret_continu_s": 0.3,            # pas "continu" : la machine s'arrete ~0,3 s apres la roue
    "lissage_s": 0.25,                 # pas fixes : la machine rattrape la roue en ~0,25 s
    "avance_carte_ms": 100,            # blocs d'avance dans la carte pendant un jog a la roue
    "crans_s_pleine_vitesse": 20,      # pas "continu" : crans/s donnant la vitesse maxi
    "ecran": None,                     # [interface, "feature"/"write", longueur] ; None = auto
}

ECRAN_PERIODE_S = 0.15
RECHERCHE_PERIODE_S = 3.0
DUREE_COMBI_S = 6.0
GCODE_RECENT_S = 3.0          # une ligne G-code recue il y a moins de 3 s = usinage

# --- deplacement suivi (jog a la roue) ---
PERIODE_BLOC_S = 0.004        # duree d'un bloc de la carte
V_MIN_MM_S = 0.5              # vitesse plancher (30 mm/min)
TAU_MAX_S = 0.7               # lissage maxi quand la roue tourne lentement
ROUE_DELAI_S = 15.0           # securite : duree maxi d'un mouvement sans nouveau cran


CONTINU = "continu"


def lire_pas(liste, defaut):
    """[0.01, "continu", "1"] -> [0.01, CONTINU, 1.0] ; valeurs invalides ignorees."""
    out = []
    for p in liste or []:
        if isinstance(p, str) and p.strip().lower().startswith("c"):
            out.append(CONTINU)
            continue
        try:
            v = float(p)
        except (TypeError, ValueError):
            continue
        if v > 0:
            out.append(v)
    return out or list(defaut)


def texte_pas(p):
    return "continu" if p == CONTINU else f"{p:g} mm"


def code(v):
    """'0x16', '22' ou 22 -> 22 ; None ou '' -> None"""
    if v is None or v == "":
        return None
    if isinstance(v, str):
        return int(v, 0)
    return int(v)


def _nombre(v, defaut, mini):
    """Reglage numerique tolerant : valeur invalide -> defaut, plancher mini."""
    try:
        return max(mini, float(v))
    except (TypeError, ValueError):
        return defaut


def cfg_par_defaut(modele=MODELE_DEFAUT):
    m = MODELES[modele]
    cfg = dict(CFG_COMMUN)
    cfg["modele"] = modele
    cfg["fonctions"] = {f: (f"0x{m['defauts'][f]:02X}" if f in m["defauts"] else None)
                        for f, _ in FONCTIONS}
    return cfg


def charger_cfg():
    """Lit config_manivelle.json ; accepte aussi l'ancien format (xhc_hb04.py)."""
    try:
        with open(CFG_FILE, encoding="utf-8") as f:
            lu = json.load(f)
    except (OSError, ValueError):
        cfg = cfg_par_defaut()
        sauver_cfg(cfg)
        return cfg
    modele = lu.get("modele", MODELE_DEFAUT)
    if modele not in MODELES:
        modele = MODELE_DEFAUT
    cfg = cfg_par_defaut(modele)
    for k in CFG_COMMUN:
        if k in lu:
            cfg[k] = lu[k]
    # config anterieure au pas continu : on l'ajoute au cycle de STEP
    if "vitesse_continu_mm_min" not in lu and CONTINU not in lire_pas(cfg["pas_mm"], []) \
            and CONTINU not in lire_pas(cfg["pas_rapide_mm"], []):
        cfg["pas_mm"] = list(cfg["pas_mm"]) + [CONTINU]
    # config anterieure au deplacement suivi : anciens reglages par defaut mis a jour
    # (continu = grands deplacements rapides ; pas rapides affichables sur l'ecran)
    if "crans_s_pleine_vitesse" not in lu:
        if _nombre(lu.get("vitesse_continu_mm_min"), 0, 0) == 1000.0:
            cfg["vitesse_continu_mm_min"] = CFG_COMMUN["vitesse_continu_mm_min"]
        if lire_pas(lu.get("pas_rapide_mm"), []) == [1.0, 5.0, 10.0]:
            cfg["pas_rapide_mm"] = list(CFG_COMMUN["pas_rapide_mm"])
        sauver = True
    else:
        sauver = False
    if isinstance(lu.get("fonctions"), dict):
        cfg["fonctions"].update(lu["fonctions"])
    else:                                    # ancien format
        anciens = {"bouton_arret_urgence": "arret_urgence", "bouton_pas": "pas_suivant",
                   "bouton_deverrouiller": "deverrouiller", "bouton_goto_xy0": "goto_xy0",
                   "bouton_mode": "mode_rapide"}
        for a, f in anciens.items():
            if a in lu:
                cfg["fonctions"][f] = lu[a]
        for c, axe in lu.get("boutons_zero", {}).items():
            cfg["fonctions"]["zero_" + axe.lower()] = c
    if sauver:
        sauver_cfg(cfg)
    return cfg


def sauver_cfg(cfg):
    try:
        with open(CFG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=1)
        return True
    except OSError:
        return False


# =============================================================================
# 2. PROTOCOLES : lecture des trames et ecran
# =============================================================================
def _float_ecran(v):
    """Entier sur 16 bits + 4 decimales sur 15 bits, signe dans le bit 15."""
    n = int(round(abs(v) * 10000))
    entier = min(n // 10000, 0xFFFF)
    frac = n % 10000
    if v < 0:
        frac |= 0x8000
    return struct.pack("<HH", entier, frac)


def _s16(v):
    return struct.pack("<h", max(-32768, min(32767, int(round(v)))))


def _u16(v):
    return struct.pack("<H", max(0, min(65535, int(round(v)))))


CODE_PAS_HB04 = {1: 0x01, 5: 0x02, 10: 0x03, 20: 0x04, 30: 0x05, 40: 0x06,
                 50: 0x07, 100: 0x08, 500: 0x09, 1000: 0x0A}


class ProtoHB04:
    """XHC HB04 : trame 04 bouton1 bouton2 selecteur crans ; ecran 42 octets."""
    nb_blocs = 6

    @staticmethod
    def decoder(b):
        if len(b) >= 6 and b[0] == 0x00 and b[1] == 0x04:
            b = b[1:]
        if len(b) < 5 or b[0] != 0x04:
            return None
        crans = b[4] - 256 if b[4] > 127 else b[4]
        return {"b1": b[1], "b2": b[2], "sel": b[3], "crans": crans, "pas": None, "brut": b}

    @staticmethod
    def ecran(piece, machine, avance, rpm, ov_avance, ov_broche, pas_mm):
        buf = bytearray(b"\xFE\xFD\x0C")
        # 1re serie = colonne de DROITE (piece), 2e = colonne de GAUCHE (machine),
        # constate sur la manivelle de l'auteur
        for v in list(piece[:3]) + list(machine[:3]):
            buf += _float_ecran(round(v, 3))
        buf += _s16(ov_avance * 100) + _s16(ov_broche * 100)
        buf += _s16(avance) + _s16(rpm)
        buf += bytes(42 - len(buf))
        if pas_mm != CONTINU:
            buf[35] = CODE_PAS_HB04.get(int(round(pas_mm * 1000)), 0x00)
        buf[36] = 0x00
        return bytes(buf)


class ProtoWHB04B:
    """XHC WHB04B : trame 04 aleat bouton1 bouton2 pas selecteur crans crc ;
    ecran 21 octets (FE FD, graine, drapeaux, 3 coordonnees, avance, broche)."""
    nb_blocs = 3

    @staticmethod
    def decoder(b):
        if len(b) >= 9 and b[0] == 0x00 and b[1] == 0x04:
            b = b[1:]
        if len(b) < 7 or b[0] != 0x04:
            return None
        crans = b[6] - 256 if b[6] > 127 else b[6]
        return {"b1": b[2], "b2": b[3], "sel": b[5], "crans": crans, "pas": b[4], "brut": b}

    @staticmethod
    def ecran(piece, machine, avance, rpm, ov_avance, ov_broche, pas_mm):
        buf = bytearray(b"\xFE\xFD\xFE")
        # mode STEP (0x01) ou CON (0x00), coordonnees piece (X1 Y1 Z1 : 0x80)
        buf.append((0x00 if pas_mm == CONTINU else 0x01) | 0x80)
        for v in piece[:3]:
            buf += _float_ecran(round(v, 3))
        buf += _u16(avance) + _u16(rpm)
        buf += bytes(21 - len(buf))
        return bytes(buf)


PROTOCOLES = {"hb04": ProtoHB04, "whb04b": ProtoWHB04B}


# =============================================================================
# 3. LIAISON USB
# =============================================================================
class Peripherique:
    METHODES = [("feature", 8), ("feature", 9), ("write", 8), ("write", 9)]

    def __init__(self, modele):
        self.m = MODELES[modele]
        self.proto = PROTOCOLES[self.m["protocole"]]
        self.lecture = []
        self.toutes = []
        self.ecran = None
        self._t_echec = 0.0          # derniere recherche de methode d'ecran sans succes

    def presente(self):
        return bool(hid.enumerate(self.m["vid"], self.m["pid"]))

    def ouvrir(self):
        self.fermer()
        vid, pid = self.m["vid"], self.m["pid"]
        devs = hid.enumerate(vid, pid)
        if not devs:
            raise RuntimeError(f"manivelle {vid:04X}:{pid:04X} introuvable : dongle branche ?")
        vus = set()
        for d in devs:
            if d["path"] in vus:
                continue
            vus.add(d["path"])
            h = hid.device()
            try:
                h.open_path(d["path"])
                h.set_nonblocking(1)
            except (IOError, OSError):
                continue
            self.toutes.append(h)
        if not self.toutes:
            raise RuntimeError("manivelle detectee mais impossible a ouvrir (Mach3 ouvert ?)")
        self.lecture = list(self.toutes)

    def fermer(self):
        for h in self.toutes:
            try:
                h.close()
            except Exception:
                pass
        self.toutes, self.lecture, self.ecran = [], [], None

    def lire(self):
        for h in list(self.lecture):
            try:
                r = h.read(64)
            except (IOError, OSError, ValueError):
                # Windows : la collection de l'ecran ne se lit pas, on l'oublie
                self.lecture.remove(h)
                if not self.lecture:
                    raise IOError("aucune interface de la manivelle ne se lit")
                continue
            if r:
                t = self.proto.decoder(list(r))
                if t is not None:
                    return t
        return None

    def combinaisons(self):
        return [(i, t, n) for i in range(len(self.toutes)) for t, n in self.METHODES]

    def envoyer_ecran(self, data, i, typ, longueur):
        if i >= len(self.toutes):
            return False, "interface absente"
        h = self.toutes[i]
        for k in range(self.proto.nb_blocs):
            p = (bytes([0x06]) + bytes(data[7 * k:7 * k + 7])).ljust(longueur, b"\0")
            try:
                n = h.send_feature_report(p) if typ == "feature" else h.write(p)
            except (IOError, OSError, ValueError) as e:
                return False, str(e)
            if n is None or n < 0:
                try:
                    err = h.error()
                except Exception:
                    err = ""
                return False, err or "refus"
        return True, ""

    def afficher(self, data, methode=None):
        if methode:
            return self.envoyer_ecran(data, *methode)[0]
        if self.ecran is not None:
            if self.envoyer_ecran(data, *self.ecran)[0]:
                return True
            self.ecran = None
        # aucune methode ne marche : on ne reessaie tout que toutes les 2 s
        # (ces essais bloquent la lecture de la roue pendant ce temps)
        if time.time() - self._t_echec < 2.0:
            return False
        for c in self.combinaisons():
            if self.envoyer_ecran(data, *c)[0]:
                self.ecran = c
                return True
        self._t_echec = time.time()
        return False


# =============================================================================
# 4. MANIVELLE BRANCHEE SUR LA PASSERELLE
# =============================================================================
def _signe(x):
    return 1 if x > 0 else -1 if x < 0 else 0


class Manivelle:
    """Deux fils d'execution :
      - le fil de la manivelle (_boucle) lit les trames USB, gere les boutons et
        NOTE ce que demande la roue (_att_mm), sans toucher a la machine ;
      - la boucle de la passerelle appelle service() a chaque tour : c'est elle
        qui transforme la demande de la roue en mouvement (meme fil que le
        planificateur, donc aucun melange possible avec l'envoi des blocs)."""

    def __init__(self, bridge):
        self.br = bridge
        self.cfg = charger_cfg()
        self.modele = self.cfg["modele"]
        self.m = MODELES[self.modele]
        self.f = {k: code(v) for k, v in self.cfg["fonctions"].items()}
        self.pas_precis = lire_pas(self.cfg["pas_mm"], [0.01, 0.1, 1.0])
        self.pas_rapide = lire_pas(self.cfg["pas_rapide_mm"], [1.0, 5.0, 10.0])
        self.pas = self.pas_precis
        self.rapide = False
        self.i_pas = 0
        self.pas_bouton = None       # pas impose par un bouton rotatif (WHB04B)
        self.dev = Peripherique(self.modele)
        self.connectee = False
        self._run = False
        self._th = None
        self._enfonces = set()
        self._veille = False
        self._selecteur = 0
        self._goto = False
        self._t_ecran = 0.0
        self._t_recherche = 0.0
        self._ecran_lent = False
        # reglages du deplacement suivi
        self.avance_blocs = int(round(_nombre(self.cfg.get("avance_carte_ms"), 100.0, 24.0)
                                      / (PERIODE_BLOC_S * 1000.0)))
        self.avance_s = self.avance_blocs * PERIODE_BLOC_S
        self.lissage = max(_nombre(self.cfg.get("lissage_s"), 0.25, 0.05), self.avance_s + 0.05)
        # demande de la roue (ecrite par le fil de la manivelle, sous _verrou)
        self._verrou = threading.Lock()
        self._att_mm = 0.0           # deplacement demande, pas encore pris par la passerelle
        self._att_axe = None
        self._att_continu = False
        self._att_stop = False       # arreter en douceur le deplacement en cours
        self._att_gen = 0            # change a chaque annulation (demande perimee)
        self._t_cran = 0.0
        self._dt_cran = None         # temps entre les deux dernieres trames de roue
        # deplacement a la roue en cours (cote passerelle, fil de la boucle)
        self._ctx = None             # jog_ctx de la passerelle cree par la roue
        self._axe = None
        self._cible = 0.0            # cible sur l'axe (mm machine)
        self._reste = (None, 0.0)    # fraction de pas moteur non executee (pas tres fins)
        self._freine = False
        self._depart = 0.0
        self._t0 = 0.0
        self._famines0 = 0

    def pas_actuel(self):
        if self.pas_bouton is not None:
            return self.pas_bouton
        return self.pas[self.i_pas]

    def _rapide_actif(self):
        p = self.pas_actuel()
        return self.rapide or (p is not None and p != CONTINU and p > 1.0)

    @staticmethod
    def _machine():
        from grbl_bridge_eth import MACHINE
        return MACHINE

    # ----------------------------------------------------------------- cycle
    def demarrer(self):
        self._run = True
        self._th = threading.Thread(target=self._boucle, daemon=True)
        self._th.start()

    def arreter(self):
        self._run = False
        if self._th is not None:
            self._th.join(timeout=1.0)
        self.dev.fermer()

    def log(self, msg):
        self.br.log("[manivelle] " + msg)

    def _boucle(self):
        while self._run:
            if not self.connectee:
                if time.time() - self._t_recherche < RECHERCHE_PERIODE_S:
                    time.sleep(0.1)
                    continue
                self._t_recherche = time.time()
                if not self.dev.presente():
                    continue
                try:
                    self.dev.ouvrir()
                    self.connectee = True
                    self._enfonces = set()
                    self._annuler_roue()
                    au = self.f.get("arret_urgence")
                    self.log(f"{self.m['nom']} connectee ; arret d'urgence = bouton "
                             + (f"0x{au:02X}" if au is not None else "AUCUN !"))
                except RuntimeError as e:
                    self.log(str(e))
                    continue
            try:
                self._tour()
            except Exception as e:
                self._annuler_roue()             # la machine s'arrete en douceur
                self.log(f"liaison perdue ({e}), nouvelle recherche dans {RECHERCHE_PERIODE_S:.0f} s")
                self.dev.fermer()
                self.connectee = False
            time.sleep(0.005)

    def _tour(self):
        for _ in range(20):
            t = self.dev.lire()
            if t is None:
                break
            self._trame(t)
        if time.time() - self._t_ecran > ECRAN_PERIODE_S:
            self._t_ecran = time.time()
            self._ecran()

    # ----------------------------------------------------------------- etat machine
    def _usinage_en_cours(self):
        br = self.br
        if br.estop_flag or br.paused or br.check_mode or br.card_error:
            return True
        if br.probe_ctx is not None or br.pending_ok:
            return True
        if time.time() - getattr(br, "t_last_gcode", 0.0) < GCODE_RECENT_S:
            return True
        if br.jog_ctx is None and not br.jog_queue and not br.planner.empty():
            return True
        return False

    def roue_active(self):
        """Un deplacement lance par la roue est en cours (lu par la passerelle)."""
        ctx = self._ctx
        return ctx is not None and self.br.jog_ctx is ctx

    # ----------------------------------------------------------------- entrees
    def _annuler_roue(self):
        """Oublie les crans en attente et demande l'arret en douceur du
        deplacement a la roue en cours (changement d'axe, de pas, bouton...)."""
        with self._verrou:
            self._att_mm = 0.0
            self._att_stop = True
            self._att_gen += 1
            self._dt_cran = None

    def _trame(self, t):
        b1, b2, sel, crans = t["b1"], t["b2"], t["sel"], t["crans"]
        # boutons enfonces maintenant / nouveaux appuis (deux boutons a la fois geres :
        # avant, Stop appuye pendant qu'un autre bouton etait tenu etait ignore)
        enfonces = {b for b in (b1, b2) if b}
        nouveaux = enfonces - self._enfonces
        self._enfonces = enfonces
        bouton = b1 or b2
        appui = bouton in nouveaux
        f = self.f
        br = self.br

        # veille / reveil de la manivelle (trace pour le diagnostic)
        veille = not enfonces and not crans and sel in (0, 0x06) \
            and not any(t["brut"][1:6])
        if veille != self._veille:
            self._veille = veille
            self.log("manivelle en veille" if veille else "manivelle reveillee")

        # 1. arret d'urgence : TOUJOURS, avant tout le reste
        au = f.get("arret_urgence")
        if au is not None and au in nouveaux:
            self._arret_urgence()
            return

        # pas impose par le bouton rotatif (WHB04B)
        codes_pas = self.m.get("codes_pas")
        if codes_pas is not None and t["pas"] is not None:
            nouveau = codes_pas.get(t["pas"])
            if nouveau != self.pas_bouton:
                self.pas_bouton = nouveau
                self._annuler_roue()

        # 2. lever l'alarme
        if appui and bouton == f.get("deverrouiller"):
            self._annuler_roue()
            if not (br.estop_flag or br.card_error):
                self.log("pas d'alarme a lever")
            elif time.time() - getattr(br, "t_last_gcode", 0.0) < GCODE_RECENT_S:
                self.log("lever l'alarme refuse : gSender envoie encore du G-code, attendre 3 s")
            elif not br._still(0.5):
                self.log("lever l'alarme refuse : la machine bouge encore")
            else:
                br._gui_call(self._deverrouiller)
            return

        # 3. usinage en cours : rien d'autre
        if self._usinage_en_cours():
            if nouveaux:
                self.log("bouton " + ", ".join(f"0x{b:02X}" for b in sorted(nouveaux))
                         + " ignore : usinage en cours")
            self._annuler_roue()
            self._selecteur = sel
            return

        # 4. machine a l'arret
        if self._goto:
            if br.jog_ctx is None and not br.jog_queue:
                self._goto = False
            else:
                self._annuler_roue()
                return
        if appui and bouton == f.get("mode_rapide"):
            self.rapide = not self.rapide
            self.pas = self.pas_rapide if self.rapide else self.pas_precis
            self.i_pas = 0
            self._annuler_roue()
            self.log(f"mode {'RAPIDE' if self.rapide else 'precis'} : pas "
                     + " / ".join(texte_pas(p) for p in self.pas))
        if appui and bouton == f.get("goto_xy0"):
            self._annuler_roue()
            self._goto = True
            br._gui_call(self._goto_xy0)
            return
        if appui and bouton == f.get("pas_suivant"):
            self.i_pas = (self.i_pas + 1) % len(self.pas)
            self._annuler_roue()
            self.log(f"pas de la roue : {texte_pas(self.pas_actuel())}")
        for axe in "xyz":
            if appui and bouton == f.get("zero_" + axe):
                self._annuler_roue()
                br._gui_call(self._mise_a_zero, axe.upper())
        if sel != self._selecteur:
            self._selecteur = sel
            self._annuler_roue()
        if crans and sel in SELECTEUR_VERS_AXE:
            pas = self.pas_actuel()
            if pas is None:
                return                   # bouton rotatif sur une position non geree
            self._roue(SELECTEUR_VERS_AXE[sel], crans, pas)

    # ----------------------------------------------------------------- roue
    def _reglage_continu(self, axe):
        """Pas "continu" : (vitesse maxi mm/s, mm par cran, avance maxi mm, lissage s).
        La vitesse suit celle de la roue jusqu'a la vitesse maxi ; la machine
        s'arrete environ 'arret_continu_s' apres la roue."""
        vaxe = self._machine()["XYZ"[axe]][1]
        vc = min(vaxe, _nombre(self.cfg.get("vitesse_continu_mm_min"), 1000.0, 30.0) / 60.0)
        tau = max(_nombre(self.cfg.get("arret_continu_s"), 0.3, 0.05), self.avance_s + 0.05)
        par_cran = vc / _nombre(self.cfg.get("crans_s_pleine_vitesse"), 40.0, 1.0)
        return vc, par_cran, vc * (tau + self.avance_s), tau

    def _plafond(self):
        return _nombre(self.cfg.get("max_par_envoi_rapide_mm" if self._rapide_actif()
                                    else "max_par_envoi_mm"), 10.0, 0.01)

    def _roue(self, axe, crans, pas):
        """Fil de la manivelle : note la demande, la passerelle l'executera."""
        continu = pas == CONTINU
        if continu:
            _, par_cran, plafond, _ = self._reglage_continu(axe)
            d = crans * par_cran
        else:
            d = crans * pas
            plafond = self._plafond()
        now = time.time()
        with self._verrou:
            if axe != self._att_axe or continu != self._att_continu:
                self._att_mm = 0.0
                self._att_gen += 1
            self._att_axe, self._att_continu = axe, continu
            self._att_mm = max(-plafond, min(plafond, self._att_mm + d))
            dt = now - self._t_cran
            self._t_cran = now
            self._dt_cran = dt if dt < TAU_MAX_S else None

    def _prendre(self, d, gen):
        """La passerelle prend 'd' mm de la demande ; False si elle a ete annulee
        entre-temps par le fil de la manivelle."""
        with self._verrou:
            if gen != self._att_gen:
                return False
            self._att_mm -= d
            return True

    def service(self):
        """Appele a chaque tour de la boucle de la passerelle, juste avant son
        suivi des jogs. Transforme la demande de la roue en mouvement."""
        br = self.br
        with br.lock:
            with self._verrou:
                d, axe, continu = self._att_mm, self._att_axe, self._att_continu
                gen, dt = self._att_gen, self._dt_cran
                stop, self._att_stop = self._att_stop, False
            ctx = self._ctx
            if ctx is not None and br.jog_ctx is not ctx:
                self._fin_roue()                 # termine, annule ou arret d'urgence
                ctx = None
            if ctx is not None and (ctx["target"] is None or ctx["t_stop"] is not None):
                self._prendre(d, gen)            # annule par gSender (0x85, !) : on laisse finir
                return
            if ctx is not None and stop:
                self._freiner()
            if abs(d) < 1e-9:
                return
            if br.estop_flag or self._usinage_en_cours():
                self._prendre(d, gen)
                if ctx is not None:
                    self._freiner()
                return
            if ctx is not None:
                if axe != self._axe:
                    self._freiner()              # la demande attend l'arret de l'axe precedent
                    return
                if br.planner.empty():
                    return                       # tout est deja dans la carte : on repart apres
                if self._prendre(d, gen):
                    self._ajouter(d, continu, dt)
                return
            # rien en cours : nouveau depart, machine arretee et passerelle libre
            if br.jog_ctx is not None or br.jog_queue or not br.planner.empty():
                return
            if not (br._at_emitted() or br._still(0.3)):
                return
            if self._prendre(d, gen):
                self._demarrer(axe)
                self._ajouter(d, continu, dt)

    def service_erreur(self, e):
        """Erreur imprevue dans service() : on arrete le jog, la passerelle continue."""
        self.log(f"*** erreur du jog a la roue : {e!r} -> jog arrete")
        self._annuler_roue()
        if self.roue_active():
            self.br.jog_cancel()
        self._ctx = None

    def _point(self, pl, i):
        """Ou en est le planificateur : (point mm, vitesse mm/s, sens sur l'axe).
        Appele sous pl.lock."""
        run = pl.run
        if run is not None and not run.done() and pl.last_pt is not None:
            return list(pl.last_pt), pl.v_cur, _signe(run.seg["u"][i])
        if pl.pending:
            s = pl.pending[0]
            return list(s["start"]), pl.v_last, _signe(s["u"][i])
        m = self._machine()
        return [pl.emitted[k] / m["XYZ"[k]][0] for k in range(3)], 0.0, 0

    def _planifier(self, pl, cur, v, sv, cible, vit):
        """Remplace ce qui reste a faire par : point actuel -> cible, en repartant
        de la vitesse actuelle v (aucun arret). Si la cible est derriere, ou trop
        pres pour s'arreter a temps, on freine d'abord puis on revient.
        Appele sous pl.lock, dans le fil de la boucle de la passerelle."""
        i = self._axe
        spu = self._machine()["XYZ"[i]][0]
        a = pl._accel()
        fin_pas = int(round(cible * spu))
        etapes = []                              # positions successives sur l'axe (pas moteur)
        if v > 1e-6:
            frein = v * v / (2.0 * a)
            if (fin_pas / spu - cur[i]) * sv >= 0.98 * frein:
                etapes = [fin_pas]
            else:
                arret_pas = int(round((cur[i] + sv * frein) * spu))
                etapes = [arret_pas] if arret_pas == fin_pas else [arret_pas, fin_pas]
        elif abs(fin_pas / spu - cur[i]) * spu >= 0.5:
            etapes = [fin_pas]
        segs = []
        dep = list(cur)
        for p in etapes:
            arr = list(dep)
            arr[i] = p / spu
            s = pl._prepare({"type": "feed", "start": dep, "end": arr, "vmax": vit, "line": 0})
            if s is not None:
                segs.append(s)
                dep = arr
        pl.pending[:] = segs
        pl.run = None
        pl.carry = 0.0
        # vitesse d'entree : la vitesse actuelle si on continue dans le meme sens
        pl.v_last = v if segs and _signe(segs[0]["u"][i]) == sv else 0.0
        if not segs:
            pl.v_cur = 0.0
        ctx = self._ctx
        ctx["target"][i] = int(round(dep[i] * spu)) if segs else int(round(pl.emitted[i]))
        ctx["deadline"] = time.time() + ROUE_DELAI_S

    def _demarrer(self, axe):
        br = self.br
        m = self._machine()
        br._sync_from_card()
        now = time.time()
        st = br.card.status()
        dep = list(br.interp.mpos)
        ctx = {"t0": now, "deadline": now + ROUE_DELAI_S, "t_stop": None,
               "last_pos": tuple(st["pos"][:3]), "t_moved": now, "kind": "plan",
               "target": [int(round(dep[k] * m["XYZ"[k]][0])) for k in range(3)],
               "roue": axe}
        br.jog_ctx = ctx
        br.state = "Jog"
        self._ctx = ctx
        self._axe = axe
        self._cible = dep[axe] + (self._reste[1] if self._reste[0] == axe else 0.0)
        self._reste = (None, 0.0)
        self._freine = False
        self._depart = dep[axe]
        self._t0 = now
        self._famines0 = br.underruns

    def _ajouter(self, d, continu, dt):
        """Avance la cible de d mm et prolonge le mouvement en cours."""
        br = self.br
        pl = br.planner
        i = self._axe
        nom = "XYZ"[i]
        m = self._machine()
        if continu:
            vmax, _, plafond, tau0 = self._reglage_continu(i)
        else:
            vmax, plafond, tau0 = m[nom][1], self._plafond(), self.lissage
        # roue lente : on etale davantage pour que le mouvement reste continu
        tau = tau0 if dt is None else min(TAU_MAX_S, max(tau0, 1.5 * dt + self.avance_s))
        with pl.lock:
            cur, v, sv = self._point(pl, i)
            ref = cur[i]
            # pas d'emballement : la cible ne s'eloigne jamais de plus de 'plafond'
            # de la position REELLE de la machine -> apres le dernier cran, la
            # machine ne parcourt jamais plus que cette distance
            reel = br.card_mpos()[i]
            cible = max(reel - plafond, min(reel + plafond, self._cible + d))
            if br.homed and br.soft_limits_wanted:
                cible = max(m[nom][3], min(m[nom][4], cible))         # course machine
            self._cible = cible
            vit = max(V_MIN_MM_S, min(vmax, abs(cible - ref) / tau))
            self._planifier(pl, cur, v, sv, cible, vit)
        self._freine = False

    def _freiner(self):
        """Arret en douceur, tout de suite, la ou la deceleration normale mene."""
        if self._ctx is None or self._freine:
            return
        pl = self.br.planner
        i = self._axe
        with pl.lock:
            if not pl.empty():
                cur, v, sv = self._point(pl, i)
                cible = cur[i] + (sv * v * v / (2.0 * pl._accel()) if v > 1e-6 else 0.0)
                self._cible = cible
                self._planifier(pl, cur, v, sv, cible, max(V_MIN_MM_S, v))
        self._freine = True

    def _fin_roue(self):
        br = self.br
        ctx, i = self._ctx, self._axe
        self._ctx = None
        spu = self._machine()["XYZ"[i]][0]
        normal = not self._freine and not br.estop_flag and ctx["target"] is not None
        self._reste = (i, self._cible - round(self._cible * spu) / spu) if normal else (None, 0.0)
        try:
            fait = br.card_mpos()[i] - self._depart
        except Exception:
            return
        fam = br.underruns - self._famines0
        self.log(f"roue {'XYZ'[i]} : {fait:+.3f} mm en {time.time() - self._t0:.1f} s"
                 + (f" - {fam} fois le buffer de la carte s'est vide (a-coups) : augmenter "
                    f"avance_carte_ms dans config_manivelle.json" if fam else ""))

    # ----------------------------------------------------------------- arret d'urgence
    def _arret_urgence(self):
        """Ordre important :
        1. estop_flag leve AVANT tout : la boucle de la passerelle n'envoie plus de
           blocs (et la garde posee par grbl_bridge_manivelle.py rejette ceux qui
           etaient en cours de preparation) ;
        2. arret de la carte par la meme fonction que le bouton de la fenetre ;
        3. second ordre d'arret 0,1 s plus tard, au cas ou des blocs prepares juste
           avant seraient arrives apres le premier ;
        4. surveillance : le journal dit en combien de temps la machine s'est arretee."""
        br = self.br
        t0 = time.time()
        try:
            pos0 = list(br.card.status()["pos"][:3])
        except Exception:
            pos0 = None
        br.estop_flag = True
        self._annuler_roue()
        br.gui_estop()
        br._gui_call(br.send, "ALARM:1")
        br._gui_call(br.send, "[MSG:Arret d'urgence manivelle : $X ou Reset general]")
        self.log("*** ARRET D'URGENCE (bouton manivelle) ***")
        threading.Thread(target=self._suivre_arret, args=(t0, pos0), daemon=True).start()

    def _suivre_arret(self, t0, pos0):
        br = self.br
        time.sleep(0.1)
        try:
            br.card.estop()                      # second ordre d'arret
        except Exception as e:
            self.log(f"second ordre d'arret : erreur carte {e}")
        if pos0 is None:
            return
        # la machine est arretee quand sa position ne change plus pendant 0,15 s
        dern, t_dern = None, time.time()
        while time.time() - t0 < 3.0:
            try:
                p = list(br.card.status()["pos"][:3])
            except Exception:
                return
            if p != dern:
                dern, t_dern = p, time.time()
            elif time.time() - t_dern > 0.15:
                try:
                    from grbl_bridge_eth import MACHINE
                    spu = [MACHINE[a][0] for a in "XYZ"]
                except Exception:
                    spu = [1.0, 1.0, 1.0]
                d = max(abs(dern[i] - pos0[i]) / spu[i] for i in range(3))
                self.log(f"arret d'urgence : machine immobile {1000 * (t_dern - t0):.0f} ms "
                         f"apres l'appui, {d:.2f} mm parcourus depuis l'appui")
                return
            time.sleep(0.01)
        self.log("*** arret d'urgence : la machine BOUGE ENCORE 3 s apres l'appui ! ***")

    # ----------------------------------------------------------------- actions
    def _deverrouiller(self):
        br = self.br
        if br.card_error:
            self.log("erreur carte -> reset general")
            br.request_full_reset()
            return
        if not br.estop_flag:
            return
        with br.lock:
            br.jog_queue.clear()
            br.jog_ctx = None
            br.traj_open = False
            br._reinit_card()
        br.send("[MSG:Caution: Unlocked]")
        self.log("alarme levee (manivelle)")

    def _goto_xy0(self):
        br = self.br
        if self._usinage_en_cours() or br.jog_ctx is not None or br.jog_queue \
                or not br.planner.empty():
            self.log("GOTO XY 0 refuse : machine occupee")
            self._goto = False
            return
        fd = float(self.cfg["vitesse_goto_mm_min"])
        zs = float(self.cfg["z_securite_mm"])
        mp = br.card_mpos()
        z_piece = mp[2] - br.interp.offset[2]
        if z_piece < zs:
            br.jog(f"$J=G90 G21 Z{zs:.3f} F{fd:.0f}", False)
        br.jog(f"$J=G90 G21 X0 Y0 F{fd:.0f}", False)
        if not br.jog_queue and br.jog_ctx is None:
            self._goto = False
        self.log(f"GOTO XY 0 : Z a {max(z_piece, zs):.3f} puis X0 Y0 (piece) a {fd:.0f} mm/min")

    def _mise_a_zero(self, axe):
        br = self.br
        if self._usinage_en_cours() or br.jog_ctx is not None or not br.planner.empty():
            self.log(f"{axe}=0 refuse : machine en mouvement")
            return
        try:
            br._sync_from_card()
            br.interp.parse_and_plan(f"G10 L20 P0 {axe}0")
            self.log(f"origine piece {axe} = position actuelle (G{53 + br.interp.cur_wcs})")
        except Exception as e:
            self.log(f"{axe}=0 impossible : {e}")

    # ----------------------------------------------------------------- ecran
    def _ecran(self):
        br = self.br
        try:
            snap = br.gui_snapshot()
            mp = snap["mpos"]
            wco = snap["wco"]
            piece = [mp[i] - wco[i] for i in range(3)]
            fo, _, so = snap["ov"]
            sp_on, rpm = snap["spindle"]
            avance = br.planner.v_cur * 60.0 if not br._still(0.1) else 0.0
            data = self.dev.proto.ecran(piece, mp, avance, rpm * so if sp_on else 0.0,
                                       fo, so, self.pas_actuel() or 0.0)
        except Exception:
            return
        t0 = time.perf_counter()
        self.dev.afficher(data, self.cfg.get("ecran"))
        dt = time.perf_counter() - t0
        if dt > 0.06 and not self._ecran_lent:
            # pendant l'ecriture de l'ecran la roue n'est pas lue : a signaler une fois
            self._ecran_lent = True
            self.log(f"ecran : ecriture lente ({1000 * dt:.0f} ms) - si la roue repond par "
                     "paquets, le signaler avec cette ligne")


# =============================================================================
# 5. MODE TEST
# =============================================================================
def mode_test(modele):
    m = MODELES[modele]
    print(f"=== Test manivelle : {m['nom']} ===")
    print("Appuie sur chaque bouton, tourne la roue, change le(s) selecteur(s).")
    print("Garde la manivelle eveillee (touche-la toutes les 2-3 s) pour le test d'ecran.")
    print("Ctrl+C pour quitter.\n")
    dev = Peripherique(modele)
    while True:
        try:
            dev.ouvrir()
            break
        except RuntimeError as e:
            print(e, "- nouvel essai dans 2 s")
            time.sleep(2)
    print(f"manivelle ouverte ({len(dev.toutes)} interface(s) HID)")
    for d in hid.enumerate(m["vid"], m["pid"]):
        print(f"  interface {d.get('interface_number')}  usage_page 0x{d.get('usage_page', 0):04X}"
              f"  usage 0x{d.get('usage', 0):04X}")
    print()
    prec = None
    t_ecran = t_combi = 0.0
    combis = dev.combinaisons()
    n_combi = 0
    deja_err = False
    refuses = set()
    try:
        while True:
            t = dev.lire()
            if t is not None:
                b1, b2, sel, crans = t["b1"], t["b2"], t["sel"], t["crans"]
                cle = (b1, b2, sel, t["pas"])
                if cle != prec or crans:
                    brut = " ".join(f"{x:02X}" for x in t["brut"][:9])
                    txt = f"[{brut}]  selecteur {NOMS_SELECTEUR.get(sel, hex(sel))}"
                    if t["pas"] is not None:
                        p = m.get("codes_pas", {}).get(t["pas"])
                        txt += f"  pas 0x{t['pas']:02X}" + (f" ({p:g} mm)" if p else "")
                    for b in (b1, b2):
                        if b:
                            txt += f"  bouton 0x{b:02X} ({m['boutons'].get(b, '?')})"
                    if crans:
                        txt += f"  roue {crans:+d}"
                    print(txt)
                    prec = cle
            if time.time() - t_ecran > ECRAN_PERIODE_S:
                t_ecran = time.time()
                if time.time() - t_combi > DUREE_COMBI_S:
                    t_combi = time.time()
                    n_combi = n_combi % len(combis) + 1
                    while n_combi in refuses and len(refuses) < len(combis):
                        n_combi = n_combi % len(combis) + 1
                    deja_err = False
                    i, typ, lg = combis[n_combi - 1]
                    print(f"--- ecran : essai n°{n_combi} (interface {i}, {typ}, {lg} octets)"
                          f" -> l'ecran doit afficher {n_combi}")
                v = float(n_combi)
                data = dev.proto.ecran([v, v, v], [v, v, v], n_combi, n_combi, 1.0, 1.0, 0.1)
                ok, err = dev.envoyer_ecran(data, *combis[n_combi - 1])
                if not ok and not deja_err:
                    deja_err = True
                    print(f"    essai n°{n_combi} refuse par Windows : {err}")
                    refuses.add(n_combi)
                    if len(refuses) < len(combis):
                        t_combi = 0.0
            time.sleep(0.005)
    except KeyboardInterrupt:
        print("\nfin du test")
    finally:
        dev.fermer()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Manivelle XHC")
    ap.add_argument("--test", action="store_true", help="mode test (defaut)")
    ap.add_argument("--modele", choices=list(MODELES),
                    help="modele a tester (defaut : celui de config_manivelle.json)")
    a = ap.parse_args()
    mode_test(a.modele or charger_cfg()["modele"])

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
grbl_bridge_manivelle.py - Lance la passerelle grbl_bridge_eth.py AVEC la
manivelle XHC (manivelle_xhc.py, reglee par configurer_manivelle.py).

grbl_bridge_eth.py n'est pas modifie : ce lanceur l'importe et lui ajoute
la manivelle. Memes options que la passerelle (--tcp-port, --bind, ...).
Sans manivelle branchee, la passerelle fonctionne normalement ; la manivelle
est detectee des qu'on branche son dongle (recherche toutes les 3 s).

Ce que ce lanceur ajoute a la passerelle :
  - la manivelle (boutons, ecran, jog a la roue en deplacement suivi) ;
  - la garde d'arret d'urgence sur l'envoi des blocs ;
  - une boucle qui ne ralentit plus quand gSender n'est pas connecte
    (avant : 5 tours par seconde au lieu de plusieurs centaines -> a-coups) ;
  - une horloge Windows precise a 1 ms (pauses de 2 ms vraiment de 2 ms).
"""
import sys
import time

import grbl_bridge_eth as gb
from manivelle_xhc import Manivelle

_init_origine = gb.GrblBridge.__init__
_ligne_origine = gb.GrblBridge.handle_line
_arret_origine = gb._shutdown
_blocs_origine = gb.MKXCard.send_blocks
_jog_origine = gb.GrblBridge._jog_service
_alim_origine = gb.GrblBridge.feed_card
_ecoute_origine = gb.EthernetTransport.open_server


def _blocs(self, blocks):
    """Garde d'arret d'urgence : aucun bloc de mouvement ne part vers la carte
    une fois l'arret d'urgence declenche. Sans elle, des blocs prepares par la
    boucle juste avant l'appui pouvaient partir APRES l'ordre d'arret.
    Le verrou de la carte rend la verification et l'envoi indivisibles."""
    with self._lock:
        bloque = getattr(self, "bloque", None)
        if bloque is not None and bloque():
            return None
        return _blocs_origine(self, blocks)


def _init(self, *args, **kwargs):
    _init_origine(self, *args, **kwargs)
    self.card.bloque = lambda: self.estop_flag
    self.t_last_gcode = 0.0
    self.manivelle = Manivelle(self)
    self.manivelle.demarrer()


def _ligne(self, line):
    # toute ligne qui n'est pas une commande $ = programme en cours (usinage)
    s = line.strip()
    if s and not s.startswith("$"):
        m = getattr(self, "manivelle", None)
        if m is not None and m.roue_active():
            # comme grbl : pas de G-code pendant un jog (la position de depart
            # du G-code serait fausse tant que la roue deplace la machine)
            self.log(f"G-code refuse pendant le jog a la roue : {s}")
            self.send("error:9")
            return
        self.t_last_gcode = time.time()
    return _ligne_origine(self, line)


def _jog(self):
    """Suivi des jogs : la roue de la manivelle est servie juste avant, dans le
    meme fil que le planificateur."""
    m = getattr(self, "manivelle", None)
    if m is not None:
        try:
            m.service()
        except Exception as e:
            m.service_erreur(e)
    return _jog_origine(self)


def _alim(self):
    """Pendant un jog a la roue, la carte garde moins de blocs d'avance : la
    machine reagit plus vite a la roue (reglage avance_carte_ms)."""
    m = getattr(self, "manivelle", None)
    if m is None or not m.roue_active():
        return _alim_origine(self)
    normal = gb.JOG_LOOKAHEAD
    gb.JOG_LOOKAHEAD = m.avance_blocs
    try:
        return _alim_origine(self)
    finally:
        gb.JOG_LOOKAHEAD = normal


def _ecoute(self):
    """Attente de gSender sans bloquer la boucle. Avant : sans client connecte,
    chaque tour de boucle attendait 0,2 s une connexion -> carte alimentee
    5 fois par seconde seulement, jogs de la fenetre et de la manivelle haches."""
    _ecoute_origine(self)
    self.srv.settimeout(0.0)


def _arret(bridge, card, transport):
    m = getattr(bridge, "manivelle", None)
    if m is not None:
        m.arreter()
    _arret_origine(bridge, card, transport)


def _horloge_precise():
    """Windows : sans cela, time.sleep(0.002) peut durer 15 ms (anciens Python)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.winmm.timeBeginPeriod(1)
    except Exception:
        pass


gb.MKXCard.send_blocks = _blocs
gb.GrblBridge.__init__ = _init
gb.GrblBridge.handle_line = _ligne
gb.GrblBridge._jog_service = _jog
gb.GrblBridge.feed_card = _alim
gb.EthernetTransport.open_server = _ecoute
gb._shutdown = _arret

if __name__ == "__main__":
    _horloge_precise()
    gb.main()

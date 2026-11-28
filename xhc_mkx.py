#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
xhc_mkx.py - Outil de test du protocole USB de la carte XHC MKX (pilote NcUsbPod.dll v2.59.3)

Protocole reconstitué par décompilation de NcUsbPod.dll (aucune capture USB).
But : valider le protocole sur la machine réelle, sans Mach3, avant d'écrire la passerelle grbl.

Installation (Windows 10/11) :
    pip install hidapi
Mach3 DOIT être fermé (il garde la carte ouverte).

Commandes :
    python xhc_mkx.py list                  -> liste les interfaces HID de la carte
    python xhc_mkx.py status                -> affiche l'état en continu (lecture seule, sans risque)
    python xhc_mkx.py status keep           -> idem + trame d'entretien toutes les 150 ms
    python xhc_mkx.py outputs 0xFFFE        -> écrit le masque des sorties (commande 0xAF)
    python xhc_mkx.py short X -10 20 keep   -> mouvement court, entretien seul : délai de démarrage ?
    python xhc_mkx.py short X -10 20 end    -> idem avec 0x03 juste après les blocs
    python xhc_mkx.py reset                 -> envoie 0xCA (efface le flag 0x02 ?)
    python xhc_mkx.py jog X 5 0.5           -> jog axe X à 5 mm/s pendant 0,5 s (commande 0x3F/0x6A/0xC9)
    python xhc_mkx.py jog X 5 2 nokeep      -> idem 2 s SANS trame d'entretien (la carte s'arrête après ~500 ms)
    python xhc_mkx.py blocks X 100 250      -> 250 blocs de 100 pas sur X : mesure la période d'un bloc

Paramètres machine : à adapter dans MACHINE ci-dessous (repris de ta config Mach3 > Motor Tuning).

SÉCURITÉ : les commandes jog/blocks font bouger la machine. Arrêt d'urgence à portée de main,
axes loin des butées, broche arrêtée. Utilisation à tes risques.
"""
import struct
import sys
import time

try:
    import hid  # pip install hidapi
except ImportError:
    sys.exit("Module 'hid' absent : pip install hidapi")

VID, PID = 0x10CE, 0xEB73

# --- À adapter : valeurs de Mach3 (Config > Motor Tuning), unités = mm ------------------
MACHINE = {
    #       pas/mm   vitesse mm/s   accél mm/s²
    "X": (640.0, 50.0, 100.0),     # valeurs du profil Mach3 EKO_6040_Mill
    "Y": (640.0, 50.0, 100.0),
    "Z": (640.0, 50.0, 100.0),
    "A": (0.0, 0.0, 0.0),
    "B": (0.0, 0.0, 0.0),
    "C": (0.0, 0.0, 0.0),
}
AXES = "XYZABC"

# --- Codes de commande (premier octet de la charge utile) --------------------------------
CMD_INIT = 0x04  # envoyé juste après l'ouverture USB
CMD_END_TRAJ = 0x03  # fin de trajectoire / vidage
CMD_FREQ = 0x0B  # période + fréquence max
CMD_INPUT_CFG2 = 0x19  # config broches index/sonde... (non utilisé ici)
CMD_JOG_PARAMS = 0x3F  # paramètres d'axe avant jog/homing/sonde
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
FLAG_0x80 = 0x80


class MKX:
    def __init__(self):
        self.h_out = None   # interface mi_01 : rapports de sortie (51 octets)
        self.h_in = None    # interface mi_00 : rapports d'entrée (39 octets)
        self.h_feat = None  # interface mi_00 : rapport feature n°6 (5 octets) = accusé
        self.seq = 0

    # ------------------------------------------------------------------ ouverture
    @staticmethod
    def list():
        return hid.enumerate(VID, PID)

    def open(self):
        devs = self.list()
        if not devs:
            raise RuntimeError("Carte XHC (10CE:EB73) introuvable. Mach3 est-il fermé ?")
        mi0 = [d for d in devs if d.get("interface_number") == 0]
        mi1 = [d for d in devs if d.get("interface_number") == 1]
        if not mi1:
            raise RuntimeError("Interface mi_01 (sortie) introuvable")
        self.h_out = hid.device()
        self.h_out.open_path(mi1[0]["path"])
        # Sur mi_00, Windows peut exposer 1 ou 2 collections : l'une avec le feature
        # de 5 octets, l'autre avec l'entrée de 39 octets (cf. HidP_GetCaps dans le DLL).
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
            self.h_in = self.h_feat  # une seule collection : même handle
        if self.h_feat is None:
            self.h_feat = self.h_in
        self.h_in.set_nonblocking(0)

    def close(self):
        for h in {id(x): x for x in (self.h_out, self.h_in, self.h_feat) if x}.values():
            try:
                h.close()
            except Exception:
                pass

    # ------------------------------------------------------------------ émission
    def send_payload(self, payload: bytes, retry=False):
        """Trame de sortie : [0x00 ID][seq][48 octets][checksum] = 51 octets."""
        assert len(payload) <= 48
        payload = payload.ljust(48, b"\0")
        if not retry:
            self.seq = (self.seq + 1) & 0xFF
            if self.seq == 0xA5:          # 0xA5 est sauté par le DLL
                self.seq = 0xA6
        cks = (self.seq + sum(payload)) & 0xFF
        frame = bytes([0x00, self.seq]) + payload + bytes([cks])
        n = self.h_out.write(frame)
        if n < 0:
            raise IOError("Échec écriture HID")
        return self.read_ack()

    def read_ack(self):
        """Feature n°6 lu après chaque écriture : [6][0xAA|0xCC][buf_lo][buf_hi][flags].
        Remplissage en little-endian (vérifié : jog -> octets 01 00 = 1)."""
        r = self.h_feat.get_feature_report(6, 5)
        if len(r) < 5 or r[1] not in (0xAA, 0xCC):
            return None
        self.t_last_tx = time.time()
        return {"ack": r[1], "buffer": r[2] | (r[3] << 8), "flags": r[4]}

    def keepalive(self, period=0.15):
        """Chien de garde de la carte : ~500 ms sans trame -> arrêt + flag 0x02.
        On renvoie une trame anodine (sorties inchangées) si rien n'est parti depuis `period`."""
        if time.time() - getattr(self, "t_last_tx", 0) > period:
            return self.cmd(CMD_OUTPUTS, [0, getattr(self, "outputs", 0xEFFF), 0])

    def cmd(self, code, p=None):
        """Trame de commande : [code][p0..p9 int32 little-endian]."""
        p = list(p or []) + [0] * 10
        payload = bytes([code]) + struct.pack("<10i", *[int(v) for v in p[:10]])
        return self.send_payload(payload)

    def send_blocks(self, blocks):
        """blocks : liste de (ligne, [d0..d5]) ; 3 blocs de 16 octets par trame."""
        acks = []
        for i in range(0, len(blocks), 3):
            payload = b""
            for line, d in blocks[i:i + 3]:
                payload += bytes([BLOCK_TAG, (line >> 16) & 0xFF, line & 0xFF, (line >> 8) & 0xFF])
                payload += struct.pack("<6h", *d)
            acks.append(self.send_payload(payload))
        return acks

    # ------------------------------------------------------------------ réception
    def read_status(self, timeout_ms=200):
        r = self.h_in.read(64, timeout_ms)
        if not r:
            return None
        b = list(r)
        if len(b) == 38:          # hidapi retire l'ID de rapport 0
            b = [0] + b
        if len(b) < 39 or b[1] != 0xC9:
            return {"raw": bytes(b).hex(), "valid": False}
        cks_ok = (sum(b[1:38]) & 0xFF) == b[38]
        pos = [struct.unpack(">i", bytes(b[6 + 4 * i:10 + 4 * i]))[0] for i in range(6)]
        st = {
            "valid": cks_ok,
            "flags": b[2],
            "line": (b[3] << 16) | (b[4] << 8) | b[5],
            "pos": pos,
            "inputs": ((b[32] << 8) | b[33]) if (b[30], b[31]) == (0xAB, 0xAC) else None,
            "spindle_raw": (b[34] << 8) | b[35],
            "buffer": (b[36] << 8) | b[37],
        }
        return st

    # ------------------------------------------------------------------ séquences
    def configure(self, period_ms=4):
        """Séquence d'init inspirée de InitControl/Reset du DLL (sans entrées câblées)."""
        spu = [MACHINE[a][0] for a in AXES]
        vel = [MACHINE[a][1] for a in AXES]
        acc = [MACHINE[a][2] for a in AXES]
        # Le DLL répond au flag 0x02 par un Reset = 0xCA (Slave0..2 = 3) puis toute la config.
        self.cmd(CMD_RESET, [0, 3, 3, 3])
        time.sleep(0.1)
        self.cmd(CMD_INIT)
        rates = [s * v for s, v in zip(spu, vel)]
        fmax = int(max(rates))
        fmax_ab = int(max(rates[2:]))
        table = [15000, 28000, 45000, 85000, 150000, 250000, 350000, 2500000]
        idx = next((i for i, t in enumerate(table) if fmax <= t), 7)
        self.cmd(CMD_FREQ, [0, period_ms, idx, max(1, fmax // 1000), 12, max(1, fmax_ab // 1000), 0])
        # Aucune entrée affectée : pas de fin de course/homing/E-stop gérés par la carte.
        self.cmd(CMD_INPUT_CFG, [0, 0, 0, 0, 0, 0, 0])
        self.cmd(CMD_SET_POS, [0, 0, 0, 0, 0, 0, 0, 0])
        self.cmd(CMD_SOFTLIM_MIN, [0, 0, 0, 0, 0, 0, 0, 0])   # p7=0 : limites logicielles off
        self.cmd(CMD_SOFTLIM_MAX, [0, 0, 0, 0, 0, 0, 0, 0])
        self.cmd(CMD_VELOCITY, [0] + [int(v) for v in vel])
        self.cmd(CMD_STEPS_UNIT, [0] + [int(s) for s in spu] + [0])
        self.cmd(CMD_BACKLASH, [0, 0, 0, 0, 0, 0, 0, 0])      # p0=0 : rattrapage de jeu off
        self.cmd(CMD_ACCEL, [0] + [int(a) for a in acc])
        self.outputs = 0xEFFF
        self.cmd(CMD_OUTPUTS, [0, self.outputs, 0])            # valeur initiale du DLL
        return self.fresh_status()

    def fresh_status(self, drain_s=0.15):
        """Vide les rapports en attente (sinon on lit un état périmé) et rend le plus récent."""
        last = None
        t_end = time.time() + drain_s
        while time.time() < t_end:
            if getattr(self, "outputs", None) is not None:
                self.keepalive()
            st = self.read_status(20)
            if st and st.get("valid"):
                last = st
        return last


class Logger:
    """Journal CSV horodaté de tous les rapports d'état reçus (xhc_log.csv)."""
    def __init__(self, name="test"):
        path = f"xhc_log_{name}_{time.strftime('%H%M%S')}.csv"
        self.path = path
        self.f = open(path, "w", encoding="utf-8")
        self.t0 = time.perf_counter()
        self.f.write("t_ms;evt;flags;buf;ligne;X;Y;Z;A;B;C\n")

    def status(self, st):
        if st and st.get("valid"):
            p = ";".join(str(v) for v in st["pos"])
            self.f.write(f"{1000 * (time.perf_counter() - self.t0):.1f};st;0x{st['flags']:02X};"
                         f"{st['buffer']};{st['line']};{p}\n")

    def event(self, txt):
        self.f.write(f"{1000 * (time.perf_counter() - self.t0):.1f};{txt}\n")

    def close(self):
        self.f.close()


def fmt_status(st):
    if st is None:
        return "(pas de rapport)"
    if not st.get("valid"):
        return f"rapport invalide : {st.get('raw')}"
    fl = st["flags"]
    names = [n for bit, n in ((FLAG_MOVING, "MOUVEMENT"), (FLAG_0x80, "0x80"), (FLAG_BUF_FULL, "BUFFER_PLEIN"),
                              (FLAG_RESET, "RESET"), (0x08, "b3"), (0x04, "b2"),
                              (FLAG_ERROR, "0x02"), (0x01, "b0")) if fl & bit]
    inp = "----" if st["inputs"] is None else f"{st['inputs']:016b}"
    pos = " ".join(f"{a}={p:>9d}" for a, p in zip(AXES, st["pos"]))
    return (f"flags=0x{fl:02X} {','.join(names) or '-':<22} buf={st['buffer']:>3} ligne={st['line']:>6} "
            f"entrées={inp} broche={st['spindle_raw']:>5} | {pos}")


def confirm(msg):
    if input(f"{msg}\nLa machine va bouger. Taper OUI pour continuer : ").strip() != "OUI":
        sys.exit("Annulé.")


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    action = sys.argv[1].lower()

    if action == "list":
        for d in MKX.list():
            print(f"mi_{d.get('interface_number'):02d} usage_page=0x{d.get('usage_page', 0):04X} "
                  f"usage=0x{d.get('usage', 0):04X} path={d['path']}")
        return

    m = MKX()
    m.open()
    try:
        if action == "status":
            print("Ctrl+C pour quitter. Actionne un fin de course / une entrée pour voir les bits bouger.")
            keep = len(sys.argv) > 2 and sys.argv[2].lower() == "keep"
            while True:
                if keep:
                    m.outputs = 0xEFFF
                    m.keepalive()
                print("\r" + fmt_status(m.read_status()), end="", flush=True)

        elif action == "outputs":
            mask = int(sys.argv[2], 0)
            print("ack:", m.cmd(CMD_OUTPUTS, [0, mask, 0]))

        elif action == "jog":
            axis = AXES.index(sys.argv[2].upper())
            speed = float(sys.argv[3])          # mm/s, signe = sens
            dur = float(sys.argv[4]) if len(sys.argv) > 4 else 0.5
            spu, _, acc = MACHINE[AXES[axis]]
            confirm(f"Jog {AXES[axis]} à {speed} mm/s pendant {dur} s")
            keep = not (len(sys.argv) > 5 and sys.argv[5].lower() == "nokeep")
            log = Logger("jog_keep" if keep else "jog")
            st0 = m.configure()
            log.event("config")
            log.status(st0)
            print("État après config : " + fmt_status(st0))
            T = 0.004
            m.cmd(CMD_JOG_PARAMS, [0, axis, int(acc), int(acc * spu * T * T), int(spu)])
            target = 99999999 if speed > 0 else -99999999
            v = max(1, int(abs(speed) + 0.5)) * (1 if speed > 0 else -1)
            m.cmd(CMD_JOG_START, [0, axis, v, target])
            log.event("jog_start")
            t0 = time.time()
            t_keep = t0
            while time.time() - t0 < dur:
                st = m.read_status(50)
                log.status(st)
                print("\r" + fmt_status(st), end="", flush=True)
                if keep and time.time() - t_keep > 0.1:
                    ack = m.keepalive(0.1)
                    log.event(f"keepalive ack={ack}")
                    t_keep = time.time()
            m.cmd(CMD_JOG_STOP, [0, axis])
            log.event("jog_stop")
            t0 = time.time()
            st = None
            while time.time() - t0 < 1.0:      # on suit la décélération et les flags après l'arrêt
                if keep:
                    m.keepalive()
                s = m.read_status(50)
                log.status(s)
                st = s or st
            log.close()
            print("\nÉtat 1 s après l'arrêt : " + fmt_status(st))
            print("Journal détaillé : " + log.path)

        elif action == "short":
            # Mouvement court : quand la carte démarre-t-elle ? mode "keep" (entretien seul) ou "end" (0x03)
            axis = AXES.index(sys.argv[2].upper())
            steps = int(sys.argv[3])
            count = int(sys.argv[4])
            mode = sys.argv[5].lower() if len(sys.argv) > 5 else "keep"
            confirm(f"Mouvement court : {count} blocs de {steps} pas sur {AXES[axis]}, mode {mode}")
            log = Logger(f"short_{mode}")
            st0 = m.configure()
            log.event("config")
            log.status(st0)
            p0 = st0["pos"][axis] if st0 else 0
            blocks = [(i + 1, [steps if a == axis else 0 for a in range(6)]) for i in range(count)]
            m.send_blocks(blocks)
            t_sent = time.perf_counter()
            log.event("blocs_envoyes")
            if mode == "end":
                m.cmd(CMD_END_TRAJ)
                log.event("end_traj")
            t_move = None
            st = st0
            while time.perf_counter() - t_sent < 3.0:
                m.keepalive()
                s = m.read_status(10)
                if s and s.get("valid"):
                    st = s
                    log.status(st)
                    if t_move is None and st["pos"][axis] != p0:
                        t_move = time.perf_counter()
                        log.event("debut_mouvement")
            log.close()
            moved = st["pos"][axis] - p0
            print(f"Parcouru {moved} / {steps * count} pas")
            if t_move:
                print(f"Démarrage {1000 * (t_move - t_sent):.0f} ms après l'envoi des blocs")
            else:
                print("La carte n'a pas démarré en 3 s")
            print("État final : " + fmt_status(st))
            print("Journal détaillé : " + log.path)

        elif action == "reset":
            print("ack:", m.cmd(CMD_RESET, [0, 3, 3, 3]))
            time.sleep(0.3)
            print(fmt_status(m.fresh_status()))

        elif action == "blocks":
            axis = AXES.index(sys.argv[2].upper())
            steps = int(sys.argv[3])            # pas par bloc
            count = int(sys.argv[4])            # nombre de blocs
            total = steps * count
            confirm(f"{count} blocs de {steps} pas sur {AXES[axis]} (= {total} pas)")
            log = Logger("blocks")
            st0 = m.configure()
            log.event("config")
            log.status(st0)
            print("État après config : " + fmt_status(st0))
            p0 = st0["pos"][axis] if st0 else 0
            blocks = [(i + 1, [steps if a == axis else 0 for a in range(6)]) for i in range(count)]

            def feed(sent, upto):
                """Envoie des trames jusqu'à ce que la carte annonce >= upto blocs en attente."""
                while sent < len(blocks):
                    ack = m.send_blocks(blocks[sent:sent + 3])[-1]
                    sent += 3
                    if ack is None:
                        log.event("ack_invalide")
                    elif ack["buffer"] >= upto:
                        break
                return sent

            samples = []          # (t, position relative)
            underruns = 0
            err_at = None
            t_start = time.perf_counter()
            sent = feed(0, 100)   # pré-remplissage, sans lecture intermédiaire
            log.event(f"prefill sent={sent}")
            deadline = time.perf_counter() + count * 0.010 + 3.0
            st = st0
            prev_moved = None
            while time.perf_counter() < deadline:
                m.keepalive()
                s = m.read_status(5)
                if s and s.get("valid"):
                    st = s
                    log.status(st)
                    moved = st["pos"][axis] - p0
                    samples.append((time.perf_counter(), moved))
                    if st["flags"] & FLAG_ERROR and err_at is None:
                        err_at = (moved, st["line"], st["buffer"])
                        log.event("flag_0x02")
                    # vrai vidage = buffer 0 ET plus de mouvement (des 0 isolés apparaissent en marche)
                    if sent < len(blocks) and st["buffer"] == 0 and moved == prev_moved:
                        underruns += 1
                        log.event("buffer_vide")
                    prev_moved = moved
                    if sent < len(blocks) and st["buffer"] < 100:
                        sent = feed(sent, 110)
                    print("\r" + fmt_status(st), end="", flush=True)
                    if sent >= len(blocks) and moved == total:
                        break
            m.cmd(CMD_END_TRAJ)            # seulement une fois tout exécuté
            log.event("end_traj")
            st_end = m.fresh_status(0.3)
            log.status(st_end)
            log.close()
            print("\nÉtat final : " + fmt_status(st_end))
            moved = (st_end or st)["pos"][axis] - p0
            print(f"Parcouru {moved} / {total} pas ; buffer vidé avant la fin : {underruns} fois")
            if err_at:
                print(f"Flag 0x02 apparu à {err_at[0]} pas, ligne {err_at[1]}, buffer {err_at[2]}")
            # Période = pas par bloc / vitesse mesurée entre 20 % et 80 % de la course
            mid = [(t, p) for t, p in samples if 0.2 * abs(total) <= abs(p) <= 0.8 * abs(total)]
            if len(mid) >= 2 and mid[-1][0] > mid[0][0]:
                speed = (mid[-1][1] - mid[0][1]) / (mid[-1][0] - mid[0][0])
                print(f"Vitesse mesurée {speed:.0f} pas/s -> période ≈ {1000 * steps / speed:.3f} ms/bloc")
            else:
                print("Pas assez de points pour mesurer la période.")
            print(f"Durée totale {time.perf_counter() - t_start:.2f} s. Journal détaillé : " + log.path)
        else:
            sys.exit(__doc__)
    except KeyboardInterrupt:
        print()
    finally:
        m.close()


if __name__ == "__main__":
    main()

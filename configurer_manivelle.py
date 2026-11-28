#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
configurer_manivelle.py - Fenetre de configuration de la manivelle XHC.

Choix du modele, role de chaque bouton, pas de la roue, reglages du GOTO XY 0.
Ecrit config_manivelle.json, lu par manivelle_xhc.py (et donc par la
passerelle au prochain lancement). Bouton "Tester" : ouvre le mode test du
modele choisi dans une console a part, pour lire les codes des boutons.
"""
import os
import subprocess
import sys

try:
    import tkinter as tk
    from tkinter import messagebox, ttk
except ImportError:
    sys.exit("Tkinter absent : activez l'option Tcl/Tk de l'installateur Python")

import manivelle_xhc as mx

ICI = os.path.dirname(os.path.abspath(__file__))
AUCUN = "(aucun)"


def liste_mm(texte):
    """'0.01 / 0,1 ; 1 / continu' -> [0.01, 0.1, 1.0, "continu"]"""
    morceaux = texte.replace(",", ".").replace(";", " ").replace("/", " ").split()
    valeurs = []
    for m in morceaux:
        if m.lower().startswith("c"):
            valeurs.append(mx.CONTINU)
        else:
            v = float(m)
            if v <= 0:
                raise ValueError
            valeurs.append(v)
    if not valeurs:
        raise ValueError
    return valeurs


def texte_mm(valeurs):
    return " / ".join(mx.CONTINU if v == mx.CONTINU else f"{float(v):g}"
                      for v in mx.lire_pas(valeurs, []))


# =============================================================================
# Dessins des manivelles (simplifies, pour reconnaitre son modele)
# Une vraie photo peut les remplacer : images/<modele>.png a cote du script.
# =============================================================================
L_DESSIN, H_DESSIN = 150, 230
COUL = {"corps": "#33373d", "bord": "#1d2024", "ecran": "#b9d4a8", "ecran_txt": "#4a6040",
        "rouge": "#d6453d", "jaune": "#e3b72f", "bleu": "#3d86d6", "vert": "#45a35a",
        "roue": "#26292d", "cran": "#8a9099", "cable": "#202326", "dongle": "#9aa3ad"}


def _arrondi(cv, x0, y0, x1, y1, r, **kw):
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1,
           x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return cv.create_polygon(pts, smooth=True, **kw)


def _bouton_rotatif(cv, cx, cy, r, texte):
    cv.create_oval(cx - r, cy - r, cx + r, cy + r, fill="#111", outline=COUL["cran"])
    cv.create_line(cx, cy, cx, cy - r + 2, fill="white", width=2)
    cv.create_text(cx, cy + r + 7, text=texte, fill="#d8dde3", font=("TkDefaultFont", 7))


def dessiner(cv, dessin):
    cv.delete("all")
    filaire = dessin == "lhb04b"
    x0, x1 = 30, 120
    if filaire:                                   # cable qui sort par le bas
        cv.create_line(75, 214, 75, 222, 95, 228, 140, 226, smooth=True,
                       fill=COUL["cable"], width=5)
    _arrondi(cv, x0, 6, x1, 216, 14, fill=COUL["corps"], outline=COUL["bord"], width=2)
    cv.create_rectangle(x0 + 8, 16, x1 - 8, 48, fill=COUL["ecran"], outline=COUL["bord"])
    for k, y in enumerate((22, 30, 38)):          # lignes de l'ecran
        cv.create_text(x0 + 14, y + 2, text="XYZ"[k], anchor="w",
                       fill=COUL["ecran_txt"], font=("TkFixedFont", 6))
        cv.create_line(x0 + 24, y + 2, x1 - 14, y + 2, fill=COUL["ecran_txt"], dash=(2, 2))
    # clavier
    if dessin == "hb04":
        rangs, cols, y_cl = 5, 4, 56
        couleurs = [["rouge", "jaune", None, None], ["jaune", "vert", "bleu", "bleu"],
                    ["bleu", "bleu", "bleu", "bleu"], ["jaune", "bleu", "bleu", "bleu"],
                    ["rouge", "rouge", "bleu", "bleu"]]
    else:
        rangs, cols, y_cl = 4, 4, 58
        couleurs = [["rouge", "rouge", "vert", "bleu"], ["bleu", "bleu", "bleu", "bleu"],
                    ["bleu", "bleu", "bleu", "bleu"], ["jaune", "bleu", "bleu", "bleu"]]
    lk, hk, ek = 16, 9, 4
    xk = (x0 + x1 - cols * lk - (cols - 1) * ek) / 2
    for r in range(rangs):
        for c in range(cols):
            coul = couleurs[r][c]
            if coul is None:
                continue
            x = xk + c * (lk + ek)
            y = y_cl + r * (hk + ek)
            cv.create_rectangle(x, y, x + lk, y + hk, fill=COUL[coul], outline="")
    y_fin = y_cl + rangs * (hk + ek)
    # selecteurs
    if dessin == "hb04":
        _bouton_rotatif(cv, x1 - 22, y_fin + 12, 8, "axe")
    else:
        _bouton_rotatif(cv, x0 + 24, y_fin + 14, 9, "axe")
        _bouton_rotatif(cv, x1 - 24, y_fin + 14, 9, "pas")
    # roue
    cy = 178
    cv.create_oval(75 - 30, cy - 30, 75 + 30, cy + 30, fill=COUL["roue"], outline=COUL["cran"])
    import math
    for k in range(24):
        a = 2 * math.pi * k / 24
        cv.create_line(75 + 26 * math.cos(a), cy + 26 * math.sin(a),
                       75 + 29 * math.cos(a), cy + 29 * math.sin(a), fill=COUL["cran"])
    cv.create_oval(75 - 4, cy - 18, 75 + 4, cy - 10, fill="#555", outline="")
    if not filaire:                               # dongle USB sans fil
        _arrondi(cv, 124, 190, 146, 204, 4, fill=COUL["dongle"], outline=COUL["bord"])
        cv.create_rectangle(140, 194, 148, 200, fill="#c9ced4", outline=COUL["bord"])
        cv.create_text(134, 211, text="dongle", fill="#555", font=("TkDefaultFont", 7))
        for k in range(3):                        # ondes radio
            cv.create_arc(116 - 4 * k, 176 - 4 * k, 128 + 4 * k, 188 + 4 * k, start=20,
                          extent=50, style="arc", outline="#7c8590")


class Choix(ttk.Frame):
    """Cartes cliquables, une par modele : dessin (ou photo), nom, reperes, etat."""

    def __init__(self, parent, var, au_choix=None, echelle=1.0):
        super().__init__(parent)
        self.echelle = echelle
        self.var = var
        self.au_choix = au_choix
        self.cartes = {}
        self._photos = {}
        for i, (cle, m) in enumerate(mx.MODELES.items()):
            carte = tk.Frame(self, highlightthickness=3, bd=0, cursor="hand2")
            carte.grid(row=0, column=i, padx=4, sticky="n")
            lw, hw = int(L_DESSIN * echelle), int(H_DESSIN * echelle)
            cv = tk.Canvas(carte, width=lw, height=hw, highlightthickness=0, bg="#eef0f2")
            cv.pack()
            photo = self._photo(cle)
            if photo is not None:
                cv.create_image(lw // 2, hw // 2, image=photo)
            else:
                dessiner(cv, m.get("dessin", "hb04"))
                if echelle != 1.0:
                    cv.scale("all", 0, 0, echelle, echelle)
            tk.Label(carte, text=m["court"], font=("TkDefaultFont", 9, "bold")).pack()
            tk.Label(carte, text=m["reperes"], font=("TkDefaultFont", 8),
                     justify="center").pack()
            tk.Label(carte, text="teste" if m["teste"] else "non teste",
                     fg="#0a7d28" if m["teste"] else "#b06000",
                     font=("TkDefaultFont", 8, "bold")).pack(pady=(0, 3))
            for w in [carte] + carte.winfo_children():
                w.bind("<Button-1>", lambda e, c=cle: self.choisir(c))
            self.cartes[cle] = carte
        self.var.trace_add("write", lambda *a: self._surligner())
        self._surligner()

    def _photo(self, cle):
        chemin = os.path.join(ICI, "images", cle + ".png")
        if not os.path.exists(chemin):
            return None
        try:
            img = tk.PhotoImage(file=chemin)
            lw, hw = int(L_DESSIN * self.echelle), int(H_DESSIN * self.echelle)
            f = max(1, -(-img.width() // lw), -(-img.height() // hw))
            img = img.subsample(f)
        except tk.TclError:
            return None
        self._photos[cle] = img
        return img

    def choisir(self, cle):
        if self.var.get() != cle:
            self.var.set(cle)
            if self.au_choix:
                self.au_choix()

    def _surligner(self):
        for cle, carte in self.cartes.items():
            coul = "#1f6fd0" if cle == self.var.get() else "#d0d4d9"
            carte.configure(highlightbackground=coul, highlightcolor=coul)


def lancer_test(cle, parent=None):
    script = os.path.join(ICI, "manivelle_xhc.py")
    cmd = [sys.executable.replace("pythonw", "python"), script, "--test", "--modele", cle]
    try:
        if os.name == "nt":
            subprocess.Popen(cmd, cwd=ICI, creationflags=subprocess.CREATE_NEW_CONSOLE)
        else:
            subprocess.Popen(cmd, cwd=ICI)
        return True
    except OSError as e:
        messagebox.showerror("Test", f"Impossible de lancer le test : {e}", parent=parent)
        return False


class FenetreTest:
    """Petite fenetre du test : on choisit sa manivelle puis on lance le test."""

    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Test de la manivelle XHC")
        self.root.resizable(False, False)
        ttk.Label(self.root, text="Quelle est ta manivelle ?", font=("TkDefaultFont", 11, "bold"),
                  padding=(8, 8, 8, 2)).grid(row=0, column=0, sticky="w")
        self.var = tk.StringVar(value=mx.charger_cfg()["modele"])
        Choix(self.root, self.var).grid(row=1, column=0, padx=8, pady=4)
        f = ttk.Frame(self.root, padding=8)
        f.grid(row=2, column=0, sticky="we")
        ttk.Label(f, text="Passerelle arretee et Mach3 ferme pendant le test.").pack(side="left")
        ttk.Button(f, text="Lancer le test", command=self.lancer).pack(side="right")

    def lancer(self):
        if lancer_test(self.var.get(), self.root):
            self.root.after(300, self.root.destroy)

    def run(self):
        self.root.mainloop()


class Fenetre:
    def __init__(self):
        self.cfg = mx.charger_cfg()
        self.root = tk.Tk()
        self.root.title("Configuration de la manivelle XHC")
        self.root.resizable(False, False)
        st = ttk.Style()
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure("Ok.TLabel", foreground="#0a7d28")
        st.configure("Warn.TLabel", foreground="#b06000")
        st.configure("Titre.TLabel", font=("TkDefaultFont", 10, "bold"))

        # ---- modele
        f = ttk.LabelFrame(self.root, text="Modele de manivelle (clique sur la tienne)", padding=6)
        f.grid(row=0, column=0, sticky="we", padx=8, pady=(8, 4))
        self.var_modele = tk.StringVar(value=self.cfg["modele"])
        f.grid(columnspan=2)
        Choix(f, self.var_modele, self.modele_change, echelle=0.72).grid(row=0, column=0, rowspan=3,
                                                                          sticky="n")
        self.lbl_teste = ttk.Label(f, text="")
        self.lbl_teste.grid(row=0, column=1, sticky="nw", padx=(10, 0), pady=(4, 0))
        self.lbl_rem = ttk.Label(f, text="", wraplength=250, justify="left")
        self.lbl_rem.grid(row=1, column=1, sticky="nw", padx=(10, 0))

        # ---- boutons
        f = ttk.LabelFrame(self.root, text="Role des boutons (on peut aussi taper un code, ex. 0x12)",
                           padding=6)
        f.grid(row=1, column=0, sticky="nsew", padx=(8, 4), pady=4)
        self.var_fn = {}
        self.cb_fn = {}
        for r, (cle, nom) in enumerate(mx.FONCTIONS):
            style = "Titre.TLabel" if cle == "arret_urgence" else "TLabel"
            ttk.Label(f, text=nom, style=style).grid(row=r, column=0, sticky="w", padx=(0, 8))
            v = tk.StringVar()
            c = ttk.Combobox(f, textvariable=v, width=28)
            c.grid(row=r, column=1, sticky="w", pady=1)
            self.var_fn[cle] = v
            self.cb_fn[cle] = c

        # ---- roue et GOTO
        f = ttk.LabelFrame(self.root, text="Roue et deplacements", padding=6)
        f.grid(row=1, column=1, sticky="nsew", padx=(4, 8), pady=4)
        self.var_pas = tk.StringVar()
        self.var_rapide = tk.StringVar()
        self.var_zs = tk.StringVar()
        self.var_vg = tk.StringVar()
        self.var_vc = tk.StringVar()
        lignes = (("Pas precis (mm)", self.var_pas),
                  ("Pas rapides (mm)", self.var_rapide),
                  ("Vitesse continu (mm/min)", self.var_vc),
                  ("Z de securite GOTO (mm)", self.var_zs),
                  ("Vitesse GOTO XY 0 (mm/min)", self.var_vg))
        for r, (txt, v) in enumerate(lignes):
            ttk.Label(f, text=txt).grid(row=r, column=0, sticky="w", padx=(0, 8))
            ttk.Entry(f, textvariable=v, width=18).grid(row=r, column=1, sticky="w", pady=1)
        ttk.Label(f, text="Ex. : 0.01 / 0.1 / 1 / continu", foreground="#666").grid(
            row=5, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self.lbl_pas = ttk.Label(f, text="", style="Warn.TLabel", wraplength=300)
        self.lbl_pas.grid(row=6, column=0, columnspan=2, sticky="w")

        # ---- actions
        f = ttk.Frame(self.root, padding=(8, 4, 8, 8))
        f.grid(row=3, column=0, columnspan=2, sticky="we")
        ttk.Button(f, text="Tester la manivelle", command=self.tester).pack(side="left")
        ttk.Button(f, text="Valeurs par defaut du modele",
                   command=self.defauts).pack(side="left", padx=6)
        ttk.Button(f, text="Enregistrer", command=self.enregistrer).pack(side="right")
        self.lbl_etat = ttk.Label(self.root, text="", padding=(8, 0, 8, 8))
        self.lbl_etat.grid(row=4, column=0, columnspan=2, sticky="w")

        self.remplir(self.cfg)

    # ------------------------------------------------------------------ modele
    def cle_modele(self):
        return self.var_modele.get()

    def libelle(self, modele, c):
        if c is None:
            return AUCUN
        nom = mx.MODELES[modele]["boutons"].get(c, "?")
        return f"0x{c:02X}  {nom}"

    def remplir(self, cfg):
        modele = cfg["modele"]
        m = mx.MODELES[modele]
        if self.var_modele.get() != modele:
            self.var_modele.set(modele)
        valeurs = [AUCUN] + [self.libelle(modele, c) for c in sorted(m["boutons"])]
        for cle, v in self.var_fn.items():
            self.cb_fn[cle].configure(values=valeurs)
            try:
                v.set(self.libelle(modele, mx.code(cfg["fonctions"].get(cle))))
            except ValueError:
                v.set(AUCUN)
        self.var_pas.set(texte_mm(cfg["pas_mm"]))
        self.var_rapide.set(texte_mm(cfg["pas_rapide_mm"]))
        self.var_zs.set(f"{float(cfg['z_securite_mm']):g}")
        self.var_vg.set(f"{float(cfg['vitesse_goto_mm_min']):g}")
        self.var_vc.set(f"{float(cfg['vitesse_continu_mm_min']):g}")
        self.infos_modele(modele)

    def infos_modele(self, modele):
        m = mx.MODELES[modele]
        if m["teste"]:
            self.lbl_teste.configure(text="Teste sur machine", style="Ok.TLabel")
        else:
            self.lbl_teste.configure(text="NON teste sur machine : verifier avec 'Tester la "
                                          "manivelle' avant usage", style="Warn.TLabel")
        self.lbl_rem.configure(text=m["nom"] + " - " + m["remarque"])
        self.lbl_pas.configure(text="Ce modele choisit le pas avec son bouton rotatif : "
                                    "les pas ci-dessus ne servent pas."
                               if "codes_pas" in m else "")

    def modele_change(self):
        modele = self.cle_modele()
        if modele == self.cfg["modele"]:
            self.remplir(self.cfg)
        else:
            d = mx.cfg_par_defaut(modele)
            for k in ("pas_mm", "pas_rapide_mm", "z_securite_mm", "vitesse_goto_mm_min",
                      "vitesse_continu_mm_min"):
                d[k] = self.cfg[k]
            self.remplir(d)
        self.lbl_etat.configure(text="")

    def defauts(self):
        self.remplir(mx.cfg_par_defaut(self.cle_modele()))
        self.lbl_etat.configure(text="valeurs par defaut chargees (pas encore enregistrees)")

    # ------------------------------------------------------------------ actions
    def lire_code(self, texte):
        texte = texte.strip()
        if not texte or texte == AUCUN:
            return None
        c = int(texte.split()[0], 0)
        if not 0 < c < 256:
            raise ValueError
        return c

    def enregistrer(self):
        modele = self.cle_modele()
        fonctions = {}
        for cle, nom in mx.FONCTIONS:
            try:
                fonctions[cle] = self.lire_code(self.var_fn[cle].get())
            except ValueError:
                messagebox.showerror("Code invalide", f"{nom} : code de bouton invalide.\n"
                                     "Exemple attendu : 0x12")
                return
        if fonctions["arret_urgence"] is None:
            messagebox.showerror("Arret d'urgence", "Choisis un bouton pour l'arret d'urgence : "
                                 "il est obligatoire.")
            return
        vus = {}
        for cle, nom in mx.FONCTIONS:
            c = fonctions[cle]
            if c is None:
                continue
            if c in vus:
                messagebox.showerror("Bouton en double", f"Le bouton 0x{c:02X} est choisi pour "
                                     f"deux roles :\n- {vus[c]}\n- {nom}")
                return
            vus[c] = nom
        try:
            pas = liste_mm(self.var_pas.get())
            rapide = liste_mm(self.var_rapide.get())
            zs = float(self.var_zs.get().replace(",", "."))
            vg = float(self.var_vg.get().replace(",", "."))
            vc = float(self.var_vc.get().replace(",", "."))
            if vg <= 0 or vc <= 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("Valeur invalide", "Verifie les pas (ex. 0.01 / 0.1 / 1), la "
                                 "hauteur Z et les vitesses (nombres positifs).")
            return
        cfg = dict(self.cfg)
        if modele != self.cfg["modele"]:
            cfg["ecran"] = None                # autre modele : methode d'ecran a retrouver
        cfg.update({
            "modele": modele,
            "fonctions": {k: (f"0x{v:02X}" if v is not None else None)
                          for k, v in fonctions.items()},
            "pas_mm": pas, "pas_rapide_mm": rapide,
            "z_securite_mm": zs, "vitesse_goto_mm_min": vg, "vitesse_continu_mm_min": vc,
        })
        if not mx.sauver_cfg(cfg):
            messagebox.showerror("Erreur", f"Impossible d'ecrire {mx.CFG_FILE}")
            return
        self.cfg = cfg
        self.lbl_etat.configure(text="enregistre dans config_manivelle.json - "
                                     "relancer la passerelle pour l'appliquer",
                                style="Ok.TLabel")

    def tester(self):
        if lancer_test(self.cle_modele(), self.root):
            self.lbl_etat.configure(text="test lance dans une autre fenetre (la passerelle doit "
                                         "etre arretee)", style="TLabel")

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    if "--test" in sys.argv:
        FenetreTest().run()
    else:
        Fenetre().run()

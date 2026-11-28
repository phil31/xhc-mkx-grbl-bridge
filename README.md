# Passerelle grbl ⇄ XHC MKX

*[English below](#english)*

> **Préface** : ce projet a été entièrement codé par Claude.ai. Je ne connais rien au Python !! :o)

**Pilotez une carte CNC XHC MKX avec gSender ou bCNC, sans Mach3.**

La XHC MKX équipe beaucoup de fraiseuses chinoises (6040, 3040…), mais elle ne fonctionne qu'avec Mach3. Cette passerelle en Python se fait passer pour une **grbl 1.1** sur le réseau et pilote la carte en USB. Vous gardez votre carte, vos drivers et votre câblage : seul le logiciel change.

```
 gSender / bCNC ──TCP (grbl 1.1)──▶ grbl_bridge_eth.py ──USB──▶ carte XHC MKX ──▶ moteurs
                                          ▲
                     manivelle XHC ──USB──┘  (optionnelle)
```

**Ce qu'elle fait** : G-code grbl 1.1 complet (arcs, cycles de perçage, palpage, repères G54–G59), planificateur avec anticipation, jog précis, pause et reprise, surcharges, réglages `$` appliqués à chaud, fenêtre de contrôle avec arrêt d'urgence.

**Nouveau : manivelle XHC sans fil (HB04, WHB04B…)** : jog à la roue (pas 0,01 / 0,1 / 1 mm ou continu), mise à zéro des axes, retour à l'origine pièce, arrêt d'urgence, écran mis à jour en direct. Pendant un usinage, **seul l'arrêt d'urgence** est pris en compte. Modèle et boutons se règlent dans une fenêtre, sans toucher au code.

### Démarrage rapide (Windows)

1. Installer [Python](https://www.python.org/downloads/) en cochant **Add python.exe to PATH**.
2. Télécharger ce dépôt, brancher la carte, **fermer Mach3**.
3. Lancer `lancer_cnc_eth.bat`, ou `lancer_cnc_manivelle.bat` avec une manivelle.
4. Dans gSender : connexion **réseau**, IP de ce PC, port **2323**. gSender peut tourner sur un autre PC.
5. **Avant le premier mouvement**, entrer les réglages de votre machine dans gSender (Configuration → Firmware) : pas par mm, vitesses, accélérations et courses des axes (`$100` à `$132`), sens des axes (`$3`) et vitesse maximale de la broche (`$30`). Les valeurs par défaut sont celles de la machine de l'auteur et ne conviennent sans doute pas à la vôtre. Détails dans le [guide](docs/GUIDE.md), section 4.

📖 [Guide complet](docs/GUIDE.md) · 🎛️ [Manivelle](docs/MANIVELLE.md) · 🔌 [Protocole USB](docs/PROTOCOLE.md)

> ⚠️ Protocole reconstitué, sans documentation du fabricant. Testé sur une seule machine : gardez l'arrêt d'urgence **câblé** à portée de main. Celui de la manivelle est logiciel et ne le remplace pas. Vos retours sur d'autres machines et d'autres manivelles sont les bienvenus (*Issues*).

---

<a id="english"></a>

## English

> **Preface**: this project was entirely coded by Claude.ai. I know nothing about Python!! :o)

**Drive an XHC MKX CNC card from gSender or bCNC — no Mach3 required.**

The XHC MKX is found on many Chinese mills (6040, 3040…), but it only works with Mach3. This Python bridge presents itself on the network as a **grbl 1.1** controller and drives the card over USB. Keep your card, drivers and wiring: only the software changes.

```
 gSender / bCNC ──TCP (grbl 1.1)──▶ grbl_bridge_eth.py ──USB──▶ XHC MKX card ──▶ motors
                                          ▲
                   XHC pendant ──USB──────┘  (optional)
```

**What it does**: full grbl 1.1 G-code (arcs, drilling cycles, probing, G54–G59 offsets), look-ahead planner, accurate jogging, feed hold and resume, overrides, `$` settings applied live, control window with E-stop.

**New: XHC wireless pendant (HB04, WHB04B…)**: handwheel jogging (0.01 / 0.1 / 1 mm steps or continuous), axis zeroing, go to work origin, E-stop, live display. While a job is running, **only the E-stop** is accepted. Model and buttons are set up in a window, no code to edit.

### Quick start (Windows)

1. Install [Python](https://www.python.org/downloads/), ticking **Add python.exe to PATH**.
2. Download this repository, plug the card in, **close Mach3**.
3. Run `lancer_cnc_eth.bat`, or `lancer_cnc_manivelle.bat` with a pendant.
4. In gSender: **network** connection, this PC's IP, port **2323**. gSender may run on another PC.
5. **Before the first move**, enter your machine's settings in gSender (Configuration → Firmware): steps per mm, speeds, accelerations and travel of each axis (`$100` to `$132`), axis directions (`$3`) and maximum spindle speed (`$30`). The defaults are those of the author's machine and probably do not suit yours. Details in the [guide](docs/GUIDE.en.md), section 4.

📖 [Full guide](docs/GUIDE.en.md) · 🎛️ [Pendant](docs/MANIVELLE.en.md) · 🔌 [USB protocol](docs/PROTOCOLE.md) (in French)

> ⚠️ Reverse-engineered protocol, no manufacturer documentation. Tested on a single machine: keep a **hard-wired** E-stop within reach. The pendant's E-stop is software-based and does not replace it. Feedback from other machines and pendants is welcome (*Issues*).

---

[MIT + Commons Clause](LICENSE) : usage libre, y compris professionnel ; vente de la passerelle interdite. / Free to use, including professionally; selling the bridge is prohibited.

Projet indépendant, sans lien avec XHC, Sienci Labs ou Newfangled Solutions. / Independent project, not affiliated with XHC, Sienci Labs or Newfangled Solutions.

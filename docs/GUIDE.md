# Guide complet

*[English version](GUIDE.en.md)*

> ⚠️ La machine bouge. Gardez l'arrêt d'urgence **câblé** à portée de main, broche coupée et axes loin des butées lors des premiers essais. Logiciel fourni tel quel, sans garantie.

## 1. Principe

```
 gSender / bCNC ──TCP (grbl 1.1)──▶ grbl_bridge_eth.py ──USB──▶ carte XHC MKX ──▶ moteurs
```

La passerelle tourne sur le PC branché en USB à la carte XHC MKX. Elle se présente sur le réseau comme une **grbl 1.1** : gSender (ou bCNC) s'y connecte en TCP, comme à une carte grbl Ethernet. Elle interprète le G-code, planifie les mouvements et envoie à la carte des blocs de 4 ms.

gSender peut tourner sur le même PC ou sur un autre PC du réseau.

## 2. Installation (Windows)

1. Installer [Python 3](https://www.python.org/downloads/) en cochant **Add python.exe to PATH** (et laisser l'option **tcl/tk** cochée : elle sert aux fenêtres).
2. Télécharger le dépôt et le décompresser dans un dossier.
3. Brancher la carte en USB et **fermer Mach3** : il garde la carte ouverte. Les fichiers `.bat` le ferment d'eux-mêmes s'il tourne.
4. Lancer `lancer_cnc_eth.bat` (ou `lancer_cnc_manivelle.bat` avec une manivelle XHC). Au premier lancement, le module `hidapi` s'installe tout seul.

La fenêtre de la passerelle s'ouvre. La ligne du haut indique l'état de gSender et de la carte.

## 3. Connexion de gSender

Dans gSender : **Connexion → Réseau (Ethernet)**, adresse IP du PC de la passerelle, port **2323**.

- Sur le même PC : `127.0.0.1`.
- Pour trouver l'IP du PC : `ipconfig` dans une invite de commandes (ligne « Adresse IPv4 »).
- Le pare-feu Windows peut demander l'autorisation la première fois : l'accepter pour les réseaux privés.

Options de lancement (à mettre dans le `.bat`) :

| Option | Rôle |
|---|---|
| `--tcp-port 2323` | Port TCP (2323 par défaut) |
| `--bind 0.0.0.0` | Adresse d'écoute (toutes les interfaces par défaut) |
| `--mode client --host 192.168.1.50` | La passerelle se connecte elle-même à un serveur distant |
| `--no-gui` | Sans fenêtre, en console |

## 4. Réglage de la machine (à faire avant le premier mouvement)

Les réglages se font **depuis gSender**, comme sur une grbl (Configuration / Firmware, ou commandes `$n=valeur` dans la console). Ils sont appliqués à chaud à la carte et enregistrés dans `reglages_grbl.json`.

| Réglage | Rôle | Où trouver la valeur |
|---|---|---|
| `$100` `$101` `$102` | Pas par mm X / Y / Z | Mach3 : Config → Motor Tuning → Steps per |
| `$110` `$111` `$112` | Vitesse max (mm/min) | Motor Tuning → Velocity (mm/s × 60) |
| `$120` `$121` `$122` | Accélération (mm/s²) | Motor Tuning → Acceleration |
| `$130` `$131` `$132` | Course de chaque axe (mm) | Mesurer la machine |
| `$3` | Inversion de sens (bit 0 = X, bit 1 = Y, bit 2 = Z) | Mach3 : Motor Outputs → Dir Low Active |
| `$30` | Vitesse broche max (tr/min) = 100 % de la sortie broche | Fiche de la broche / du variateur |
| `$20` | Limites logicielles (1 = actives après `$H`) | |
| `$11` `$12` | Déviation de jonction, tolérance d'arc | Laisser 0.010 / 0.002 |

⚠️ **Valeurs par défaut** : celles de la fraiseuse de développement (6040 : 640 pas/mm, 3000 mm/min, 100 mm/s², courses 390 × 590 × 75 mm, axe X inversé). Elles sont aussi écrites au début de `grbl_bridge_eth.py` (`MACHINE`, `AXIS_INVERT`). **Vérifiez-les avant tout mouvement**, puis testez un petit jog de 1 mm sur chaque axe et contrôlez le sens et la distance réelle.

Pour revenir aux réglages par défaut : `$RST=$` (réglages), `$RST=#` (origines pièce), `$RST=*` (les deux).

## 5. Utilisation

### Origine machine (`$H`)

La carte XHC MKX est utilisée **sans fins de course** : `$H` est un *homing virtuel*. Il prend la **position actuelle** comme origine machine (0, 0, 0).

- Placer la machine à son origine à la main (en jog), puis faire `$H` (bouton Home de gSender ou bouton **Origine $H** de la fenêtre).
- Convention : X et Y vont de 0 à la course (positifs), Z va de 0 (en haut) à −course.
- Les limites logicielles (`$20=1`) ne s'activent qu'après `$H` : avant, la position 0 ne correspond à rien de physique.

### Jog

Les jogs de gSender (`$J=`) respectent la distance demandée. Relâcher la touche de jog continu arrête l'axe (commande 0x85). Jog ≤ 10 mm : blocs planifiés, distance exacte. Jog > 10 mm : jog matériel de la carte, arrêt anticipé.

### Usinage

G-code grbl 1.1 complet : G0 G1 G2 G3 (I/J/K ou R, plans G17/G18/G19, hélices), G4, G10 L2/L20, G20/G21, G28/G30, G38.2–G38.5, G43.1/G49, G53, G54–G59, G80–G89 (cycles de perçage G73 G81 G82 G83 G85 G89, retrait G98/G99), G90/G91, G90.1/G91.1, G92, G93/G94, M0 M1 M2 M30 M3 M5 M7 M8 M9, F S T.

Temps réel : pause `!`, reprise `~` (exactement là où la machine s'est arrêtée), reset Ctrl-X, surcharges d'avance, de rapide et de broche, porte de sécurité.

Mode vérification `$C` : le programme est lu, la machine **ne bouge pas**. La fenêtre l'affiche en rouge.

### Palpage

1. Bouton **Apprendre sonde** de la fenêtre, puis toucher la plaque avec l'outil dans les 20 s : la passerelle repère l'entrée qui change et l'enregistre dans `config_passerelle.json`.
2. Les cycles de palpage de gSender (G38.2…) fonctionnent ensuite normalement. Résultat `[PRB:…]`, comme sur grbl.

### Arrosage (M7 / M8)

Pas de sortie par défaut. Pour les câbler, indiquer dans `config_passerelle.json` le numéro de bit de la sortie : `"flood_bit"` (M8) et `"mist_bit"` (M7). `"out_active_low": true` si les sorties sont actives à 0 (cas par défaut).

## 6. La fenêtre de la passerelle

| Zone | Contenu |
|---|---|
| Bandeau | gSender connecté ou non, état de la carte, débit réseau |
| Machine | État grbl, positions machine et pièce, surcharges, origine faite ou non, sonde |
| Jog | Boutons X± Y± Z±, pas (continu ou fixe), avance |
| Commandes | Pause, reprise, reset, origine, broche, apprentissage sonde, déconnexion de gSender |
| **RESET GÉNÉRAL** | Rouvre l'USB, reconfigure la carte, lève l'alarme ; la position est conservée |
| **ARRÊT D'URGENCE** | Arrêt immédiat de la carte ; reprendre par `$X` ou Reset général |
| Journal | Événements, erreurs, diagnostic |

## 7. Fichiers créés à l'usage

Ils sont créés à côté des scripts et ne sont pas publiés (voir `.gitignore`).

| Fichier | Contenu |
|---|---|
| `reglages_grbl.json` | Réglages `$` |
| `origines_piece.json` | Origines G54–G59, G28, G30 |
| `config_passerelle.json` | Entrée de la sonde, sorties d'arrosage |
| `config_manivelle.json` | Réglages de la manivelle (voir [MANIVELLE.md](MANIVELLE.md)) |
| `passerelle_journal.txt` | Journal de la dernière session (toutes les lignes reçues) |

## 8. Limites connues

- Pas de fins de course ni de vrai homing : `$H` est virtuel.
- **M4** (rotation inverse) : aucune sortie de sens connue, la broche tourne en sens normal.
- **G41/G42** (compensation de rayon) non gérés, comme sur grbl. **M6** est accepté et ignoré : gSender gère le changement d'outil.
- Axes A, B, C non gérés.
- Protocole USB reconstitué sans documentation du fabricant, testé sur **une seule machine**.

## 9. Dépannage

| Symptôme | Que faire |
|---|---|
| « Carte XHC (10CE:EB73) introuvable » | Carte branchée ? Mach3 fermé ? Débrancher / rebrancher l'USB, puis Reset général |
| gSender ne se connecte pas | Bonne IP, port 2323, pare-feu Windows, une seule connexion à la fois |
| Machine en `Alarm` | `$X` (déverrouiller) ou **Reset général** |
| `error:9` | G-code refusé en alarme : faire `$X` |
| Mauvais sens ou mauvaise distance | Corriger `$3` et `$100`–`$102` |
| Avance par à-coups | Lire les lignes `diag :` du journal (débit USB, buffer carte, « famines ») ; éviter de charger le PC pendant l'usinage |
| « ECART de position » dans le journal | Des blocs se sont perdus : le signaler avec le journal (*Issues*) |
| « BLOQUE » dans le journal | La file attend mais la carte ne bouge pas : le journal donne tout l'état, à joindre à une *Issue* |

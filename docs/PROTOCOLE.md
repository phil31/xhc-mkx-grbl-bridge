# Protocole USB de la carte XHC MKX

> Protocole **reconstitué** par décompilation du pilote Mach3 `NcUsbPod.dll` v2.59.3, puis vérifié sur une machine réelle avec `xhc_mkx.py`. Aucune documentation du fabricant. Certaines valeurs restent des hypothèses : elles sont signalées.

## 1. Périphérique

- USB HID, **VID 10CE, PID EB73**. Aucun pilote à installer.
- Deux interfaces :
  - **mi_01** : rapports de **sortie** de 51 octets (commandes et blocs de mouvement) ;
  - **mi_00** : rapports d'**entrée** de 39 octets (état, en continu) et rapport *feature* n°6 de 5 octets (accusé de réception). Selon Windows, mi_00 expose une ou deux collections : on garde celle qui répond au *feature* 6 pour l'accusé, l'autre pour l'état.
- Mach3 garde la carte ouverte : il doit être fermé.

## 2. Trame de sortie (51 octets)

```
[0x00] [seq] [48 octets de charge utile] [somme]
```

- `0x00` : numéro de rapport.
- `seq` : compteur 8 bits, +1 à chaque nouvelle trame. **0xA5 est sauté** (comme dans le DLL). Une trame renvoyée garde le même `seq`.
- `somme` = (`seq` + somme des 48 octets) & 0xFF.

Après chaque écriture, on lit l'**accusé** (*feature* n°6) :

```
[0x06] [0xAA ou 0xCC] [buffer bas] [buffer haut] [drapeaux]
```

- `0xAA` : trame acceptée. `0xCC` : signification non confirmée ; la traiter comme un refus bloquait la machine, la passerelle la compte et continue.
- `buffer` (little-endian) : nombre de blocs en attente dans la carte.
- Accusé illisible : renvoyer la même trame (même `seq`), 5 essais au plus.

## 3. Commandes

Charge utile d'une commande : `[code]` suivi de **10 entiers 32 bits signés little-endian** `p0…p9` (complétés par des zéros). `p0` vaut toujours 0.

| Code | Nom | Paramètres (p1…) |
|---|---|---|
| `0x03` | Fin de trajectoire | — (à envoyer quand plus aucun bloc ne suit) |
| `0x04` | Init | — (juste après l'ouverture) |
| `0x0B` | Fréquence | période (ms, 4), index de fréquence max, fmax/1000, 12, fmax A-B/1000, 0 |
| `0x3F` | Paramètres d'axe (avant jog / homing / sonde) | axe, accél, accél × pas/mm × T², pas/mm |
| `0x6A` | Début de jog | axe, vitesse (mm/s signée), cible (±99999999 = sans fin) |
| `0x6C` | Sonde | (non utilisé par la passerelle) |
| `0x7D` / `0x7E` | Limites logicielles min / max | 6 bornes en pas, puis 1 = actives / 0 = coupées |
| `0x7F` | Rattrapage de jeu | 0 = coupé |
| `0x81` | Vitesses | 6 vitesses (mm/s) |
| `0x82` | Pas par unité | 6 valeurs pas/mm, puis *ShuttleAccel* (512000) |
| `0x83` | Accélérations | 6 accélérations (mm/s²) |
| `0xA0` | Position courante | 6 positions en pas |
| `0xA6` | Mouvement de homing | axe, vitesse, cible |
| `0xAF` | Sorties | masque 16 bits (valeur initiale 0xEFFF, sorties actives à 0) |
| `0xB0` | Broche | pourcentage 0–100, 1 = marche / 0 = arrêt |
| `0xB1` | Homing / fins de course | (non utilisé) |
| `0xC8` | Configuration des entrées | 0 partout = aucune entrée affectée |
| `0xC9` | Arrêt du jog | axe |
| `0xCA` | Reset | 3, 3, 3 (efface le drapeau d'erreur 0x02 ; sert aussi d'arrêt d'urgence) |

Table des index de fréquence (`0x0B`) : premier seuil ≥ fmax (pas/s) parmi 15000, 28000, 45000, 85000, 150000, 250000, 350000, 2500000.

## 4. Blocs de mouvement

Un bloc = **4 ms** de mouvement. **3 blocs de 16 octets** par trame :

```
[0x69] [ligne >> 16] [ligne & 0xFF] [(ligne >> 8) & 0xFF] [dX] [dY] [dZ] [dA] [dB] [dC]
```

- `0x69` : marqueur de bloc.
- `ligne` : numéro de ligne G-code sur 24 bits (ordre des octets tel quel, relu dans l'état).
- `d…` : déplacement de l'axe pendant le bloc, en **pas**, entier 16 bits signé little-endian (±32767).

La carte exécute les blocs à la suite. Le buffer contient environ 120 blocs (≈ 0,5 s). Il faut l'alimenter en continu : un buffer vide en plein mouvement provoque un à-coup. La passerelle garde ~95 blocs d'avance en usinage, ~50 en jog, 6 en palpage. `0x03` est envoyé quand le dernier bloc est parti.

## 5. Rapport d'état (39 octets, en continu)

hidapi retire parfois l'octet 0 (38 octets reçus) : on le rajoute.

| Octets | Contenu |
|---|---|
| 1 | `0xC9` (marqueur) |
| 2 | Drapeaux |
| 3–5 | Ligne en cours (24 bits, octet de poids fort en premier) |
| 6–29 | 6 positions X Y Z A B C, en pas, entiers 32 bits **big-endian** |
| 30–31 | `0xAB 0xAC` si les entrées sont présentes |
| 32–33 | Entrées (16 bits) |
| 34–35 | Broche (valeur brute) |
| 36–37 | Blocs en attente |
| 38 | Somme de contrôle = somme des octets 1 à 37 & 0xFF |

Drapeaux :

| Bit | Signification |
|---|---|
| `0x02` | Erreur (chien de garde, etc.) — effacé par `0xCA` |
| `0x10` | Reset |
| `0x20` | Buffer plein |
| `0x40` | En mouvement |
| `0x80` | Pause (hypothèse) |

## 6. Chien de garde

Sans trame pendant **~500 ms**, la carte s'arrête et lève le drapeau `0x02`. La passerelle envoie une trame anodine (commande `0xAF` avec le masque de sorties inchangé) toutes les **150 ms** quand rien d'autre ne part.

## 7. Séquence d'initialisation

1. `0xCA` (3, 3, 3), pause 100 ms
2. `0x04`
3. `0x0B` (période 4 ms, fréquences)
4. `0xC8` (aucune entrée)
5. `0xA0` (position à 0)
6. `0x81`, `0x82`, `0x7F` (jeu coupé), `0x83`
7. `0xAF` (0xEFFF)
8. `0x7D` / `0x7E` (limites logicielles, après `$H` seulement)

## 8. Jog matériel

`0x3F` (paramètres d'axe) → `0x6A` (vitesse, cible sans fin) → … → `0xC9` (arrêt). La carte gère sa rampe d'accélération et de décélération. La passerelle envoie `0xC9` quand la distance restante devient inférieure à la distance de freinage, pour s'arrêter sur la cible.

## 9. Sens des axes

L'inversion de sens (`$3`) est appliquée par la passerelle : déplacements des blocs, vitesses de jog, positions lues et bornes des limites logicielles sont multipliés par −1 pour un axe inversé.

## 10. Outil de test

`xhc_mkx.py` permet de vérifier ce protocole sur une autre machine, sans Mach3 :

```
python xhc_mkx.py list                 interfaces HID de la carte
python xhc_mkx.py status               état en continu (lecture seule)
python xhc_mkx.py jog X 5 0.5          jog X à 5 mm/s pendant 0,5 s
python xhc_mkx.py blocks X 100 250     250 blocs de 100 pas : mesure la période d'un bloc
```

Les résultats détaillés sont écrits dans `xhc_log_*.csv`. Vos mesures sur d'autres cartes sont les bienvenues (*Issues*).

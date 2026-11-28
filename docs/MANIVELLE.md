# Manivelle XHC

*[English version](MANIVELLE.en.md)*

Une manivelle XHC (MPG) peut piloter la machine en plus de gSender : jog à la roue, mise à zéro, retour à l'origine pièce et arrêt d'urgence. Son écran affiche les positions en direct.

> ⚠️ L'arrêt d'urgence de la manivelle est **logiciel** : il passe par la radio, le PC et la passerelle. Il complète le coup-de-poing câblé sur la machine, mais **ne le remplace pas**.

## Modèles

| Modèle | USB | État |
|---|---|---|
| XHC **HB04** (WHB04 sans fil, LHB04 filaire) | `10CE:EB70` | ✅ testé sur machine |
| XHC **WHB04B-4 / WHB04B-6** (sans fil) | `10CE:EB93` | ⚠️ non testé (codes du pilote LinuxCNC) |
| XHC **LHB04B-4 / LHB04B-6** (filaire) | `10CE:EB93` | ⚠️ non testé, même protocole que la WHB04B |

Toutes sont des périphériques USB HID, filaires comme sans fil : aucun pilote à installer.

![Choix de la manivelle](choix_manivelle.png)

Les dessins sont simplifiés. Pour les remplacer par une vraie photo, placer `images/hb04.png`, `images/whb04b.png` ou `images/lhb04b.png` à côté des scripts.

Si vous avez une WHB04B, vos retours sont précieux. Utilisez le modèle d'*Issue* « Retour sur une manivelle ».

## Fichiers

| Fichier | Rôle |
|---|---|
| `lancer_cnc_manivelle.bat` | Lance la passerelle avec la manivelle, à utiliser à la place de `lancer_cnc_eth.bat` |
| `configurer_manivelle.bat` | Ouvre la fenêtre de configuration |
| `tester_manivelle.bat` | Choix de la manivelle sur image, puis test seule, sans la CNC |
| `manivelle_xhc.py` | Pilote des manivelles (un seul fichier pour tous les modèles) |
| `configurer_manivelle.py` | Fenêtre de configuration |
| `grbl_bridge_manivelle.py` | Ajoute la manivelle à `grbl_bridge_eth.py` sans le modifier |
| `config_manivelle.json` | Réglages, créés par la fenêtre ou au premier lancement |

Le dongle de la manivelle se branche sur **le PC de la passerelle**, celui qui est relié à la carte. gSender peut tourner sur un autre PC.

## Mise en route

1. Brancher le dongle, allumer la manivelle et **fermer Mach3**.
2. Lancer `configurer_manivelle.bat`, choisir le modèle, puis cliquer sur **Tester la manivelle**. Chaque appui de bouton affiche son code. On peut ainsi vérifier les codes proposés : les claviers varient d'une série à l'autre.
3. Choisir le rôle de chaque bouton, puis cliquer sur **Enregistrer**. Un bouton d'arrêt d'urgence est obligatoire.
4. Lancer `lancer_cnc_manivelle.bat`. Sans manivelle, la passerelle fonctionne normalement. La manivelle est détectée dès que le dongle est branché.

## Fonctionnement

**Machine à l'arrêt** (aucun programme en cours)

- **Roue** : déplace l'axe choisi au sélecteur, X, Y ou Z. Sur Off, la roue ne fait rien. Le mouvement est continu tant que la roue tourne : chaque cran prolonge le déplacement en cours, la vitesse suit celle de la roue, et la machine s'arrête exactement sur la position demandée.
- **Pas** : 0,01 / 0,1 / 1 mm ou **continu**. Sur HB04, le pas change avec un bouton (STEP). Sur WHB04B, il se choisit avec le bouton rotatif.
- **Continu** : l'axe avance tant que la roue tourne, d'autant plus vite qu'elle tourne vite, jusqu'à la vitesse maximale de l'axe (3000 mm/min par défaut, atteinte vers 20 crans par seconde). C'est le mode des grands déplacements. Il s'arrête environ 0,4 s après la roue ; à pleine vitesse, la machine parcourt encore une quinzaine de mm, le temps de freiner. La distance n'est pas comptée en crans : pour une position précise, utiliser un pas fixe.
- **Mode rapide** : bascule vers des pas de 0,5 / 1 mm. Pour aller loin, utiliser le pas continu.
- Inverser le sens, changer d'axe ou de pas pendant le mouvement freine d'abord la machine en douceur.
- Un tour de roue trop rapide est **plafonné** : en pas fixe, après le dernier cran, la machine ne parcourt jamais plus de 10 mm. Les crans en trop sont ignorés : pas d'emballement.
- Comme sur grbl, gSender ne peut pas envoyer de G-code pendant que la roue déplace la machine (`error:9`).

**Pendant un usinage**

- **Seul l'arrêt d'urgence** est pris en compte. La roue et tous les autres boutons sont ignorés.
- La passerelle considère qu'un usinage est en cours tant qu'elle reçoit du G-code, puis pendant 3 s après la dernière ligne. C'est aussi le cas pendant une pause, un palpage ou une alarme.

**Le pas affiché** en haut de l'écran HB04 est en millièmes de mm : 10 = 0,01 mm, 100 = 0,1 mm, 500 = 0,5 mm, 1000 = 1 mm, **0 = continu**. L'écran ne sait pas afficher de pas supérieur à 1 mm.

**L'écran** est mis à jour environ 7 fois par seconde, en permanence : positions, avance, vitesse broche, surcharges et pas. Sur HB04, la colonne de gauche affiche la position machine, et celle de droite la position pièce.

## Rôles des boutons

| Rôle | Ce que fait le bouton |
|---|---|
| Arrêt d'urgence | Arrêt immédiat et alarme dans gSender. **Toujours actif**, même en usinage. |
| Lever l'alarme | Équivalent de `$X`, position conservée. Refusé si la machine bouge ou si gSender a envoyé du G-code depuis moins de 3 s. |
| Pas suivant | Fait défiler les pas de la roue. |
| Mode précis / rapide | Bascule entre les deux listes de pas. |
| Aller à X0 Y0 | Remonte Z à la hauteur de sécurité (5 mm pièce) si besoin, puis va à X0 Y0 pièce. |
| Origine X / Y / Z = ici | Origine pièce de l'axe à la position actuelle, comme le bouton « Zero » de gSender. |

Réglages de la manivelle de développement (HB04) : Stop `0x01`, RESET `0x17`, STEP `0x0D`, MODE `0x0E`, GOTO XY 0 `0x05`, X=0 `0x09`, Y=0 `0x0A`, Z=0 `0x0B`.

## Réglages (`config_manivelle.json`)

La fenêtre de configuration règle l'essentiel. Le fichier contient aussi :

| Clé | Défaut | Rôle |
|---|---|---|
| `pas_mm` / `pas_rapide_mm` | `[0.01, 0.1, 1, "continu"]` / `[0.5, 1]` | Pas de la roue |
| `lissage_s` | 0.25 | Pas fixes : temps que met la machine à rattraper la roue. Plus grand = plus doux, plus petit = plus nerveux |
| `vitesse_continu_mm_min` | 3000 | Vitesse maximale en pas continu |
| `crans_s_pleine_vitesse` | 20 | Pas continu : cadence de la roue (crans par seconde) qui donne la vitesse maximale |
| `arret_continu_s` | 0.3 | Pas continu : temps de réaction à l'arrêt de la roue |
| `max_par_envoi_mm` / `max_par_envoi_rapide_mm` | 10 / 20 | Course maximale après le dernier cran, contre l'emballement |
| `avance_carte_ms` | 100 | Blocs d'avance gardés dans la carte pendant un jog à la roue. À augmenter (150, 200) si le journal signale que le buffer de la carte se vide |
| `z_securite_mm` / `vitesse_goto_mm_min` | 5 / 1500 | Aller à X0 Y0 |
| `ecran` | `null` (automatique) | Méthode d'envoi à l'écran, voir le test |

## Dépannage

- **« lecture manivelle impossible »** ou manivelle non détectée : vérifier que le dongle est branché, que Mach3 est fermé, et que le test fonctionne.
- **Écran figé** : la manivelle se met en veille quand on n'y touche pas. Touchez un bouton. Le test essaie aussi les différentes façons d'écrire sur l'écran et affiche le numéro de chaque essai.
- **Un bouton ne fait rien** : relever son code avec le test et le corriger dans la fenêtre de configuration.
- **La roue avance par à-coups** : lire dans le journal les lignes `[manivelle] roue …` (une par déplacement). Si elles signalent que le buffer de la carte s'est vidé, augmenter `avance_carte_ms`.
- Le journal de la passerelle (`passerelle_journal.txt`) trace chaque action de la manivelle, avec le préfixe `[manivelle]`.

## Protocole

Repris des pilotes libres LinuxCNC `xhc-hb04` (F. Rible, R. Hopf, M. Alksnys) et `xhc-whb04b-6`.

- **HB04** : trame d'entrée `04 bouton1 bouton2 sélecteur crans`. Écran de 42 octets (`FE FD 0C`, 6 positions, surcharges, avance, broche, pas) envoyés en 6 rapports *feature* n°6 de 8 octets. Sous Windows, le dongle présente deux collections HID : l'une transmet les boutons, l'autre reçoit l'écran.
- **WHB04B** : trame `04 aléa bouton1 bouton2 pas sélecteur crans crc`. Écran de 21 octets en 3 rapports.

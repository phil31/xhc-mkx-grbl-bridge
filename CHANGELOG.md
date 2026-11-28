# Journal des versions

## Manivelle : jog à la roue fluide — novembre 2026

- **Déplacement suivi** : la roue déplace une cible et chaque cran prolonge le mouvement en cours à partir de sa vitesse actuelle. Avant, chaque paquet de crans était un jog complet (départ à 0, arrivée à 0, attente, jog suivant) : la machine avançait par à-coups.
- La vitesse suit celle de la roue ; la machine s'arrête sur la position exacte demandée.
- **Pas continu** : la vitesse suit aussi la roue, jusqu'à la vitesse réglée. Plus d'arrêt-redémarrage quand les crans s'espacent, plus de crans perdus pendant un freinage.
- Inversion de sens, changement d'axe ou de pas pendant le mouvement : freinage en douceur, puis nouveau départ.
- Plafond anti-emballement : après le dernier cran, la machine ne parcourt jamais plus de 10 mm (20 mm en mode rapide).
- La boucle de la passerelle ne ralentit plus quand gSender n'est pas connecté (elle ne tournait que 5 fois par seconde : jogs hachés).
- Horloge Windows réglée à 1 ms au lancement.
- Comme grbl, une ligne de G-code reçue pendant un jog à la roue est refusée (`error:9`).
- **Pas continu = grands déplacements** : vitesse maxi portée à 3000 mm/min (vitesse de l'axe), atteinte vers 20 crans/s.
- **Mode rapide : 0,5 / 1 mm** au lieu de 1 / 5 / 10 mm. L'écran HB04 n'affiche pas les pas au-delà de 1 mm : 5 et 10 mm s'affichaient 0, comme le continu. Désormais, 0 à l'écran = continu.
- Les anciens réglages par défaut de `config_manivelle.json` sont mis à jour automatiquement ; une valeur modifiée à la main est conservée.
- Nouveaux réglages : `lissage_s`, `avance_carte_ms`, `crans_s_pleine_vitesse`. `duree_cran_s` n'est plus utilisé.

## Manivelle XHC — octobre 2026

- Prise en charge des manivelles XHC : **HB04** (WHB04 / LHB04, testée) et **WHB04B-4 / WHB04B-6 / LHB04B** (non testée).
- Jog à la roue : pas 0,01 / 0,1 / 1 mm, pas **continu**, mode rapide 1 / 5 / 10 mm, plafond par envoi contre l'emballement.
- Boutons : arrêt d'urgence, lever l'alarme, pas suivant, mode rapide, aller à X0 Y0 (Z remonté d'abord), origine pièce X / Y / Z.
- Pendant un usinage, seul l'arrêt d'urgence de la manivelle est pris en compte ; l'écran reste rafraîchi.
- Arrêt d'urgence renforcé : aucun bloc ne part vers la carte après l'ordre d'arrêt, second ordre 0,1 s après, Stop détecté même avec un autre bouton tenu, temps et distance d'arrêt notés dans le journal.
- Fenêtre de configuration (`configurer_manivelle.py`) : choix du modèle sur image, rôle des boutons, pas, test de la manivelle.
- Modèles proposés : HB04 / WHB04 / LHB04, WHB04B-4 / -6 (sans fil), LHB04B-4 / -6 (filaire).
- La manivelle s'ajoute par `grbl_bridge_manivelle.py`, sans modifier `grbl_bridge_eth.py`.

## Version initiale — octobre 2026

- Passerelle grbl 1.1 sur TCP (modes serveur et client) vers la carte XHC MKX en USB HID.
- Interpréteur G-code grbl 1.1 complet, cycles de perçage G73/G81/G82/G83/G85/G89, palpage G38.2–G38.5.
- Planificateur avec anticipation, arcs lissés, pause d'avance avec reprise exacte, surcharges temps réel.
- Réglages `$n=` appliqués à chaud et sauvegardés ; origines pièce conservées entre deux lancements.
- Fenêtre de contrôle (jog, broche, arrêt d'urgence, reset général, journal).
- Outil de test du protocole `xhc_mkx.py`.

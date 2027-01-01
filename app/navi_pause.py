"""navi_pause.py — les deux interrupteurs du travail de Navi seule (lot 48).

Un seul bouton (page Navi > Travail seule) arrete les seances deplacees selon la meteo, la seance de la
veille, le recap du matin, le debrief du soir, la veille tech et le tri des mails. Navi repond toujours quand l'utilisateur lui ecrit.
Le second suspend seulement le sport : aucune seance deplacee, proposee, rappelee ni envoyee. Il est SUSPENDU au
depart : c'est l'utilisateur qui dit quand le sport reprend. La raison n'est ni demandee ni notee.
A part pour que recap.py, debrief.py et veille.py la lisent sans dependre de navi_seule.py.
"""
import navi

CLE = "navi_pause"


def en_pause():
    r = navi._requete("SELECT valeur FROM reglage WHERE cle=%s", (CLE,))
    return bool(r) and r[0][0] == "oui"


CLE_SPORT = "navi_sport_suspendu"


def sport_suspendu():
    r = navi._requete("SELECT valeur FROM reglage WHERE cle=%s", (CLE_SPORT,))
    return not r or r[0][0] != "non"

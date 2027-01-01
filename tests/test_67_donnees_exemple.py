"""Données d'exemple (donnees_exemple.py) : un hub vide se remplit, un hub qui contient quelque chose n'est jamais touché."""
import donnees_exemple
from conftest import compter, executer


def test_hub_vide_rempli_puis_plus_jamais_touche(connecte):
    assert donnees_exemple.remplir() == 0
    avant = {t: compter(t) for t in ("fit_seance", "montre_sommeil", "finance_mouvement", "evenement", "recette", "stock")}
    assert avant["fit_seance"] == 40 and avant["montre_sommeil"] == 45 and all(avant.values())
    for adresse in ("/api/sport/seances", "/api/bilan", "/api/finance/mouvements", "/api/agenda/prochains", "/api/stock"):
        assert connecte.get(adresse).status_code == 200, adresse
    assert donnees_exemple.remplir() == 1
    assert avant == {t: compter(t) for t in avant}


def test_un_seul_aliment_suffit_a_tout_refuser():
    executer("INSERT INTO stock (nom) VALUES ('Lait')", lire=False)
    assert donnees_exemple.remplir() == 1
    assert compter("fit_seance") == 0 and compter("finance_mouvement") == 0

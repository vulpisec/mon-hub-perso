"""commun.py — elements partages par plusieurs modules (dossiers de donnees, palette, conversions)."""

import xml.etree.ElementTree as ET

FICHIERS_DIR = "/app/data/fichiers"
PHOTOS_DIR = "/app/data/photos"
MINIATURES_DIR = "/app/data/photos/miniatures"

# Couleurs proposees automatiquement aux nouvelles categories (palette du tableau de bord).
PALETTE = ["#5BC8E8", "#51D6A0", "#C58CF5", "#8AA4FF", "#FF7A66",
           "#F0C04A", "#2FD4C0", "#FF9FB2", "#9DB0E0"]


def _f(v):
    """Nombre ou None (valeurs venant de la base ou d'une API)."""
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _lire_nombre(valeur, defaut=None):
    """Nombre saisi dans un formulaire, ou la valeur par defaut."""
    try:
        return float(valeur)
    except (TypeError, ValueError):
        return defaut


def lire_xml(octets):
    """Fichier XML venu de l'exterieur -> racine, balises en minuscules et sans prefixe.
    Les declarations de type et d'entites sont refusees (bombes XML), rien n'est lu ailleurs."""
    if b"<!DOCTYPE" in octets or b"<!ENTITY" in octets or b"\x00" in octets[:200]:
        raise ValueError("Fichier refusé : il contient une déclaration d'entités, ou un codage inattendu.")
    try:
        racine = ET.fromstring(octets)
    except (ET.ParseError, LookupError, ValueError):
        raise ValueError("Ce fichier XML est abîmé ou incomplet.")
    for e in racine.iter():
        e.tag = e.tag.rsplit("}", 1)[-1].lower() if isinstance(e.tag, str) else ""
    return racine

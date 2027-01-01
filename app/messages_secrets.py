"""messages_secrets.py — Identifiants et mots de passe caches avant toute lecture par un modele (lot 85).

masquer(textes) recoit une conversation dans l'ordre et la rend avec « [caché] » a la place des secrets. Le message
garde en base, celui que l'utilisateur lit, n'est pas change. Sert aux brouillons, aux fiches et aux conversations importees,
que le modele soit local ou en ligne.

Reperes, du plus sur au plus large :
  1. un mot comme « mot de passe » ou « identifiant », puis ce qui le suit ;
  2. pres d'un tel mot (VOISINS messages avant ou apres), tout ce qui ressemble a un secret, meme seul dans son message ;
  3. n'importe ou, une suite de caracteres qui n'est pas un mot (longue, melangee), et l'acces glisse dans une adresse.
Prefere cacher un mot de trop. Limite : un mot de passe fait de mots ordinaires, dans une phrase, sans rien qui l'annonce.
"""
import re

MASQUE = "[caché]"
VOISINS = 3

_MOT = (r"(?:mots?\s+de\s+passes?|mots?\s+d['’]passes?|(?<!\w)(?:mdps?|m2p|passwords?|passwd|pwd|passe(?=\s*[:=])|passphrase|identifiants?|ident|logins?|log[- ]?in|usernames?|user|"
        r"pseudo|pin|puk|token|jeton|cl[ée]\s+(?:wi-?fi|api|wpa2?|secr[èe]te)|(?:wi-?fi|api|secret)\s+key|codes?)(?!\w))")
_RE_MOT = re.compile(_MOT, re.I)
# « mdp : xxx yyy » : tout jusqu'a la fin de la ligne. « le mdp du site c'est xxx » : le mot suivant.
_RE_DEUX_POINTS = re.compile(_MOT + r"[^\n:=]{0,40}?(?:[:=]|->|→)[ \t]*(?P<v>[^\n]+)", re.I)
_RE_EST = re.compile(_MOT + r"[^\n]{0,40}?(?:\bc['’]?\s?est|\best|\bsont|\bis|\bsera)\s+(?P<v>[^\s]+)", re.I)
_RE_JETON = re.compile(r"[^\s]+")
_RE_ADRESSE = re.compile(r"(?:https?://|www\.)\S+", re.I)
_RE_BANAL = re.compile(r"\d{1,2}\s?[hH:]\d{0,2}(?:min|mn)?|\d{1,2}[/.-]\d{1,2}(?:[/.-]\d{2,4})?|\d+(?:[.,]\d+)?(?:€|\$|%|e|er|ere|ère|eme|ème|nd|nde|km|kg|g|m|cm|mm|min|mn|s|j|ans?|x|go|mo|to|h)|[x×]\d+", re.I)
_BORDS = " \t.,;!?…()«»\"'’“”"
_SEULS = {"merci", "parfait", "super", "génial", "genial", "nickel", "voila", "voilà", "envoyé", "envoye", "attends", "impeccable", "bonjour", "salut", "coucou",
          "demain", "exact", "exactement", "bisous", "mince", "désolé", "désolée", "daccord", "d'accord", "carrément", "bientôt", "évidemment", "vraiment", "pardon", "putain", "merde",
          "oublié", "changé", "pareil", "toujours", "jamais", "aucun", "aucune", "quoi", "lequel", "laquelle"}

_PETITS = set("bon ok pas ça ca le la les un une de du des mon ton son ma ta sa que qui où ou à a en plus trop très tout bien mal dans sur pour par ce cette mieux chiant relou mort nul "
              "the a an not in on".split())
_RE_COUPE = re.compile(r"[-/'’,.:+&()]")


def _ordinaire(c):
    """« 10h30-12h00 », « covid-19 » : des mots et des nombres courts, relies."""
    return all(not p or _RE_BANAL.fullmatch(p) or re.fullmatch(r"\d{1,4}|[A-ZÀ-Þ]?[a-zà-ÿ]+|[A-ZÀ-Þ]+", p) for p in _RE_COUPE.split(c))


def _classes(t):
    return sum(bool(re.search(m, t)) for m in (r"[a-zà-ÿ]", r"[A-ZÀ-Þ]", r"\d", r"[!-/:-@\[-`{-~]"))


def _bizarre(t):
    """Une suite qui n'est pas un mot, ou qu'elle soit."""
    c = t.strip(_BORDS)
    if re.match(r"(?:sk|pk|ghp|gho|xox[abp]|github_pat|AKIA)[-_]?\w[\w-]{14,}", c):          # cles d'API connues
        return True
    if len(c) < 8 or _ordinaire(c) or _RE_BANAL.fullmatch(c) or _RE_ADRESSE.match(c) or re.fullmatch(r"[+\d .()/-]+", c):
        return False
    if len(c) >= 20 and re.fullmatch(r"[\w./+=-]+", c) and re.search(r"\d", c) and re.search(r"[A-Za-z]", c):
        return True
    return _classes(t) >= 3 and bool(re.search(r"\d", c)) and not re.fullmatch(r"[A-ZÀ-Þ]?[a-zà-ÿ]+[-'’]?\d{1,2}[.,;!?…]*", t)


def _louche(t):
    """Pres d'un mot qui annonce un secret, on est bien moins exigeant."""
    c = t.strip(_BORDS)
    if len(c) < 3 or _RE_BANAL.fullmatch(c):
        return False
    if _RE_ADRESSE.match(c):
        return False
    return bool(re.search(r"\d", c) or re.search(r"\w[@#$%&*_+=!?~^|\\<>{}\[\]]+\w", c) or re.search(r"[a-zà-ÿ][A-ZÀ-Þ]", c) or re.search(r"\w@\w|\w\.\w{2,}$", c)
                or re.search(r"[#$%&*_+=~^|\\]", c))


def _seul(t):
    """Un message d'un seul mot, juste apres l'annonce : « Girafe »."""
    m = t.split()
    c = t.strip(_BORDS)
    return len(m) == 1 and len(c) >= 5 and c.lower() not in _SEULS and any(x.isalnum() for x in c) and not _RE_ADRESSE.match(c)


def _adresse(m):
    """L'acces ecrit dans une adresse : https://nom:secret@site, ?token=…"""
    a = re.sub(r"(://)[^/\s@]+@", r"\1" + MASQUE + "@", m.group(0))
    return re.sub(r"([?&#][^=&\s]*(?:pass|pwd|mdp|token|key|cle|code|secret|auth|sig|invite)[^=&\s]*=)[^&\s]+", r"\1" + MASQUE, a, flags=re.I)


def _valeur(m, tout):
    v = m.group("v").strip(_BORDS).lower()
    if not tout and (not v or v in _SEULS or v in _PETITS):
        return m.group(0)
    return m.group(0)[:m.start("v") - m.start()] + MASQUE


def masquer(textes):
    """[texte] dans l'ordre de la conversation -> [texte sans les secrets], meme longueur."""
    textes = [str(t or "") for t in textes]
    annonces = [bool(_RE_MOT.search(t)) for t in textes]
    out = []
    for i, t in enumerate(textes):
        pres = any(annonces[max(0, i - VOISINS):i + VOISINS + 1])
        if any(annonces[max(0, i - VOISINS):i]) and _seul(t):
            out.append(MASQUE)
            continue
        t = _RE_ADRESSE.sub(_adresse, t)
        if annonces[i]:
            t = _RE_DEUX_POINTS.sub(lambda m: _valeur(m, True), t)
            t = _RE_EST.sub(lambda m: _valeur(m, False), t)
        t = _RE_JETON.sub(lambda m: MASQUE if MASQUE not in m.group(0) and (_bizarre(m.group(0)) or pres and _louche(m.group(0))) else m.group(0), t)
        out.append(t)
    return out


def contient(textes):
    textes = [str(t or "") for t in textes]
    return masquer(textes) != textes


def masquer_conv(conv, place=1):
    """La meme chose pour des tuples (…, texte, …) ; place : rang du texte."""
    return [(*m[:place], t, *m[place + 1:]) for m, t in zip(conv, masquer([m[place] for m in conv]))]


def fiche(texte):
    """Une fiche envoyee a un modele : la meme regle, ligne par ligne."""
    return "\n".join(masquer(str(texte or "").split("\n")))

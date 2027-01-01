"""Fabrique les deux schémas de sécurité (français et anglais) à partir du même dessin.

Lancer : python3 docs/schemas/schema.py
"""
import pathlib
from xml.sax.saxutils import escape

T = {
    "fr": {
        "titre": "Une seule entrée, des sorties choisies", "sous": "Comment le hub protège des données personnelles sur un serveur à la maison",
        "app": "Appareils", "appx": ["Ordinateur", "Téléphone", "Tablette murale"], "lan": "Réseau local ou VPN",
        "net": "Internet", "net2": "aucun port ouvert", "net3": "sur la box", "srv": "Serveur à la maison, conteneurs Docker",
        "caddy": ["Seul conteneur", "à publier", "des ports", "TLS, CSP stricte", "443 et 2443"],
        "int": "Réseau « interne » : aucune sortie", "vault": "Coffre de mots de passe", "db": "Base de données",
        "hub": ["Hub", "sessions, droits,", "journal, relais"],
        "ag": "Réseau « agent »", "herm": ["Agent d'IA", "ni sortie, ni disque,", "ni clé d'API"],
        "mes": "Aucun réseau", "mesb": ["Mesures", "seul à voir Docker,", "éteint par défaut"], "fich": "fichier lu",
        "out": "Sorties, toutes facultatives",
        "outs": [("IA locale", "sur le réseau local"), ("Montres et sport", "jetons ou fichiers"), ("Météo, calendriers", "adresses choisies"),
                 ("Mails", "lecture seule"), ("IA en ligne", "domaine par domaine")],
        "bas": [("Entrer", ["Mot de passe haché,", "600 000 tours PBKDF2", "Deuxième validation", "par un autre appareil"]),
                ("Agir", ["Six niveaux de jetons", "Écritures de l'IA annulables", "ou à valider d'abord", "Journal des écritures"]),
                ("Garder", ["Corbeille de 30 jours", "Sauvegardes relues", "Relevés bancaires importés,", "sans accès à la banque"]),
                ("Prouver", ["Plus de 1 800 tests", "Ils échouent si un port", "s'ouvre ou si un réseau", "gagne une sortie"])],
    },
    "en": {
        "titre": "One way in, chosen ways out", "sous": "How the hub protects personal data on a home server",
        "app": "Devices", "appx": ["Computer", "Phone", "Wall tablet"], "lan": "Home network or VPN",
        "net": "Internet", "net2": "no open port", "net3": "on the router", "srv": "Home server, Docker containers",
        "caddy": ["Only container", "that publishes", "ports", "TLS, strict CSP", "443 and 2443"],
        "int": "“interne” network: no way out", "vault": "Password vault", "db": "Database",
        "hub": ["Hub", "sessions, rights,", "audit log, relay"],
        "ag": "“agent” network", "herm": ["AI agent", "no egress, no disk,", "no API key"],
        "mes": "No network", "mesb": ["Metrics", "only one to see", "Docker, off by default"], "fich": "file, read only",
        "out": "Ways out, all optional",
        "outs": [("Local AI", "on the home network"), ("Watches, sport", "tokens or files"), ("Weather, calendar", "chosen addresses"),
                 ("Email", "read only"), ("Online AI", "domain by domain")],
        "bas": [("Sign in", ["Hashed password,", "600,000 PBKDF2 rounds", "Second approval", "from another device"]),
                ("Act", ["Six token scopes", "AI writes can be undone", "or need approval first", "Writes are logged"]),
                ("Keep", ["30-day recycle bin", "Backups read back", "Bank statements imported,", "no access to the bank"]),
                ("Prove", ["Over 1,800 tests", "They fail if a port opens", "or if a closed network", "gains a way out"])],
    },
}
ICONES = {
    "ecran": "M3 4h18v12H3zM8 20h8M12 16v4", "tel": "M7 2h10v20H7zM11 18.500h2", "tablette": "M4 3h16v18H4zM10.500 18h3",
    "globe": "M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18M3 12h18M12 3c5 5 5 13 0 18M12 3c-5 5-5 13 0 18",
    "bouclier": "M12 2l8 3v6c0 5-3.500 9-8 11c-4.500-2-8-6-8-11V5zM8.500 12l2.500 2.500l4.500-5",
    "cadenas": "M5 11h14v10H5zM8 11V7a4 4 0 0 1 8 0v4M12 15v2",
    "base": "M4 6c0-4 16-4 16 0v12c0 4-16 4-16 0zM4 6c0 4 16 4 16 0M4 12c0 4 16 4 16 0",
    "maison": "M3 11l9-8l9 8M5 10v11h14V10M10 21v-6h4v6", "puce": "M6 6h12v12H6zM10 10h4v4h-4zM9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4",
    "jauge": "M4 18a9 9 0 1 1 16 0M12 14l4-5", "montre": "M7 7h10v10H7zM9 7V3h6v4M9 17v4h6v-4M12 10v2.500h2",
    "nuage": "M7 18a4.500 4.500 0 0 1 0-9a6 6 0 0 1 11 2a3.500 3.500 0 0 1 0 7z", "mail": "M3 5h18v14H3zM3 6l9 7l9-7",
    "etoile": "M12 3l2 7l7 2l-7 2l-2 7l-2-7l-7-2l7-2z", "cle": "M8 11a4 4 0 1 0 0 8a4 4 0 1 0 0-8M11 12l9-9M16 7l3 3",
    "main": "M4 12l5 5L20 6", "boite": "M3 4h18v5H3zM5 9v11h14V9M10 13h4", "loupe": "M10 3a7 7 0 1 0 0 14a7 7 0 1 0 0-14M15 15l6 6",
}
VERT, BLEU, AMBRE, ROUGE, VIOLET = "#5eead4", "#7cb7ff", "#ffc36b", "#ff7d7d", "#c4a7ff"


def dessiner(t, langue):
    o = []
    p = o.append

    def texte(x, y, s, taille=16, cls="t", ancre="start"):
        p(f'<text x="{x}" y="{y}" class="{cls}" font-size="{taille}" text-anchor="{ancre}">{escape(s)}</text>')

    def icone(nom, x, y, couleur, taille=24):
        p(f'<path d="{ICONES[nom]}" transform="translate({x} {y}) scale({taille / 24})" fill="none" stroke="{couleur}" '
          'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>')

    def boite(x, y, w, h, couleur, cls="b", r=14):
        p(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" class="{cls}" stroke="{couleur}"/>')

    def fleche(d, couleur, cls="f"):
        p(f'<path d="{d}" class="rail" stroke="{couleur}"/><path d="{d}" class="{cls}" stroke="{couleur}" marker-end="url(#m{couleur[1:]})"/>')

    p(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 900" width="1200" height="900" role="img" lang="{langue}" aria-labelledby="ti de">')
    p(f'<title id="ti">{escape(t["titre"])}</title><desc id="de">{escape(t["sous"])}</desc>')
    p('<defs><linearGradient id="fond" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#101b2d"/><stop offset="1" stop-color="#0a111d"/></linearGradient>'
      '<linearGradient id="coeur" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#1d4f58"/><stop offset="1" stop-color="#16343f"/></linearGradient>')
    for c in (VERT, BLEU, AMBRE, ROUGE, VIOLET):
        p(f'<marker id="m{c[1:]}" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="9" markerHeight="9" markerUnits="userSpaceOnUse" orient="auto"><path d="M0 0L10 5L0 10z" fill="{c}"/></marker>')
    p('</defs><style>text{font-family:-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif}.t{fill:#f2f6fc;font-weight:600}'
      '.s{fill:#a9b8cc}.b{fill:#182539;stroke-width:1.5}.z{fill:#ffffff08;stroke-width:1.5}.d{fill:#ffffff05;stroke-width:1.5;stroke-dasharray:6 6}'
      '.h{fill:url(#coeur);stroke-width:2.5}.rail{fill:none;stroke-width:2;opacity:.3}.f{fill:none;stroke-width:2.5;stroke-dasharray:7 9;animation:a 1.6s linear infinite}'
      '@keyframes a{to{stroke-dashoffset:-32}}@media (prefers-reduced-motion:reduce){.f{animation:none;stroke-dasharray:none}}</style>')
    p('<rect width="1200" height="900" rx="24" fill="url(#fond)"/>')
    texte(36, 58, t["titre"], 32)
    texte(36, 88, t["sous"], 18, "s")

    # Appareils, et Internet qui n'entre pas
    boite(30, 130, 210, 300, BLEU)
    texte(50, 165, t["app"], 19)
    for i, (ic, nom) in enumerate(zip(("ecran", "tel", "tablette"), t["appx"])):
        icone(ic, 50, 190 + 58 * i, BLEU, 28)
        texte(92, 210 + 58 * i, nom, 17)
    texte(50, 402, t["lan"], 16, "s")
    boite(30, 480, 210, 140, ROUGE, "d")
    icone("globe", 50, 500, ROUGE, 28)
    texte(92, 521, t["net"], 19)
    texte(50, 562, t["net2"], 16, "s")
    texte(50, 586, t["net3"], 16, "s")

    # Serveur
    boite(290, 110, 620, 530, "#3a4d68", "z", 20)
    icone("maison", 308, 122, "#a9b8cc", 20)
    texte(338, 139, t["srv"], 17, "s")
    boite(310, 190, 155, 230, VERT)
    icone("bouclier", 326, 206, VERT, 28)
    texte(364, 227, "Caddy", 19)
    for i, l in enumerate(t["caddy"]):
        texte(326, 262 + 23 * i + (14 if i > 2 else 0), l, 15, "s")
    boite(490, 158, 400, 272, VERT, "z")
    texte(508, 184, t["int"], 16, "s")
    boite(700, 198, 176, 68, VERT)
    icone("cadenas", 712, 218, VERT, 24)
    texte(744, 226, "Vaultwarden", 16)
    texte(744, 248, t["vault"] if len(t["vault"]) < 16 else "mots de passe", 14, "s")
    boite(508, 276, 160, 130, VERT, "h")
    texte(526, 312, t["hub"][0], 24)
    texte(526, 342, t["hub"][1], 16, "s")
    texte(526, 364, t["hub"][2], 16, "s")
    boite(700, 306, 176, 66, VERT)
    icone("base", 712, 326, VERT, 24)
    texte(744, 334, "PostgreSQL", 16)
    texte(744, 356, t["db"], 14, "s")
    boite(490, 458, 196, 164, VIOLET, "z")
    texte(506, 484, t["ag"], 16, "s")
    boite(504, 500, 168, 108, VIOLET)
    icone("puce", 516, 512, VIOLET, 24)
    texte(550, 530, t["herm"][0], 17)
    texte(516, 562, t["herm"][1], 15, "s")
    texte(516, 584, t["herm"][2], 15, "s")
    boite(704, 458, 186, 164, AMBRE, "d")
    texte(720, 484, t["mes"], 16, "s")
    boite(716, 500, 162, 108, AMBRE)
    icone("jauge", 728, 512, AMBRE, 24)
    texte(762, 530, t["mesb"][0], 17)
    texte(728, 562, t["mesb"][1], 14, "s")
    texte(728, 584, t["mesb"][2], 14, "s")

    # Sorties
    texte(960, 139, t["out"], 16, "s")
    for i, (ic, (a, b)) in enumerate(zip(("puce", "montre", "nuage", "mail", "etoile"), t["outs"])):
        y, c = 158 + 97 * i, VIOLET if i in (0, 4) else BLEU
        boite(960, y, 212, 78, c)
        icone(ic, 974, y + 25, c, 28)
        texte(1014, y + 34, a, 16)
        texte(1014, y + 57, b, 14, "s")
        fleche(f"M934 {y + 39}H956", c)

    # Chemins
    fleche("M240 305H306", BLEU)
    fleche("M465 232H696", VERT)
    fleche("M465 342H504", VERT)
    fleche("M668 339H696", VERT)
    fleche("M654 406V496", VIOLET)
    fleche("M862 500V394H672", AMBRE)
    for d in ("M668 286H934", "M934 286V197", "M934 286V585"):
        p(f'<path d="{d}" class="rail" stroke="{BLEU}"/><path d="{d}" class="f" stroke="{BLEU}"/>')
    p(f'<path d="M240 550H268" stroke="{ROUGE}" stroke-width="2.5"/><path d="M262 538l24 24M286 538l-24 24" stroke="{ROUGE}" stroke-width="4" stroke-linecap="round"/>')
    texte(850, 448, t["fich"], 14, "s", "end")

    # Quatre garanties
    for i, (ic, (a, lignes)) in enumerate(zip(("cle", "main", "boite", "loupe"), t["bas"])):
        x = 30 + 289 * i
        boite(x, 670, 275, 196, "#3a4d68")
        icone(ic, x + 18, 688, VERT, 26)
        texte(x + 56, 708, a, 20)
        for j, l in enumerate(lignes):
            texte(x + 18, 746 + 27 * j, l, 17, "s")
    p("</svg>\n")
    return "\n".join(o)


if __name__ == "__main__":
    ici = pathlib.Path(__file__).parent
    for langue, t in T.items():
        (ici / f"securite-{langue}.svg").write_text(dessiner(t, langue), encoding="utf-8")

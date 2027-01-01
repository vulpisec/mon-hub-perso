"""montre_fichiers.py — les montres sans connecteur : leurs donnees arrivent par fichier, ou par un script.

Trois entrees, toutes rangees au meme endroit que les connecteurs (montre.enregistrer_*) :
  - l'export d'Apple Sante (export.zip) : tout ce qu'une montre a ecrit dans l'appli Sante d'un iPhone ;
  - un tableau CSV, une ligne par jour, avec les colonnes de COLONNES (noms francais ou anglais) ;
  - POST /api/montre/jours, les memes colonnes en JSON, pour un script muni d'un jeton « ecriture »
    (ex. un raccourci du telephone, ou un programme qui lit Health Connect sur Android).
Les seances, elles, passent par leurs fichiers .fit, .gpx ou .tcx (page Seances).
"""
import csv
import datetime
import io
import json
import zipfile
from xml.parsers import expat

from fastapi import APIRouter, Body, File, HTTPException, UploadFile

import montre

router = APIRouter()

TAILLE_MAX = 600 * 1024 * 1024               # un export Apple Sante de plusieurs annees est gros
TAILLE_XML_MAX = 6 * 1024 ** 3               # lu au fil de l'eau, jamais garde en memoire
TAILLE_TABLEAU_MAX = 5 * 1024 * 1024
JOURS_GARDES = 400
LIGNES_MAX = 4000
ECART_NUIT = datetime.timedelta(minutes=90)  # au-dela, deux sommeils differents (une sieste, par exemple)
NUIT_MIN_S = 2 * 3600

# nom du hub -> (autres noms acceptes, minimum, maximum). Durees en minutes.
COLONNES = {
    "score": (("sleep_score",), 0, 100), "duree_min": (("sleep_minutes", "duration_min"), 30, 1200),
    "profond_min": (("deep_min",), 0, 900), "leger_min": (("light_min",), 0, 900), "paradoxal_min": (("rem_min",), 0, 900),
    "eveil_min": (("awake_min",), 0, 900), "fc": (("hr_avg", "heart_rate"), 25, 200), "vfc": (("hrv", "rmssd"), 1, 400),
    "respiration": (("breathing_rate",), 4, 60), "pas": (("steps",), 0, 200000),
    "kcal_total": (("calories", "total_kcal"), 0, 20000), "kcal_actives": (("active_kcal",), 0, 20000),
}
TEXTES = {"date": ("day", "jour"), "coucher": ("sleep_start", "bedtime"), "lever": ("sleep_end", "wake_time")}


# ---------------------------------------------------------------------------
# Une journee : CSV et JSON
# ---------------------------------------------------------------------------
def _valeur(ligne, nom, autres):
    return next((ligne[c] for c in (nom, *autres) if ligne.get(c) not in (None, "")), None)


def _instant(texte, date, veille=False):
    """« 23:15 » ou une date ISO complete -> instant avec fuseau."""
    texte = str(texte).strip().replace("Z", "+00:00")
    if len(texte) <= 8 and ":" in texte:
        h = datetime.time.fromisoformat(texte.zfill(5))
        jour = date - datetime.timedelta(days=1) if veille and h.hour >= 12 else date
        return datetime.datetime.combine(jour, h, montre.FUSEAU)
    t = datetime.datetime.fromisoformat(texte)
    return t if t.tzinfo else t.replace(tzinfo=montre.FUSEAU)


def ranger_jour(ligne):
    """Verifie puis range une journee. Leve ValueError avec une phrase lisible."""
    ligne = {str(k).strip().lower(): v for k, v in ligne.items() if k}
    try:
        date = datetime.date.fromisoformat(str(_valeur(ligne, "date", TEXTES["date"]))[:10])
    except ValueError:
        raise ValueError("date absente ou illisible (attendu : 2026-10-15)")
    if not datetime.date(2000, 1, 1) <= date <= datetime.date.today() + datetime.timedelta(days=1):
        raise ValueError("date hors limites")
    v = {}
    for nom, (autres, mini, maxi) in COLONNES.items():
        brut = _valeur(ligne, nom, autres)
        if brut is None:
            continue
        try:
            v[nom] = float(str(brut).replace(",", ".").replace(" ", ""))
        except ValueError:
            raise ValueError(f"{nom} : nombre illisible")
        if not mini <= v[nom] <= maxi:
            raise ValueError(f"{nom} : valeur hors limites ({mini} à {maxi})")
    try:
        debut, fin = (_instant(x, date, nom == "coucher") if x else None
                      for nom, x in ((n, _valeur(ligne, n, TEXTES[n])) for n in ("coucher", "lever")))
    except ValueError:
        raise ValueError("coucher ou lever illisible (attendu : 23:15)")
    if debut and fin and not 0 < (fin - debut).total_seconds() <= 86400:
        raise ValueError("le lever doit suivre le coucher, à moins de 24 h")
    s = lambda nom: round(v[nom] * 60) if nom in v else None
    phases = [x for x in (s("profond_min"), s("leger_min"), s("paradoxal_min")) if x is not None]
    duree = s("duree_min") or sum(phases) or (round((fin - debut).total_seconds()) - (s("eveil_min") or 0) if debut and fin else None)
    if not (duree or v):
        raise ValueError("aucune mesure reconnue sur cette ligne")
    if duree:
        montre.enregistrer_nuit(date, debut, fin, duree, v.get("score"), s("profond_min"), s("leger_min"), s("paradoxal_min"), s("eveil_min"))
    if any(k in v for k in ("fc", "vfc", "respiration")):
        montre.enregistrer_recuperation(date, rmssd_ms=v.get("vfc"), respiration=v.get("respiration"), fc=v.get("fc"))
    if any(k in v for k in ("pas", "kcal_total", "kcal_actives")):
        montre.enregistrer_activite(date, int(v["pas"]) if "pas" in v else None, v.get("kcal_total"), v.get("kcal_actives"))


def _ranger_liste(lignes):
    if len(lignes) > LIGNES_MAX:
        raise HTTPException(400, f"Au plus {LIGNES_MAX} jours à la fois.")
    rangees, refusees = 0, []
    for i, l in enumerate(lignes, 1):
        try:
            if not isinstance(l, dict):
                raise ValueError("objet attendu")
            ranger_jour(l)
            rangees += 1
        except ValueError as e:
            refusees.append({"ligne": i, "raison": str(e)})
    return {"jours": rangees, "refusees": refusees[:20], "nb_refusees": len(refusees)}


def _csv(brut):
    try:
        texte = brut.decode("utf-8-sig")
    except UnicodeDecodeError:
        texte = brut.decode("cp1252", "replace")
    entete = texte.split("\n", 1)[0]
    return list(csv.DictReader(io.StringIO(texte), delimiter=max(";,\t", key=entete.count)))


# ---------------------------------------------------------------------------
# Export Apple Sante
# ---------------------------------------------------------------------------
PHASES = {"AsleepDeep": "deep", "AsleepCore": "light", "AsleepREM": "rem", "AsleepUnspecified": "light", "Asleep": "light", "Awake": "wake"}
ETATS = {"deep": "SLEEP_STATE_NON_REM3", "light": "SLEEP_STATE_NON_REM2", "rem": "SLEEP_STATE_REM", "wake": "SLEEP_STATE_WAKE"}


class _Apple:
    """Lit export.xml au fil de l'eau et ne garde que des totaux : plusieurs Go passent sans remplir la memoire."""

    def __init__(self):
        self.limite = (datetime.datetime.now() - datetime.timedelta(days=JOURS_GARDES)).strftime("%Y-%m-%d")
        self.sommeil, self.jours, self.fc, self.resp, self.seances = {}, {}, {}, {}, []

    def debut(self, nom, a):
        quand = a.get("startDate") or ""
        if nom == "WorkoutStatistics" and self.seances and self.seances[-1]["ouverte"]:
            genre, v = a.get("type") or "", montre._f(a.get("sum"))
            if v is not None and "Distance" in genre:
                self.seances[-1]["distance_m"] = v * {"km": 1000, "mi": 1609.344, "m": 1}.get(a.get("unit"), 1000)
            elif v is not None and "ActiveEnergy" in genre:
                self.seances[-1]["kcal"] = v / 4.184 if a.get("unit") == "kJ" else v
            elif "HeartRate" in genre:
                self.seances[-1].update({c: round(montre._f(a.get(k))) for c, k in (("hr_avg", "average"), ("hr_max", "maximum")) if montre._f(a.get(k))})
        if quand[:10] < self.limite:
            return
        if nom == "Workout":
            genre = (a.get("workoutActivityType") or "").replace("HKWorkoutActivityType", "")
            unite = {"min": 60, "s": 1, "hr": 3600}.get(a.get("durationUnit") or "min", 60)
            self.seances.append({"ident": "apple:" + quand, "debut": self.date(quand), "sport": genre.upper(), "ouverte": True,
                                 "duree_s": round((montre._f(a.get("duration")) or 0) * unite) or None})
        elif nom == "Record":
            genre = (a.get("type") or "").rsplit("Identifier", 1)[-1]
            if genre == "SleepAnalysis":
                phase = PHASES.get((a.get("value") or "").replace("HKCategoryValueSleepAnalysis", ""))
                if phase:
                    self.sommeil.setdefault(a.get("sourceName"), []).append((self.date(quand), self.date(a.get("endDate")), phase))
                return
            v = montre._f(a.get("value"))
            if v is None:
                return
            if genre in ("StepCount", "ActiveEnergyBurned", "BasalEnergyBurned"):
                # Le telephone et la montre comptent les memes pas : une somme par source, puis la plus grande.
                if a.get("unit") == "kJ":
                    v /= 4.184
                cle = (quand[:10], genre, a.get("sourceName"))
                self.jours[cle] = self.jours.get(cle, 0) + v
            elif genre in ("HeartRate", "RespiratoryRate"):
                table = self.fc if genre == "HeartRate" else self.resp
                case = int(self.date(quand).timestamp()) // 300
                n, total = table.get(case, (0, 0.0))
                table[case] = (n + 1, total + v)

    def fin(self, nom):
        if nom == "Workout" and self.seances:
            self.seances[-1]["ouverte"] = False

    @staticmethod
    def date(texte):
        return datetime.datetime.strptime(texte, "%Y-%m-%d %H:%M:%S %z")

    def _nuits(self):
        """Par date de reveil, le plus long sommeil ; entre deux sources, celle qui a mesure le plus."""
        nuits = {}
        for segments in self.sommeil.values():
            groupes = []
            for seg in sorted(segments):
                if groupes and seg[0] - max(x[1] for x in groupes[-1][-3:]) <= ECART_NUIT:
                    groupes[-1].append(seg)
                else:
                    groupes.append([seg])
            for g in groupes:
                dort = sum((f - d).total_seconds() for d, f, p in g if p != "wake")
                jour = max(x[1] for x in g).astimezone(montre.FUSEAU).date()
                if dort >= NUIT_MIN_S and dort > nuits.get(jour, (0,))[0]:
                    nuits[jour] = (dort, g)
        return nuits

    def _points(self, table, debut, fin):
        cases = range(int(debut.timestamp()) // 300, int(fin.timestamp()) // 300 + 1)
        return [[datetime.datetime.fromtimestamp(c * 300, montre.FUSEAU).strftime("%H:%M"), round(table[c][1] / table[c][0], 1)]
                for c in cases if c in table]

    def ranger(self):
        nuits = self._nuits()
        for jour, (dort, g) in nuits.items():
            debut, fin = g[0][0], max(x[1] for x in g)
            total = lambda p: round(sum((f - d).total_seconds() for d, f, q in g if q == p))
            fc, resp = self._points(self.fc, debut, fin), self._points(self.resp, debut, fin)
            detail = any(p in ("deep", "rem") for _, _, p in g)
            montre.enregistrer_nuit(jour, debut, fin, round(dort), None, total("deep") if detail else None, total("light") if detail else None,
                                    total("rem") if detail else None, total("wake"), fc=fc,
                                    hypnogram=[{"offset": int((d - debut).total_seconds()), "etat": ETATS[p]} for d, _, p in g] if detail else None)
            moyenne = lambda pts: round(sum(p[1] for p in pts) / len(pts), 1) if pts else None
            if fc or resp:
                montre.enregistrer_recuperation(jour, respiration=moyenne(resp), fc=moyenne(fc), resp=resp)
        jours = {}
        for (jour, genre, _), v in self.jours.items():
            jours.setdefault(jour, {})[genre] = max(v, jours.get(jour, {}).get(genre, 0))
        for jour, t in jours.items():
            actives, base = t.get("ActiveEnergyBurned"), t.get("BasalEnergyBurned")
            montre.enregistrer_activite(jour, round(t["StepCount"]) if "StepCount" in t else None,
                                        round(actives + base) if actives and base else None, round(actives) if actives else None)
        for s in self.seances:
            s.pop("ouverte")
            montre.enregistrer_entrainement(**s)
        return {"nuits": len(nuits), "jours": len(jours), "seances": len(self.seances)}


def _apple(flux):
    lecture, p = _Apple(), expat.ParserCreate()

    def entite(*a):
        raise ValueError("Fichier refusé : il contient une déclaration d'entités.")
    p.EntityDeclHandler, p.StartElementHandler, p.EndElementHandler = entite, lecture.debut, lecture.fin
    lus = 0
    try:
        while bloc := flux.read(1 << 20):
            lus += len(bloc)
            if lus > TAILLE_XML_MAX:
                raise ValueError("Export trop volumineux.")
            p.Parse(bloc, False)
        p.Parse(b"", True)
    except expat.ExpatError:
        raise ValueError("Cet export est abîmé ou incomplet.")
    return lecture.ranger()


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@router.post("/api/montre/fichier")
def montre_fichier(fichier: UploadFile = File(...)):
    """export.zip d'Apple Sante, ou tableau .csv / .json d'une ligne par jour."""
    f = fichier.file
    f.seek(0, 2)
    taille = f.tell()
    f.seek(0)
    if taille > TAILLE_MAX:
        raise HTTPException(400, "Fichier trop volumineux.")
    try:
        if f.read(2) == b"PK":
            with zipfile.ZipFile(f) as z:
                nom = next((n for n in z.namelist() if n.rsplit("/", 1)[-1].lower() in ("export.xml", "exportation.xml", "exporter.xml")), None)
                if not nom:
                    raise ValueError("Ce zip n'est pas un export d'Apple Santé (export.xml absent).")
                with z.open(nom) as flux:
                    bilan = _apple(flux)
        else:
            f.seek(0)
            if f.read(200).lstrip(b"\xef\xbb\xbf \r\n").startswith(b"<"):
                f.seek(0)
                bilan = _apple(f)
            else:
                if taille > TAILLE_TABLEAU_MAX:
                    raise ValueError("Tableau trop volumineux.")
                f.seek(0)
                brut = f.read()
                if brut.lstrip(b"\xef\xbb\xbf \r\n")[:1] in (b"[", b"{"):
                    d = json.loads(brut)
                    bilan = _ranger_liste(d.get("jours") or [] if isinstance(d, dict) else d)
                else:
                    bilan = _ranger_liste(_csv(brut))
    except zipfile.BadZipFile:
        raise HTTPException(400, "Ce fichier zip est abîmé.")
    except ValueError as e:
        raise HTTPException(400, "Fichier JSON illisible." if isinstance(e, json.JSONDecodeError) else str(e)[:200])
    try:
        import sport_fit
        sport_fit.maj_fc_repos_auto()
    except Exception as e:
        print("Sport : FC de repos automatique :", e)
    return bilan


@router.post("/api/montre/jours")
def montre_jours(payload: dict = Body(...)):
    """{"jours": [{"date": "2026-10-15", "coucher": "23:15", "lever": "06:50", "pas": 8200, ...}]}"""
    jours = payload.get("jours")
    if not isinstance(jours, list) or not jours:
        raise HTTPException(400, "Liste « jours » attendue.")
    return _ranger_liste(jours)

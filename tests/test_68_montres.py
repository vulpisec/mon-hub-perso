"""test_68_montres.py — montre connectee : trois marques, et les autres par fichier.

Les services des marques sont simules, rien ne sort. Les reponses imitent ce que les marques publient
(exemples de la documentation de Coros, client officiel de Garmin) : un vrai compte peut differer.
"""
import base64
import datetime
import io
import json
import time
import urllib.error
import urllib.parse
import zipfile

import pytest

import montre
import montre_coros
import montre_garmin
import montre_polar
import sport_fit
from conftest import executer
from test_27_appli_sport import fabriquer

UTC = datetime.timezone.utc
AUJ = datetime.datetime.now(montre.FUSEAU).date()
HIER = AUJ - datetime.timedelta(days=1)


class Reponse(io.BytesIO):
    def __init__(self, corps, statut=200, genre="application/json"):
        super().__init__(corps if isinstance(corps, bytes) else json.dumps(corps).encode())
        self.status, self.headers = statut, {"Content-Type": genre}


@pytest.fixture
def service(monkeypatch):
    """Faux service : « routes » associe un bout d'adresse a une reponse ou a une fonction ; « recues » garde les demandes."""
    faux = type("Service", (), {"routes": {}, "recues": []})()

    def ouvrir(req, timeout=0):
        faux.recues.append(req)
        for motif, rep in faux.routes.items():
            if motif in req.full_url:
                rep = rep(req) if callable(rep) else rep
                if isinstance(rep, int):
                    raise urllib.error.HTTPError(req.full_url, rep, "", {}, io.BytesIO(b""))
                return rep if isinstance(rep, Reponse) else Reponse(rep)
        raise urllib.error.HTTPError(req.full_url, 404, "", {}, io.BytesIO(b""))

    monkeypatch.setattr(montre_garmin, "_ouvrir", ouvrir)
    monkeypatch.setattr(montre_coros, "_ouvrir", ouvrir)
    monkeypatch.setattr(montre_polar.urllib.request, "urlopen", ouvrir)
    for cle in ("POLAR_CLIENT_ID", "POLAR_CLIENT_SECRET", "GARMIN_CLE_API"):
        monkeypatch.setenv(cle, "essai")
    return faux


def relier(marque, **plus):
    montre._enregistrer_jetons(marque, {"access_token": "jeton", "refresh_token": "suite", "expires_in": 3600, **plus}, nouveau=True)


def une(sql, *params):
    return executer(sql, params)[0]


# ----- Commun -----
def test_rien_de_configure(connecte):
    s = connecte.get("/api/montre/status").json()
    assert not s["connecte"] and [m["cle"] for m in s["marques"]] == ["polar", "garmin", "coros"]
    assert connecte.get("/api/montre/connecter?marque=garmin").status_code == 400
    assert connecte.get("/api/montre/connecter?marque=inconnue").status_code == 400
    assert connecte.post("/api/montre/sync").json()["ok"] is False


def test_une_seule_marque_a_la_fois_et_jetons_jamais_renvoyes(connecte):
    relier("polar")
    relier("coros", client_id="c1")
    assert executer("SELECT marque, client_id FROM montre_compte") == [("coros", "c1")]
    texte = connecte.get("/api/montre/status").text
    assert "jeton" not in texte and "suite" not in texte
    assert connecte.delete("/api/montre").json()["ok"] and not connecte.get("/api/montre/status").json()["connecte"]


def test_retour_sans_demande_refuse(connecte):
    assert "expirée" in connecte.get("/api/montre/callback?code=x&state=invente").text
    assert executer("SELECT 1 FROM montre_compte") == []


def test_autorisation_retiree_signalee(connecte, service):
    relier("polar", expires_in=-10)
    service.routes["oauth2/token"] = 401
    r = connecte.post("/api/montre/sync").json()
    assert not r["ok"] and "reconnecte" in r["raison"]
    assert "reconnecte" in connecte.get("/api/montre/status").json()["erreur"]


def test_synchro_en_retard_alerte_avec_la_raison(connecte):
    relier("garmin")
    executer("UPDATE montre_compte SET derniere_synchro=now() - interval '2 days', derniere_erreur='pas reçu : nuits'", lire=False)
    a = [x for x in connecte.post("/api/alertes/verifier").json()["alertes"] if x["module"] == "montre"]
    assert len(a) == 1 and "pas reçu : nuits" in a[0]["detail"]


# ----- Polar -----
def test_polar_de_la_connexion_aux_donnees(connecte, service, monkeypatch):
    monkeypatch.setattr(montre.threading, "Thread", lambda target, daemon: type("T", (), {"start": lambda s: None})())
    url = connecte.get("/api/montre/connecter?marque=polar").json()["url"]
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    assert url.startswith("https://flow.polar.com/") and q["redirect_uri"][0].endswith("/api/montre/callback")
    service.routes["oauth2/token"] = {"access_token": "jeton", "expires_in": 3600}
    assert "Montre connectée" in connecte.get("/api/montre/callback?code=c&state=" + q["state"][0]).text
    assert "expirée" in connecte.get("/api/montre/callback?code=c&state=" + q["state"][0]).text       # usage unique

    api, valides = montre_polar.API, []
    transaction = lambda genre: (lambda req: valides.append(genre) or {} if req.get_method() == "PUT" else
                                 {genre: [f"{api}/users/42/{genre}/1"]} if req.get_method() == "GET" else {"transaction-id": 5})
    service.routes = {
        "/users/sleep": {"nights": [{"date": str(AUJ), "polar_user": api + "/users/42", "sleep_start_time": f"{HIER}T23:00:00+01:00",
                                     "sleep_end_time": f"{AUJ}T07:00:00+01:00", "light_sleep": 14400, "deep_sleep": 5400, "rem_sleep": 6000,
                                     "total_interruption_duration": 1200, "sleep_score": 82, "hypnogram": {"23:00": 2, "00:10": 4},
                                     "heart_rate_samples": {"23:05": 55, "23:10": 0}}]},
        "/users/nightly-recharge": {"recharges": [{"date": str(AUJ), "heart_rate_variability_avg": 51, "breathing_rate_avg": 15,
                                                   "heart_rate_avg": 52, "nightly_recharge_status": 4}]},
        "/users/cardio-load": [{"date": str(AUJ), "cardio_load_status": "PRODUCTIVE", "cardio_load_ratio": 1.1}],
        "/users/42/activity-log/1": {"date": str(AUJ), "active-steps": 8200, "calories": 2500, "active-calories": 700},
        "/users/42/exercises/1": {"id": 9, "start-time": f"{HIER}T18:00:00", "sport": "RUNNING", "duration": "PT45M", "calories": 480,
                                  "heart-rate": {"average": 141, "maximum": 165}},
        "/users/42/activity-transactions": transaction("activity-log"), "/users/42/exercise-transactions": transaction("exercises")}
    assert connecte.post("/api/montre/sync").json() == {"ok": True, "echecs": []}
    n = connecte.get("/api/montre/nuit").json()["nuit"]
    assert (n["score"], n["duree_s"], n["hrv_ms"], n["freq_resp"], n["fc_nocturne"]) == (82, 25800, 51, 15, 52)
    assert n["efficiency"] == 89.6 and len(n["hypnogram"]) == 2 and n["courbes"]["fc"] == [[300, 55.0]]
    assert connecte.get("/api/montre/resume").json()["pas_jour"] == 8200
    assert connecte.get("/api/montre/cardio").json()["statut"] == "PRODUCTIVE"
    assert une("SELECT duree_s, hr_avg FROM montre_entrainement") == (2700, 141)
    assert valides == ["activity-log", "exercises"]                      # validees APRES le rangement


def test_polar_n_envoie_pas_son_jeton_ailleurs(service):
    with pytest.raises(ValueError):
        montre_polar._appel("jeton", "https://autre.example/v3/users")
    assert service.recues == []


# ----- Garmin -----
def jwt(secondes):
    corps = base64.urlsafe_b64encode(json.dumps({"exp": time.time() + secondes}).encode()).rstrip(b"=").decode()
    return f"a.{corps}.b".encode()


def zip_de(nom, octets):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr(nom, octets)
    return b.getvalue()


def garmin(service, fichier):
    ms = lambda j, h: int(datetime.datetime(j.year, j.month, j.day, h, tzinfo=UTC).timestamp() * 1000)
    service.routes = {
        "personal-api-key/token": lambda r: Reponse(jwt(86400)),
        "dailySleep?date=" + str(AUJ): {"dailySleepDTO": {
            "calendarDate": str(AUJ), "sleepTimeSeconds": 27000, "deepSleepSeconds": 5400, "lightSleepSeconds": 15600, "remSleepSeconds": 6000,
            "awakeSleepSeconds": 900, "sleepStartTimestampGMT": ms(HIER, 22), "sleepEndTimestampGMT": ms(AUJ, 6),
            "averageRespirationValue": 14, "sleepScores": {"overall": {"value": 79}}}},
        "dailySleep": {"dailySleepDTO": {"calendarDate": None, "sleepTimeSeconds": None}},
        "/hrv-service/hrv/" + str(AUJ): {"hrvSummary": {"lastNightAvg": 48}, "hrvReadings": [{"hrvValue": 50, "readingTimeGMT": f"{HIER}T23:05:00.0"}]},
        "dailysummaries": {"data": [{"calendarDate": str(AUJ), "totalSteps": 9100, "totalKilocalories": 2600, "activeKilocalories": 800}]},
        "search/activities": [{"activityId": 77, "startTimeGMT": "2026-12-20 11:00:00", "activityType": {"typeKey": "lap_swimming"},
                               "duration": 1800.4, "distance": 1000, "calories": 300, "averageHR": 130, "maxHR": 150}],
        "files/activity/77": lambda r: Reponse(zip_de("77_ACTIVITY.fit", fichier)),
    }


def test_garmin_par_cle_personnelle(connecte, service, monkeypatch):
    monkeypatch.setattr(montre.threading, "Thread", lambda target, daemon: type("T", (), {"start": lambda s: None})())
    garmin(service, fabriquer(longueurs=40, bassin=25.0))
    assert connecte.get("/api/montre/connecter?marque=garmin").json() == {"url": None, "connecte": True}
    assert service.recues[0].get_header("Authorization") == "ApiKey essai"
    assert connecte.post("/api/montre/sync").json() == {"ok": True, "echecs": []}
    assert all(r.get_header("Authorization").startswith("Bearer ") for r in service.recues[1:])
    n = connecte.get("/api/montre/nuit").json()["nuit"]
    assert (n["date"], n["score"], n["duree_s"], n["hrv_ms"], n["freq_resp"], n["deep_s"]) == (str(AUJ), 79, 27000, 48, 14, 5400)
    assert une("SELECT count(*) FROM montre_sommeil") == (1,)                # une nuit vide n'est pas enregistree
    assert une("SELECT pas, kcal_actives FROM montre_activite") == (9100, 800)
    assert connecte.get("/api/sport/seances").json()["seances"][0]["sport"] == "natation"
    # Deuxieme passage : deux nuits relues au lieu de quatorze, le fichier n'est pas redemande.
    service.recues.clear()
    connecte.post("/api/montre/sync")
    assert len([r for r in service.recues if "dailySleep" in r.full_url]) == 2
    assert not [r for r in service.recues if "files/activity" in r.full_url]


def test_garmin_fichier_refuse_abandonne_apres_trois_essais(connecte, service):
    garmin(service, b"pas un fit")
    relier("garmin")
    for _ in range(4):
        r = connecte.post("/api/montre/sync").json()
    assert r["ok"] and len([x for x in service.recues if "files/activity" in x.full_url]) == 3
    service.routes["files/activity/77"] = lambda x: pytest.fail("redemande")


def test_garmin_cle_expiree_et_service_en_panne(connecte, service):
    relier("garmin", expires_in=-10)
    service.routes = {"personal-api-key/token": 401}
    assert "reconnecte" in connecte.post("/api/montre/sync").json()["raison"]
    service.routes = {"personal-api-key/token": lambda r: Reponse(jwt(86400)), "garmin.com": 429}
    r = connecte.post("/api/montre/sync").json()
    assert not r["ok"] and connecte.get("/api/montre/status").json()["derniere_synchro"] is None


# ----- Coros -----
SOMMEIL = """Sleep Overview

2026-10-15
Sleep Score: 91
Daily Sleep: 7h 57min (incl. naps)
Main Sleep (asleep): 7h 57min
Deep Sleep Ratio: 27%
Light Sleep Ratio: 41%
REM Ratio: 31%
Awake Time: 5 min
Main Sleep Window: 2026-10-15 00:28 - 2026-10-15 08:30
Naps Total: 0 min
"""
SEANCES = """Sport Records — 2026-09-19 to 2026-10-18 (1 records)

1. Outdoor Run — 2026-10-03
   Duration: 2:12:38 | Distance: 12.03 km
   Average Pace: 11:01 /km
   labelId: 478000111 | sportType: 100 | startTimestamp: 1791010800 | endTimestamp: 1791018758
"""


def coros(service, **textes):
    def outil(req):
        p = json.loads(req.data)["params"]
        texte = textes.get(p["name"])
        corps = {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": texte}]} if texte is not None else {"isError": True}}
        return Reponse(("event: message\ndata: " + json.dumps(corps) + "\n\n").encode(), genre="text/event-stream")
    service.routes = {"/connect/register": {"client_id": "client-hub"}, "/oauth2/token": {"access_token": "jeton", "refresh_token": "neuf", "expires_in": 2592000},
                      "fichiers.example": lambda r: Reponse(fabriquer(longueurs=4, bassin=25.0)), "/mcp": outil}


def test_coros_client_public_avec_pkce(connecte, service, monkeypatch):
    monkeypatch.setattr(montre.threading, "Thread", lambda target, daemon: type("T", (), {"start": lambda s: None})())
    coros(service)
    url = connecte.get("/api/montre/connecter?marque=coros").json()["url"]
    q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(url).query).items()}
    assert url.startswith("https://mcpeu.coros.com/oauth2/authorize") and q["code_challenge_method"] == "S256"
    assert "Montre connectée" in connecte.get("/api/montre/callback?code=c&state=" + q["state"]).text
    envoye = urllib.parse.parse_qs(service.recues[-1].data.decode())
    secret = envoye["code_verifier"][0]
    import hashlib
    assert q["code_challenge"] == base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()).rstrip(b"=").decode()
    assert executer("SELECT marque, client_id FROM montre_compte") == [("coros", "client-hub")]


def test_coros_lecture_des_textes(connecte, service):
    coros(service, querySleepOverview=SOMMEIL, querySportRecords=SEANCES, querySleepHrv="2026-10-15\nAverage HRV: 46 ms\nNormal Range: 40 - 55 ms",
          queryDailyHealthData="2026-10-15\nSteps: 12,345", queryActivityFitFileDownloadUrls="run.fit: https://fichiers.example/run.fit?sig=1")
    relier("coros", client_id="c")
    assert connecte.post("/api/montre/sync").json() == {"ok": True, "echecs": []}
    n = connecte.get("/api/montre/nuit").json()["nuit"]
    assert (n["date"], n["score"], n["duree_s"], n["deep_s"], n["wake_s"], n["hrv_ms"]) == ("2026-10-15", 91, 28620, 7727, 300, 46)
    assert n["debut"] == "2026-10-15T00:28:00+02:00"
    assert une("SELECT pas FROM montre_activite") == (12345,)
    assert une("SELECT id, sport, duree_s, distance_m, fit_statut FROM montre_entrainement") == ("coros:478000111-100", "OUTDOOR_RUN", 7958, 12030, "fait")
    telecharge = [r for r in service.recues if "fichiers.example" in r.full_url][0]
    assert telecharge.get_header("Authorization") is None                     # le jeton ne part pas avec le lien signe


def test_coros_format_change_signale_jamais_devine(connecte, service):
    coros(service, querySleepOverview="Sleep Score 91, tout va bien", querySportRecords="1. Course du jour", querySleepHrv="", queryDailyHealthData="")
    relier("coros", client_id="c")
    r = connecte.post("/api/montre/sync").json()
    assert set(r["echecs"]) == {"nuits", "séances"} and executer("SELECT 1 FROM montre_sommeil") == []


def test_coros_outils_d_ecriture_impossibles(service):
    """L'autorisation de Coros permet d'ecrire : le hub, non."""
    for nom in ("saveWeight", "createTrainingPlan", "uploadActivityFile", "updateTrainingPlan"):
        with pytest.raises(PermissionError):
            montre_coros._outil("jeton", nom)
    assert service.recues == [] and all(n.startswith("query") for n in montre_coros.OUTILS_PERMIS)


# ----- Toutes les autres : fichiers et script -----
def envoyer(client, nom, octets):
    return client.post("/api/montre/fichier", files={"fichier": (nom, octets)})


def test_tableau_csv_et_script_json(connecte):
    r = envoyer(connecte, "nuits.csv", "date;coucher;lever;score;profond_min;vfc;pas\n2026-10-15;23:15;06:45;80;70;49,5;8000\n"
                                       "pas une date;;;;;;\n2026-10-16;00:20;07:20;400;;;\n".encode()).json()
    assert r["jours"] == 1 and [x["ligne"] for x in r["refusees"]] == [2, 3] and "score" in r["refusees"][1]["raison"]
    n = connecte.get("/api/montre/nuit").json()["nuit"]
    assert (n["date"], n["score"], n["deep_s"], n["hrv_ms"]) == ("2026-10-15", 80, 4200, 49.5) and n["debut"] == "2026-10-14T23:15:00+02:00"
    r = connecte.post("/api/montre/jours", json={"jours": [{"day": "2026-10-16", "sleep_start": "2026-10-16T00:20:00+02:00", "sleep_end": "2026-10-16T07:20:00+02:00", "steps": 4000}]})
    assert r.json()["jours"] == 1 and une("SELECT duree_s FROM montre_sommeil WHERE date='2026-10-16'") == (25200,)
    assert connecte.post("/api/montre/jours", json={}).status_code == 400


APPLE = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE HealthData [ <!ELEMENT HealthData (Record*)> ]>
<HealthData>{lignes}</HealthData>"""


def apple(*lignes):
    return APPLE.format(lignes="\n".join(lignes)).encode()


def test_export_apple_sante(connecte):
    d = lambda j, h: f"{j} {h}:00 +0100"
    phase = lambda p, a, b: f'<Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="Montre" startDate="{a}" endDate="{b}" value="HKCategoryValueSleepAnalysis{p}"/>'
    mesure = lambda t, s, v, a, u="count": f'<Record type="HKQuantityTypeIdentifier{t}" sourceName="{s}" unit="{u}" startDate="{a}" endDate="{a}" value="{v}"/>'
    xml = apple(
        phase("InBed", d(HIER, "22:30"), d(AUJ, "07:30")), phase("AsleepCore", d(HIER, "23:00"), d(AUJ, "02:00")),
        phase("AsleepDeep", d(AUJ, "02:00"), d(AUJ, "03:00")), phase("Awake", d(AUJ, "03:00"), d(AUJ, "03:10")), phase("AsleepREM", d(AUJ, "03:10"), d(AUJ, "06:00")),
        phase("AsleepCore", d(HIER, "14:00"), d(HIER, "14:40")),                       # sieste : pas une nuit
        mesure("HeartRate", "Montre", 50, d(AUJ, "01:00"), "count/min"), mesure("HeartRate", "Montre", 54, d(AUJ, "01:02"), "count/min"),
        mesure("StepCount", "Montre", 3000, d(HIER, "10:00")), mesure("StepCount", "Montre", 2000, d(HIER, "11:00")), mesure("StepCount", "Telephone", 4500, d(HIER, "10:00")),
        f'<Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="45" durationUnit="min" sourceName="Montre" startDate="{d(HIER, "18:00")}" endDate="{d(HIER, "18:45")}">'
        '<WorkoutStatistics type="HKQuantityTypeIdentifierDistanceWalkingRunning" sum="8.2" unit="km"/></Workout>',
        phase("AsleepCore", "2019-01-01 23:00:00 +0100", "2019-01-02 06:00:00 +0100"))    # trop ancien
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("apple_health_export/export.xml", xml)
    assert envoyer(connecte, "export.zip", b.getvalue()).json() == {"nuits": 1, "jours": 1, "seances": 1}
    n = connecte.get("/api/montre/nuit").json()["nuit"]
    assert (n["date"], n["duree_s"], n["deep_s"], n["rem_s"], n["wake_s"], n["fc_nocturne"]) == (str(AUJ), 24600, 3600, 10200, 600, 52)
    assert len(n["hypnogram"]) == 4 and une("SELECT pas FROM montre_activite") == (5000,)      # montre et telephone pas additionnes
    assert une("SELECT sport, duree_s, distance_m FROM montre_entrainement") == ("RUNNING", 2700, 8200)


def test_fichiers_douteux_refuses(connecte):
    bombe = b'<?xml version="1.0"?><!DOCTYPE a [<!ENTITY x "boum">]><HealthData>&x;</HealthData>'
    assert "entités" in envoyer(connecte, "export.xml", bombe).json()["detail"]
    for octets in (b"PK\x03\x04casse", zip_de("autre.txt", b"x"), b"<HealthData><Record", b"{casse"):
        assert envoyer(connecte, "export.zip", octets).status_code == 400


# ----- Seances .gpx et .tcx -----
def gpx(corps="<type>running</type>", n=600, heure=True):
    pts = "".join(f'<trkpt lat="{46 + i * 0.00003:.6f}" lon="6.1"><ele>400</ele>' + (f"<time>2026-10-03T08:{i // 60:02d}:{i % 60:02d}Z</time>" if heure else "") +
                  f'<extensions><x:TrackPointExtension><x:hr>{130 + i % 5}</x:hr></x:TrackPointExtension></extensions></trkpt>' for i in range(n))
    return (f'<?xml version="1.0"?><gpx creator="Une appli" xmlns="http://www.topografix.com/GPX/1/1" xmlns:x="urn:x"><trk>{corps}<trkseg>{pts}</trkseg></trk></gpx>').encode()


def test_gpx_analyse_comme_un_fit(connecte):
    r = connecte.post("/api/sport/fit", files=[("files", ("sortie.gpx", gpx())), ("files", ("note.txt", b"x"))]).json()["resultats"]
    assert [x["statut"] for x in r] == ["ajoutee", "erreur"]
    d = connecte.get(f"/api/sport/seances/{r[0]['id']}").json()
    assert d["sport"] == "course" and d["appareil"] == "Une appli" and d["debut"].startswith("2026-10-03T10:00")
    infos, resume, serie = sport_fit.analyser_fit(gpx())
    assert 1950 < resume["distance_m"] < 2050 and resume["fc_moy"] == pytest.approx(132, abs=1)
    assert connecte.get(f"/api/sport/seances/{r[0]['id']}/fichier").content == gpx()


def test_tcx_velo_avec_puissance():
    pts = "".join(f"<Trackpoint><Time>2026-10-03T08:{i // 60:02d}:{i % 60:02d}Z</Time><DistanceMeters>{i * 8}</DistanceMeters><HeartRateBpm><Value>140</Value></HeartRateBpm>"
                  f"<Cadence>85</Cadence><Extensions><n:TPX><n:Watts>200</n:Watts></n:TPX></Extensions></Trackpoint>" for i in range(600))
    data = (f'<TrainingCenterDatabase xmlns="urn:t" xmlns:n="urn:n"><Activities><Activity Sport="Biking"><Lap><TotalTimeSeconds>599</TotalTimeSeconds><Calories>120</Calories>'
            f"<Track>{pts}</Track></Lap></Activity></Activities></TrainingCenterDatabase>").encode()
    infos, r, _ = sport_fit.analyser_fit(data)
    assert infos["sport"] == "velo" and r["distance_m"] == pytest.approx(4792, abs=10) and r["puissance_moy"] == pytest.approx(200, abs=1)
    assert r["appareil_dit"]["kcal"] == 120


@pytest.mark.parametrize("data, mot", [
    (gpx(heure=False), "mesures datées"), (b"<kml></kml>", "ni un GPX"), (b"<gpx><trk>", "abîmé"),
    (b'<!DOCTYPE g [<!ENTITY a "b">]><gpx>&a;</gpx>', "entités")])
def test_seance_xml_refusee(data, mot):
    with pytest.raises(ValueError, match=mot):
        sport_fit.analyser_fit(data)


def test_polar_garmin_coros_absents_des_ecrans():
    """Le hub parle d'une montre, pas d'une marque : les marques ne sont nommees que par leur connecteur."""
    import os
    import re
    from conftest import APP_DIR
    for dossier, _, fichiers in os.walk(os.path.join(APP_DIR, "static")):
        for f in fichiers:
            if f.endswith((".html", ".js")) and "vendor" not in dossier:
                texte = open(os.path.join(dossier, f), encoding="utf-8").read()
                assert not re.search(r"polar|garmin|coros|wahoo", texte, re.I), f

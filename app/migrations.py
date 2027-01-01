"""migrations.py — evolution du schema de la base, par etapes numerotees.

Principe
--------
Chaque etape porte un numero et une description. La table ``schema_version``
retient les etapes deja appliquees : au demarrage, seules les nouvelles
s'executent, dans l'ordre, chacune dans sa propre transaction (une etape qui
echoue est annulee en entier et bloque le demarrage, avec un message clair).

Regles pour ajouter une evolution
---------------------------------
1. Ne JAMAIS modifier une etape deja appliquee : en ajouter une nouvelle,
   avec le numero suivant, en bas du fichier.
2. Rester idempotent quand c'est possible (IF NOT EXISTS), par securite.
3. Une etape = un sujet (ex. « jetons d'API », « corbeille »).

Les etapes 1 et 2 reprennent a l'identique l'ancien schema.py et la creation
des tables du module Sport : sur une base existante, elles ne changent rien.
"""
import os
import time

import psycopg
import psycopg_pool

from db import connexion
from commun import FICHIERS_DIR, MINIATURES_DIR

ETAPES = []          # [(numero, description, fonction(cur))]


def etape(numero, description):
    def enregistrer(fonction):
        ETAPES.append((numero, description, fonction))
        return fonction
    return enregistrer


# ---------------------------------------------------------------------------
# Etape 1 — socle : tous les modules d'origine (ancien schema.py)
# ---------------------------------------------------------------------------
@etape(1, "socle : notes, documents, objets, finance, cuisine, agenda, montre, auth, photos, compteurs")
def _socle(cur):
    # --- Notes ---
    cur.execute("""
        CREATE TABLE IF NOT EXISTS memo (
            key text PRIMARY KEY,
            content text NOT NULL DEFAULT '',
            updated_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute(
        "INSERT INTO memo (key, content) VALUES ('principal', '') "
        "ON CONFLICT (key) DO NOTHING"
    )
    # --- Documents (avec sous-dossiers) ---
    cur.execute("""
        CREATE TABLE IF NOT EXISTS dossier (
            id serial PRIMARY KEY,
            nom text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("""
        ALTER TABLE dossier
        ADD COLUMN IF NOT EXISTS parent_id integer
        REFERENCES dossier(id) ON DELETE CASCADE
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS fichier (
            id serial PRIMARY KEY,
            dossier_id integer NOT NULL REFERENCES dossier(id) ON DELETE CASCADE,
            nom_original text NOT NULL,
            nom_stockage text NOT NULL,
            taille bigint NOT NULL DEFAULT 0,
            type_mime text,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    # --- Objets de valeur ---
    cur.execute("""
        CREATE TABLE IF NOT EXISTS objet (
            id serial PRIMARY KEY,
            nom text NOT NULL,
            quantite integer NOT NULL DEFAULT 1,
            prix numeric(12,2),
            utile boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    # --- Finance : categories de depenses + mouvements ---
    cur.execute("""
        CREATE TABLE IF NOT EXISTS finance_categorie (
            id serial PRIMARY KEY,
            nom text NOT NULL,
            couleur text NOT NULL DEFAULT '#9DB0E0',
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS finance_mouvement (
            id serial PRIMARY KEY,
            type text NOT NULL CHECK (type IN ('depense','revenu')),
            montant numeric(12,2) NOT NULL,
            categorie_id integer REFERENCES finance_categorie(id) ON DELETE SET NULL,
            libelle text,
            date_op date NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    # --- Comptes (epargne, PEA, Livret A, ...) ---
    cur.execute("""
        CREATE TABLE IF NOT EXISTS compte (
            id serial PRIMARY KEY,
            nom text NOT NULL,
            solde numeric(14,2) NOT NULL DEFAULT 0,
            couleur text NOT NULL DEFAULT '#5BC8E8',
            updated_at timestamptz NOT NULL DEFAULT now(),
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    # --- Projets d'epargne (budget cible + montant accumule) ---
    cur.execute("""
        CREATE TABLE IF NOT EXISTS projet (
            id serial PRIMARY KEY,
            nom text NOT NULL,
            budget numeric(14,2) NOT NULL DEFAULT 0,
            montant numeric(14,2) NOT NULL DEFAULT 0,
            couleur text NOT NULL DEFAULT '#5BC8E8',
            updated_at timestamptz NOT NULL DEFAULT now(),
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    # --- Aliments : stock maison + cache de la base Open Food Facts ---
    cur.execute("""
        CREATE TABLE IF NOT EXISTS stock (
            id serial PRIMARY KEY,
            nom text NOT NULL,
            quantite numeric(12,3) NOT NULL DEFAULT 1,
            unite text NOT NULL DEFAULT 'unité',
            date_peremption date,
            code_barres text,
            marque text,
            kcal numeric(8,2),
            proteines numeric(8,2),
            glucides numeric(8,2),
            lipides numeric(8,2),
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS aliment_ref (
            code_barres text PRIMARY KEY,
            nom text NOT NULL,
            marque text,
            kcal numeric(8,2),
            proteines numeric(8,2),
            glucides numeric(8,2),
            lipides numeric(8,2),
            maj timestamptz NOT NULL DEFAULT now()
        )
    """)
    # --- Table CIQUAL (ANSES) : aliments bruts, macros pour 100 g ---
    cur.execute("""
        CREATE TABLE IF NOT EXISTS ciqual (
            alim_code integer PRIMARY KEY,
            nom text NOT NULL,
            nom_normalise text NOT NULL,
            kcal numeric(8,2),
            proteines numeric(8,2),
            glucides numeric(8,2),
            lipides numeric(8,2),
            maj timestamptz NOT NULL DEFAULT now()
        )
    """)
    # --- Recettes : plats + ingredients (macros calculees depuis le frigo/OFF) ---
    cur.execute("""
        CREATE TABLE IF NOT EXISTS recette (
            id serial PRIMARY KEY,
            nom text NOT NULL,
            portions integer NOT NULL DEFAULT 1,
            photo text,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS recette_ingredient (
            id serial PRIMARY KEY,
            recette_id integer NOT NULL REFERENCES recette(id) ON DELETE CASCADE,
            nom text NOT NULL,
            grammes numeric(10,2) NOT NULL DEFAULT 0,
            kcal numeric(8,2), proteines numeric(8,2),
            glucides numeric(8,2), lipides numeric(8,2),
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    # Etapes de preparation de la recette (texte libre, affichage depliable)
    cur.execute("ALTER TABLE recette ADD COLUMN IF NOT EXISTS preparation text")
    # --- Photos : fichiers sur disque + date de prise de vue et position GPS (EXIF) ---
    cur.execute("""
        CREATE TABLE IF NOT EXISTS photo (
            id serial PRIMARY KEY,
            fichier text NOT NULL,
            nom_origine text,
            prise_le timestamp,
            latitude double precision,
            longitude double precision,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    # --- Journal alimentaire du jour (macros consommees) ---
    cur.execute("""
        CREATE TABLE IF NOT EXISTS journal_alim (
            id serial PRIMARY KEY,
            jour date NOT NULL DEFAULT current_date,
            nom text NOT NULL,
            detail text,
            kcal numeric(8,2), proteines numeric(8,2),
            glucides numeric(8,2), lipides numeric(8,2),
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_journal_jour ON journal_alim(jour)")
    # --- Reglages generiques (cle/valeur) : objectif kcal, etc. ---
    cur.execute("""
        CREATE TABLE IF NOT EXISTS reglage (
            cle text PRIMARY KEY,
            valeur text
        )
    """)
    # --- Agenda : evenements saisis a la main ---
    cur.execute("""
        CREATE TABLE IF NOT EXISTS evenement (
            id serial PRIMARY KEY,
            titre text NOT NULL,
            jour date NOT NULL,
            heure time,
            lieu text,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("ALTER TABLE evenement ADD COLUMN IF NOT EXISTS recurrence text")
    cur.execute("ALTER TABLE evenement ADD COLUMN IF NOT EXISTS recurrence_fin date")
    # Evenement sur plusieurs jours : date de fin (NULL = un seul jour)
    cur.execute("ALTER TABLE evenement ADD COLUMN IF NOT EXISTS jour_fin date")
    # --- Montre connectee : jetons + donnees synchronisees (une marque a la fois) ---
    cur.execute("""
        CREATE TABLE IF NOT EXISTS montre_compte (
            id integer PRIMARY KEY DEFAULT 1,
            marque text NOT NULL,
            access_token text,
            refresh_token text,
            expires_at timestamptz,
            scope text,
            client_id text,
            derniere_erreur text,
            derniere_synchro timestamptz,
            updated_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS montre_sommeil (
            date date PRIMARY KEY,
            debut timestamptz, fin timestamptz,
            duree_s integer, score numeric,
            deep_s integer, light_s integer, rem_s integer, wake_s integer,
            efficiency numeric, hypnogram jsonb,
            maj timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS montre_recharge (
            date date PRIMARY KEY,
            ans_status numeric, recovery_indicator numeric,
            rri_ms numeric, rmssd_ms numeric, resp_interval_ms numeric,
            maj timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS montre_activite (
            date date PRIMARY KEY,
            pas integer,
            maj timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS montre_entrainement (
            id text PRIMARY KEY,
            debut timestamptz, sport text, duree_s integer,
            kcal numeric, distance_m numeric,
            charge_cardio numeric, charge_muscle numeric,
            raw jsonb,
            maj timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("ALTER TABLE montre_entrainement ADD COLUMN IF NOT EXISTS hr_avg integer")
    cur.execute("ALTER TABLE montre_entrainement ADD COLUMN IF NOT EXISTS hr_max integer")
    # Fichier .fit de la seance, pour les marques qui le donnent : « fait » ou « erreur », et nombre d'essais.
    cur.execute("ALTER TABLE montre_entrainement ADD COLUMN IF NOT EXISTS fit_statut text")
    cur.execute("ALTER TABLE montre_entrainement ADD COLUMN IF NOT EXISTS fit_essais integer NOT NULL DEFAULT 0")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS montre_cardio (
            date date PRIMARY KEY,
            statut text,
            ratio real, charge real, strain real, tolerance real,
            maj timestamptz NOT NULL DEFAULT now()
        )
    """)
    # --- Authentification (login) ---
    cur.execute("""
        CREATE TABLE IF NOT EXISTS auth (
            id integer PRIMARY KEY DEFAULT 1,
            algo text NOT NULL,
            salt text NOT NULL,
            hash text NOT NULL,
            iterations integer NOT NULL,
            maj timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT auth_ligne_unique CHECK (id = 1)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS session (
            token text PRIMARY KEY,
            cree timestamptz NOT NULL DEFAULT now(),
            expire timestamptz NOT NULL
        )
    """)
    # --- Media : distinguer photo / video (galerie unifiee) ---
    cur.execute("ALTER TABLE photo ADD COLUMN IF NOT EXISTS type text NOT NULL DEFAULT 'photo'")
    cur.execute("ALTER TABLE photo ADD COLUMN IF NOT EXISTS duree_s numeric")
    # --- Albums de medias (dossiers/sous-albums, un album par media) ---
    cur.execute("""
        CREATE TABLE IF NOT EXISTS album (
            id serial PRIMARY KEY,
            nom text NOT NULL,
            parent_id integer,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("ALTER TABLE photo ADD COLUMN IF NOT EXISTS album_id integer")
    cur.execute("ALTER TABLE photo ADD COLUMN IF NOT EXISTS lieu_ignore boolean NOT NULL DEFAULT false")
    # --- Compteurs (energie & eau) : tarifs + releves d'index ---
    cur.execute("""
        CREATE TABLE IF NOT EXISTS compteur_tarif (
            type text PRIMARY KEY,
            libelle text NOT NULL,
            unite text NOT NULL,
            prix_unitaire numeric NOT NULL DEFAULT 0,
            abonnement_mensuel numeric NOT NULL DEFAULT 0
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS compteur_releve (
            id serial PRIMARY KEY,
            type text NOT NULL,
            date_releve date NOT NULL,
            index_valeur numeric NOT NULL,
            note text,
            cree_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    # Deux compteurs par defaut (tarifs a 0 tant que l'utilisateur ne les regle pas).
    cur.execute("""
        INSERT INTO compteur_tarif (type, libelle, unite, prix_unitaire, abonnement_mensuel)
        VALUES ('electricite', 'Électricité', 'kWh', 0, 0),
               ('eau', 'Eau', 'm³', 0, 0)
        ON CONFLICT (type) DO NOTHING
    """)
    # Quelques categories de depart, seulement si la table est vide.
    cur.execute("SELECT count(*) FROM finance_categorie")
    if cur.fetchone()[0] == 0:
        defauts = [
            ("Logement", "#5BC8E8"), ("Courses", "#51D6A0"),
            ("Loisirs", "#C58CF5"), ("Transport", "#8AA4FF"),
            ("Abonnements", "#FF7A66"), ("Autres", "#6c6582"),
        ]
        cur.executemany(
            "INSERT INTO finance_categorie (nom, couleur) VALUES (%s,%s)", defauts
        )


# ---------------------------------------------------------------------------
# Etape 2 — module Sport (.fit) : seances, series, materiel
# ---------------------------------------------------------------------------
@etape(2, "sport : seances .fit, series, materiel")
def _sport(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS fit_seance (
            id serial PRIMARY KEY,
            sha256 text NOT NULL UNIQUE,
            nom_fichier text,
            sport text NOT NULL,
            sous_sport text,
            appareil text,
            debut timestamptz,
            resume jsonb NOT NULL,
            version_calcul integer NOT NULL DEFAULT 1,
            cree_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_fit_seance_debut ON fit_seance(debut DESC)")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS fit_serie (
            seance_id integer PRIMARY KEY REFERENCES fit_seance(id) ON DELETE CASCADE,
            donnees jsonb NOT NULL
        )
    """)
    # Materiel (chaussures, velo...) : kilometrage et alerte d'usure.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS sport_materiel (
            id serial PRIMARY KEY,
            nom text NOT NULL,
            type text NOT NULL DEFAULT 'chaussures',
            sport text NOT NULL DEFAULT 'course',
            km_initial numeric NOT NULL DEFAULT 0,
            alerte_km numeric,
            actif boolean NOT NULL DEFAULT true,
            par_defaut boolean NOT NULL DEFAULT false,
            cree_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("ALTER TABLE fit_seance ADD COLUMN IF NOT EXISTS materiel_id integer "
                "REFERENCES sport_materiel(id) ON DELETE SET NULL")


# ---------------------------------------------------------------------------
# Etape 3 — jetons d'API et journal des actions (acces.py)
# ---------------------------------------------------------------------------
@etape(3, "acces : jetons d'API, journal des actions")
def _acces(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS jeton_api (
            id serial PRIMARY KEY,
            nom text NOT NULL,
            prefixe text NOT NULL,              -- debut du jeton, pour le reconnaitre
            hash text NOT NULL UNIQUE,          -- empreinte SHA-256 (le jeton n'est pas stocke)
            droits text NOT NULL CHECK (droits IN ('lecture', 'ecriture')),
            cree_le timestamptz NOT NULL DEFAULT now(),
            derniere_utilisation timestamptz,
            revoque_le timestamptz
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS journal_action (
            id bigserial PRIMARY KEY,
            quand timestamptz NOT NULL DEFAULT now(),
            acteur text NOT NULL,               -- moi, jeton:<nom>, systeme:<tache>, connexion...
            methode text NOT NULL,
            chemin text NOT NULL,
            statut integer,
            ip text
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_journal_action_quand ON journal_action(quand)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_journal_action_acteur ON journal_action(acteur, id DESC)")


# ---------------------------------------------------------------------------
# Etape 4 — alertes (alertes.py)
# ---------------------------------------------------------------------------
@etape(4, "alertes : table des alertes du hub")
def _alertes(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS alerte (
            id serial PRIMARY KEY,
            cle text NOT NULL,                  -- identifiant stable de la condition
            niveau text NOT NULL CHECK (niveau IN ('info', 'attention', 'urgent')),
            module text NOT NULL,
            titre text NOT NULL,
            detail text,
            creee_le timestamptz NOT NULL DEFAULT now(),
            maj_le timestamptz NOT NULL DEFAULT now(),
            vue_le timestamptz,
            notifiee_le timestamptz,
            resolue_le timestamptz
        )
    """)
    # Une seule alerte active par condition.
    cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_alerte_cle_active ON alerte(cle) WHERE resolue_le IS NULL")


# ---------------------------------------------------------------------------
# Etape 5 — corbeille (corbeille.py) et propositions de l'IA (propositions.py)
# ---------------------------------------------------------------------------
@etape(5, "corbeille de 30 jours, propositions d'ecriture soumises a validation")
def _corbeille_propositions(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS corbeille (
            id serial PRIMARY KEY,
            module text NOT NULL,
            libelle text NOT NULL,
            lignes jsonb NOT NULL,              -- [{table, lignes:[...]}] dans l'ordre de restauration
            liens jsonb NOT NULL DEFAULT '[]',  -- liens a refaire a la restauration
            fichiers jsonb NOT NULL DEFAULT '[]',
            acteur text NOT NULL DEFAULT 'moi',
            supprime_le timestamptz NOT NULL DEFAULT now(),
            expire_le timestamptz NOT NULL
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_corbeille_expire ON corbeille(expire_le)")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS proposition (
            id serial PRIMARY KEY,
            jeton_id integer REFERENCES jeton_api(id) ON DELETE SET NULL,
            jeton_nom text NOT NULL,
            methode text NOT NULL,
            chemin text NOT NULL,
            query text,
            content_type text,
            corps bytea,                        -- efface une fois la proposition traitee
            resume text NOT NULL,
            apercu text,
            statut text NOT NULL DEFAULT 'en_attente'
                CHECK (statut IN ('en_attente', 'acceptee', 'refusee', 'echec', 'expiree')),
            cree_le timestamptz NOT NULL DEFAULT now(),
            decide_le timestamptz,
            resultat_statut integer,
            resultat text
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_proposition_statut ON proposition(statut, cree_le)")
    # Nouveau niveau de droits pour les jetons : « proposition ».
    cur.execute("ALTER TABLE jeton_api DROP CONSTRAINT IF EXISTS jeton_api_droits_check")
    cur.execute("ALTER TABLE jeton_api ADD CONSTRAINT jeton_api_droits_check "
                "CHECK (droits IN ('lecture', 'proposition', 'ecriture'))")


# ---------------------------------------------------------------------------
# Etape 6 — notes multiples (avec historique) et liste de courses
# ---------------------------------------------------------------------------
@etape(6, "notes multiples avec historique, liste de courses")
def _notes_courses(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS note (
            id serial PRIMARY KEY,
            titre text NOT NULL DEFAULT '',
            contenu text NOT NULL DEFAULT '',
            etiquettes text[] NOT NULL DEFAULT '{}',
            epinglee boolean NOT NULL DEFAULT false,
            cree_le timestamptz NOT NULL DEFAULT now(),
            maj_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS note_version (
            id serial PRIMARY KEY,
            note_id integer NOT NULL REFERENCES note(id) ON DELETE CASCADE,
            titre text NOT NULL DEFAULT '',
            contenu text NOT NULL DEFAULT '',
            enregistre_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_note_version_note ON note_version(note_id, enregistre_le DESC)")
    # L'ancien bloc-notes unique devient la premiere note (s'il contient quelque chose).
    cur.execute("SELECT content, updated_at FROM memo WHERE key='principal'")
    r = cur.fetchone()
    if r and (r[0] or "").strip():
        cur.execute("SELECT count(*) FROM note")
        if cur.fetchone()[0] == 0:
            cur.execute("INSERT INTO note (titre, contenu, epinglee, cree_le, maj_le) VALUES (%s,%s,true,%s,%s)",
                        ("Bloc-notes", r[0], r[1], r[1]))
    cur.execute("""
        CREATE TABLE IF NOT EXISTS courses_article (
            id serial PRIMARY KEY,
            nom text NOT NULL,
            quantite numeric,
            unite text,
            note text,                          -- ex. « pour : Gratin, Quiche » ou « au frigo : 2 unités »
            coche boolean NOT NULL DEFAULT false,
            source text NOT NULL DEFAULT 'manuel',
            cree_le timestamptz NOT NULL DEFAULT now(),
            coche_le timestamptz
        )
    """)


# ---------------------------------------------------------------------------
# Etape 7 — rappels (coucher, eau, agenda) et compteur de verres d'eau
# ---------------------------------------------------------------------------
@etape(7, "rappels envoyes, compteur d'eau du jour")
def _rappels(cur):
    # Un rappel deja envoye (cle stable : « coucher:2026-10-15 », « agenda:12:2026-10-15 »...)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS rappel_envoye (
            cle text PRIMARY KEY,
            envoye_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS eau_jour (
            date date PRIMARY KEY,
            verres integer NOT NULL DEFAULT 0 CHECK (verres >= 0),
            maj_le timestamptz NOT NULL DEFAULT now()
        )
    """)


@etape(8, "calendriers (couleurs, liens ICS externes), connexion de l'appli de sport")
def _calendriers_appli_sport(cur):
    # Calendriers : chacun a une couleur. « local » = evenements saisis dans le hub,
    # « ics » = calendrier externe (ex. Outlook du travail) relu depuis un lien ICS.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS calendrier (
            id serial PRIMARY KEY,
            nom text NOT NULL,
            couleur text NOT NULL DEFAULT '#9D8CFF',
            type text NOT NULL DEFAULT 'local' CHECK (type IN ('local', 'ics')),
            url_ics text,
            rappels boolean NOT NULL DEFAULT true,
            ordre integer NOT NULL DEFAULT 0,
            derniere_synchro timestamptz,
            derniere_erreur text,
            nb_evenements integer NOT NULL DEFAULT 0,
            cree_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("SELECT count(*) FROM calendrier")
    if cur.fetchone()[0] == 0:
        for ordre, (nom, couleur) in enumerate((("Perso", "#9D8CFF"), ("Travail", "#FF7EB6"), ("Sport", "#4DA3FF"),
                                                ("Santé", "#51D6A0"), ("Famille & amis", "#F0C04A"))):
            cur.execute("INSERT INTO calendrier (nom, couleur, ordre) VALUES (%s,%s,%s)", (nom, couleur, ordre))
    cur.execute("ALTER TABLE evenement ADD COLUMN IF NOT EXISTS calendrier_id integer "
                "REFERENCES calendrier(id) ON DELETE SET NULL")
    cur.execute("UPDATE evenement SET calendrier_id = (SELECT id FROM calendrier WHERE type='local' "
                "ORDER BY ordre, id LIMIT 1) WHERE calendrier_id IS NULL")
    # Occurrences des calendriers externes (fenetre glissante, remplacees a chaque synchro).
    cur.execute("""
        CREATE TABLE IF NOT EXISTS evenement_externe (
            id bigserial PRIMARY KEY,
            calendrier_id integer NOT NULL REFERENCES calendrier(id) ON DELETE CASCADE,
            cle text NOT NULL,
            titre text NOT NULL,
            jour date NOT NULL,
            heure time,
            jour_fin date,
            lieu text
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS evenement_externe_jour ON evenement_externe (jour)")
    # Appli de sport : jetons OAuth et seances deja traitees.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS appli_sport_compte (
            id integer PRIMARY KEY DEFAULT 1 CHECK (id = 1),
            access_token text NOT NULL,
            refresh_token text,
            expire_le timestamptz,
            derniere_synchro timestamptz,
            derniere_erreur text,
            cree_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS appli_sport_seance (
            workout_id bigint PRIMARY KEY,
            statut text NOT NULL,
            debut timestamptz,
            nom text,
            fit_seance_id integer,
            message text,
            vu_le timestamptz NOT NULL DEFAULT now()
        )
    """)


@etape(9, "gagne-temps : empreinte des photos, operations recurrentes, produits essentiels, regles de rangement")
def _gagne_temps(cur):
    # Photos : empreinte du fichier (evite d'importer deux fois la meme photo depuis le telephone).
    cur.execute("ALTER TABLE photo ADD COLUMN IF NOT EXISTS sha256 text")
    cur.execute("CREATE INDEX IF NOT EXISTS photo_sha256 ON photo (sha256)")
    cur.execute("CREATE INDEX IF NOT EXISTS photo_origine ON photo (nom_origine, prise_le)")
    # Finance : operations qui reviennent chaque mois (loyer, abonnements, salaire...).
    cur.execute("""
        CREATE TABLE IF NOT EXISTS finance_recurrence (
            id serial PRIMARY KEY,
            type text NOT NULL CHECK (type IN ('depense', 'revenu')),
            montant numeric(12,2) NOT NULL CHECK (montant > 0),
            libelle text NOT NULL,
            categorie_id integer REFERENCES finance_categorie(id) ON DELETE SET NULL,
            jour_du_mois integer NOT NULL CHECK (jour_du_mois BETWEEN 1 AND 31),
            debut date NOT NULL DEFAULT current_date,
            fin date,
            actif boolean NOT NULL DEFAULT true,
            dernier_mois date,
            cree_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("ALTER TABLE finance_mouvement ADD COLUMN IF NOT EXISTS recurrence_id integer "
                "REFERENCES finance_recurrence(id) ON DELETE SET NULL")
    # Cuisine : produits de base a ne jamais manquer (ajoutes seuls a la liste de courses).
    cur.execute("""
        CREATE TABLE IF NOT EXISTS essentiel (
            id serial PRIMARY KEY,
            nom text NOT NULL,
            seuil numeric(12,3) NOT NULL DEFAULT 0,
            unite text,
            a_acheter numeric(12,3),
            cree_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    # Documents : regles de rangement automatique (bulletins de paie, factures...).
    cur.execute("""
        CREATE TABLE IF NOT EXISTS doc_regle (
            id serial PRIMARY KEY,
            nom text NOT NULL,
            mots_cles text[] NOT NULL,
            dossier text NOT NULL,
            nom_fichier text NOT NULL,
            actif boolean NOT NULL DEFAULT true,
            ordre integer NOT NULL DEFAULT 0,
            nb_ranges integer NOT NULL DEFAULT 0,
            cree_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("SELECT count(*) FROM doc_regle")
    if cur.fetchone()[0] == 0:
        cur.execute("""INSERT INTO doc_regle (nom, mots_cles, dossier, nom_fichier, ordre) VALUES
            ('Bulletin de paie', ARRAY['bulletin', 'net a payer'], 'Administratif/Travail/{annee}/Bulletins de paie',
             '{annee}-{mois} Bulletin de paie', 0)""")
    cur.execute("ALTER TABLE fichier ADD COLUMN IF NOT EXISTS sha256 text")


# ---------------------------------------------------------------------------
# Etape 10 — notes Obsidian (index des fichiers .md du coffre + historique)
# ---------------------------------------------------------------------------
@etape(10, "notes Obsidian : index des fichiers et historique des versions")
def _obsidian(cur):
    # Index des notes du coffre (les fichiers .md restent la reference ;
    # cette table sert a la recherche, aux retroliens et aux etiquettes).
    cur.execute("""
        CREATE TABLE IF NOT EXISTS obsidian_note (
            chemin text PRIMARY KEY,                 -- ex. « Tech/Réseau/VLAN.md »
            titre text NOT NULL,
            contenu text NOT NULL DEFAULT '',
            etiquettes text[] NOT NULL DEFAULT '{}',
            liens text[] NOT NULL DEFAULT '{}',      -- cibles des [[liens]], telles qu'ecrites
            alias text[] NOT NULL DEFAULT '{}',
            mtime double precision NOT NULL,
            taille integer NOT NULL DEFAULT 0,
            indexe_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS obsidian_version (
            id serial PRIMARY KEY,
            chemin text NOT NULL,
            contenu text NOT NULL,
            source text NOT NULL DEFAULT 'hub',      -- hub ou obsidian (modifie ailleurs)
            enregistre_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_obsidian_version ON obsidian_version(chemin, enregistre_le DESC)")


# ---------------------------------------------------------------------------
# Etape 11 — notes Obsidian : import / export par .zip (sans Syncthing)
# ---------------------------------------------------------------------------
@etape(11, "notes Obsidian : empreintes et suivi des imports .zip")
def _obsidian_import(cur):
    cur.execute("ALTER TABLE obsidian_note ADD COLUMN IF NOT EXISTS sha text")
    # Empreinte de chaque note telle qu'importee depuis le .zip du coffre :
    # sert a reperer ce qui a change dans Obsidian, dans le hub, ou des deux cotes.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS obsidian_import (
            chemin text PRIMARY KEY,
            sha text NOT NULL,
            importe_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    # Force la reindexation (calcul des empreintes des notes deja presentes).
    cur.execute("UPDATE obsidian_note SET mtime = 0")


# ---------------------------------------------------------------------------
# Etape 12 — Navi (IA locale) : conversations et messages
# ---------------------------------------------------------------------------
@etape(12, "Navi : conversations et messages")
def _navi(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS navi_conversation (
            id serial PRIMARY KEY,
            titre text NOT NULL DEFAULT '',
            cree_le timestamptz NOT NULL DEFAULT now(),
            maj_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS navi_message (
            id serial PRIMARY KEY,
            conversation_id integer NOT NULL REFERENCES navi_conversation(id) ON DELETE CASCADE,
            role text NOT NULL CHECK (role IN ('user', 'assistant')),
            contenu text NOT NULL DEFAULT '',
            outils jsonb NOT NULL DEFAULT '[]',      -- outils de lecture appeles pour cette reponse
            modele text,
            duree_ms integer,
            erreur boolean NOT NULL DEFAULT false,   -- message d'erreur : jamais renvoye au modele
            cree_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_navi_message_conv ON navi_message(conversation_id, id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_navi_conversation_maj ON navi_conversation(maj_le DESC)")


# ---------------------------------------------------------------------------
# Etape 13 — veille tech de Navi (veille.py) : sources RSS et articles retenus
# ---------------------------------------------------------------------------
SOURCES_VEILLE = [
    # (nom, adresse du flux, categorie) — categories : tech, ia, cyber, stack
    ("Ars Technica", "https://feeds.arstechnica.com/arstechnica/index", "tech"),
    ("The Verge — Tech", "https://www.theverge.com/rss/tech/index.xml", "tech"),
    ("Next (FR)", "https://next.ink/feed/free", "tech"),
    ("Hacker News (100+ points)", "https://hnrss.org/frontpage?points=100", "tech"),
    ("The Verge — IA", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml", "ia"),
    ("Ars Technica — IA", "https://arstechnica.com/ai/feed/", "ia"),
    ("MIT Technology Review — IA", "https://www.technologyreview.com/topic/artificial-intelligence/feed", "ia"),
    ("TechCrunch — IA", "https://techcrunch.com/category/artificial-intelligence/feed/", "ia"),
    ("BleepingComputer", "https://www.bleepingcomputer.com/feed/", "cyber"),
    ("The Hacker News", "https://feeds.feedburner.com/TheHackersNews", "cyber"),
    ("Ars Technica — Sécurité", "https://arstechnica.com/security/feed/", "cyber"),
    ("CERT-FR", "https://www.cert.ssi.gouv.fr/feed/", "cyber"),
    ("FortiGuard PSIRT", "https://filestore.fortinet.com/fortiguard/rss/ir.xml", "stack"),
]


@etape(13, "veille tech : sources RSS et articles")
def _veille(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS veille_source (
            id serial PRIMARY KEY,
            nom text NOT NULL,
            url text NOT NULL UNIQUE,
            categorie text NOT NULL DEFAULT 'tech' CHECK (categorie IN ('tech', 'ia', 'cyber', 'stack')),
            actif boolean NOT NULL DEFAULT true,
            derniere_lecture timestamptz,
            derniere_erreur text,
            nb_derniere_lecture integer,
            cree_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS veille_article (
            id serial PRIMARY KEY,
            source_id integer REFERENCES veille_source(id) ON DELETE SET NULL,
            url text NOT NULL UNIQUE,
            titre text NOT NULL,
            chapo text,
            publie_le timestamptz,
            vu_le timestamptz NOT NULL DEFAULT now(),
            categorie text NOT NULL,
            ma_stack boolean NOT NULL DEFAULT false,      -- cite un produit de MOTS_STACK (veille.py)
            retenu_le date,                               -- jour de la veille ou il a ete retenu
            resume text,                                  -- resume de Navi (anglais), ou NULL
            resume_source text                            -- 'article', 'chapo' ou NULL
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_veille_article_retenu ON veille_article(retenu_le)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_veille_article_vu ON veille_article(vu_le)")
    cur.execute("SELECT count(*) FROM veille_source")
    if cur.fetchone()[0] == 0:
        for nom, url, cat in SOURCES_VEILLE:
            cur.execute("INSERT INTO veille_source (nom, url, categorie) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                        (nom, url, cat))


# ---------------------------------------------------------------------------
# Etape 14 — montre : courbes de la nuit (FC, VFC, respiration)
# ---------------------------------------------------------------------------
@etape(14, "montre : courbes de la nuit (FC, VFC, respiration) et FC moyenne")
def _montre_courbes(cur):
    # Echantillons de la montre gardes sous forme de LISTE [["HH:MM", valeur], ...] :
    # un objet jsonb ne conserve pas l'ordre de ses cles.
    # FC pendant toute la nuit (sommeil v3 : heart_rate_samples, moyennes sur 5 min).
    cur.execute("ALTER TABLE montre_sommeil ADD COLUMN IF NOT EXISTS fc_samples jsonb")
    # Recharge nocturne v3 : FC moyenne mesuree, et courbes VFC / respiration
    # (moyennes sur 5 min, environ les 4 premieres heures de sommeil).
    cur.execute("ALTER TABLE montre_recharge ADD COLUMN IF NOT EXISTS hr_avg numeric")
    cur.execute("ALTER TABLE montre_recharge ADD COLUMN IF NOT EXISTS hrv_samples jsonb")
    cur.execute("ALTER TABLE montre_recharge ADD COLUMN IF NOT EXISTS resp_samples jsonb")


# ---------------------------------------------------------------------------
# Etape 15 — calories : depense du jour (montre)
# ---------------------------------------------------------------------------
@etape(15, "montre : calories du jour (total et actives)")
def _montre_calories(cur):
    # Resume d'activite v3 : « calories » (metabolisme de base compris) et
    # « active-calories » (sans). Les reglages de nutrition vont dans « reglage ».
    cur.execute("ALTER TABLE montre_activite ADD COLUMN IF NOT EXISTS kcal_total numeric")
    cur.execute("ALTER TABLE montre_activite ADD COLUMN IF NOT EXISTS kcal_actives numeric")


# ---------------------------------------------------------------------------
# Etape 16 — meteo (meteo.py) : cache des previsions et des lieux geocodes
# ---------------------------------------------------------------------------
@etape(16, "meteo : cache des previsions Open-Meteo et des lieux")
def _meteo(cur):
    # Une ligne par position (coordonnees arrondies a 0,01°, ~1 km) : la reponse
    # complete d'Open-Meteo et l'heure de lecture (relue au plus une fois par heure).
    cur.execute("""
        CREATE TABLE IF NOT EXISTS meteo_cache (
            cle text PRIMARY KEY,                    -- « 48.86,2.35 »
            donnees jsonb NOT NULL,
            lu_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    # Lieux des seances deja cherches (texte du champ « lieu » -> coordonnees) :
    # un lieu n'est envoye a Nominatim qu'une seule fois. trouve = false : lieu inconnu.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS meteo_lieu (
            texte text PRIMARY KEY,                  -- texte normalise (minuscules, sans accents)
            latitude double precision,
            longitude double precision,
            trouve boolean NOT NULL DEFAULT true,
            cherche_le timestamptz NOT NULL DEFAULT now()
        )
    """)


# ---------------------------------------------------------------------------
# Etape 17 — Navi : jetons mesures par Ollama et consignes chargees (lots 22 et 23)
# ---------------------------------------------------------------------------
@etape(17, "Navi : jetons mesures par reponse, consignes chargees")
def _navi_jetons(cur):
    # Par reponse de Navi : jetons du prompt (au plus gros appel de la reponse) et de la
    # reponse, comptes par Ollama ; taille du contexte reglee a ce moment-la ; notes de
    # consignes envoyees au modele (texte : « base, sport, nutrition »).
    cur.execute("ALTER TABLE navi_message ADD COLUMN IF NOT EXISTS jetons_prompt integer")
    cur.execute("ALTER TABLE navi_message ADD COLUMN IF NOT EXISTS jetons_reponse integer")
    cur.execute("ALTER TABLE navi_message ADD COLUMN IF NOT EXISTS contexte integer")
    cur.execute("ALTER TABLE navi_message ADD COLUMN IF NOT EXISTS consignes text")


# ---------------------------------------------------------------------------
# Etape 18 — Sport : type et contenu des seances (lot 25)
# ---------------------------------------------------------------------------
@etape(18, "sport : type et contenu des seances")
def _sport_type_contenu(cur):
    # Dans des colonnes a part (et non dans « resume ») : le resume est reecrit a chaque
    # recalcul des seances, ce que l'utilisateur ou Navi ont saisi ne doit pas y etre perdu.
    cur.execute("ALTER TABLE fit_seance ADD COLUMN IF NOT EXISTS type_seance text")
    cur.execute("ALTER TABLE fit_seance ADD COLUMN IF NOT EXISTS contenu text")


# ---------------------------------------------------------------------------
# Etape 19 — Ecran reseau de la tablette : fiches des appareils, jeton « kiosque » (lot 30)
# ---------------------------------------------------------------------------
@etape(19, "reseau : fiches des appareils, jetons kiosque")
def _reseau(cur):
    # Un appareil du reseau local, reconnu par son adresse MAC (minuscules, « aa:bb:... ») :
    # nom lisible, lien vers sa page d'administration, note. La liste des appareils
    # elle-meme vient de la Freebox a chaque affichage (rien n'en est garde ici).
    cur.execute("""
        CREATE TABLE IF NOT EXISTS appareil_reseau (
            mac text PRIMARY KEY,
            nom text NOT NULL,
            lien_admin text NOT NULL DEFAULT '',
            note text NOT NULL DEFAULT '',
            cree_le timestamptz NOT NULL DEFAULT now(),
            maj_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    # Droits « kiosque » : lecture de /api/reseau/ et fiches des appareils seulement (acces.py).
    cur.execute("ALTER TABLE jeton_api DROP CONSTRAINT IF EXISTS jeton_api_droits_check")
    cur.execute("ALTER TABLE jeton_api ADD CONSTRAINT jeton_api_droits_check "
                "CHECK (droits IN ('lecture', 'proposition', 'ecriture', 'kiosque'))")


# ---------------------------------------------------------------------------
# Etape 20 — Reseau : presence des appareils, historique des connexions (lot 31)
# ---------------------------------------------------------------------------
@etape(20, "reseau : presence des appareils, historique des connexions, appareil « moi »")
def _reseau_presence(cur):
    # Etat suivi par le hub (une ligne par adresse MAC vue par la box) : connecte ou non,
    # depuis quand, derniere fois vu connecte. Sert a dater les arrivees et departs.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS reseau_presence (
            mac text PRIMARY KEY,
            actif boolean NOT NULL,
            depuis timestamptz NOT NULL,
            vu_le timestamptz,
            ip text,
            nom_box text NOT NULL DEFAULT '',
            fabricant text NOT NULL DEFAULT '',
            maj_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    # Historique : une ligne par arrivee ou depart (depart = absent depuis 10 min, date du
    # dernier passage vu). Purge apres un an (presence.py).
    cur.execute("""
        CREATE TABLE IF NOT EXISTS reseau_evenement (
            id bigserial PRIMARY KEY,
            mac text NOT NULL,
            type text NOT NULL CHECK (type IN ('arrivee', 'depart')),
            quand timestamptz NOT NULL,
            ip text,
            nom text NOT NULL DEFAULT '',
            connu boolean NOT NULL DEFAULT false
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS reseau_evenement_quand ON reseau_evenement (quand DESC)")
    cur.execute("CREATE INDEX IF NOT EXISTS reseau_evenement_mac ON reseau_evenement (mac, quand DESC)")
    # « C'est moi » : l'appareil (ton telephone) dont les arrivees et departs declenchent les automatisations.
    cur.execute("ALTER TABLE appareil_reseau ADD COLUMN IF NOT EXISTS moi boolean NOT NULL DEFAULT false")


# ---------------------------------------------------------------------------
# Etape 21 — Revue d'usage (lot 32) : manger depuis le stock, silence des rappels
#            d'agenda, facture et garantie des objets, pieces et entretiens du materiel
# ---------------------------------------------------------------------------
@etape(21, "usage : poids des produits, silence des calendriers, garantie des objets, pieces et entretiens")
def _revue_usage(cur):
    # Cuisine : poids d'une unite d'un produit du stock (un yaourt, une barre...), pour
    # « Manger » en unites ; poids du paquet et d'une portion lus dans Open Food Facts.
    cur.execute("ALTER TABLE stock ADD COLUMN IF NOT EXISTS poids_unite_g numeric(10,2)")
    cur.execute("ALTER TABLE aliment_ref ADD COLUMN IF NOT EXISTS poids_g numeric(10,2)")
    cur.execute("ALTER TABLE aliment_ref ADD COLUMN IF NOT EXISTS portion_g numeric(10,2)")
    # Agenda : jours ou les rappels d'un calendrier partent (1 = lundi ... 7 = dimanche),
    # silence pendant ses evenements « Conges / Absence / RTT / Vacances », et periodes de
    # silence (calendrier_id vide = tous les calendriers). Seules les notifications sont coupees.
    cur.execute("ALTER TABLE calendrier ADD COLUMN IF NOT EXISTS rappels_jours smallint[] NOT NULL "
                "DEFAULT '{1,2,3,4,5,6,7}'")
    cur.execute("ALTER TABLE calendrier ADD COLUMN IF NOT EXISTS rappels_conges boolean NOT NULL DEFAULT false")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS calendrier_silence (
            id serial PRIMARY KEY,
            calendrier_id integer REFERENCES calendrier(id) ON DELETE CASCADE,
            debut date NOT NULL,
            fin date NOT NULL,
            motif text NOT NULL DEFAULT '',
            cree_le timestamptz NOT NULL DEFAULT now(),
            CHECK (fin >= debut)
        )
    """)
    # Maison : achat, garantie et facture (rangee dans le coffre a documents) d'un objet.
    cur.execute("ALTER TABLE objet ADD COLUMN IF NOT EXISTS date_achat date")
    cur.execute("ALTER TABLE objet ADD COLUMN IF NOT EXISTS magasin text")
    cur.execute("ALTER TABLE objet ADD COLUMN IF NOT EXISTS numero_serie text")
    cur.execute("ALTER TABLE objet ADD COLUMN IF NOT EXISTS garantie_mois integer "
                "CHECK (garantie_mois IS NULL OR garantie_mois BETWEEN 0 AND 600)")
    cur.execute("ALTER TABLE objet ADD COLUMN IF NOT EXISTS note text")
    cur.execute("ALTER TABLE objet ADD COLUMN IF NOT EXISTS facture_fichier_id integer "
                "REFERENCES fichier(id) ON DELETE SET NULL")
    # Sport : pieces d'un materiel (pneus, chaine...) qui comptent les km de leur parent
    # depuis leur montage, et entretiens qui reviennent (tous les X km et/ou X jours).
    cur.execute("ALTER TABLE sport_materiel ADD COLUMN IF NOT EXISTS parent_id integer "
                "REFERENCES sport_materiel(id) ON DELETE CASCADE")
    cur.execute("ALTER TABLE sport_materiel ADD COLUMN IF NOT EXISTS monte_le date")
    cur.execute("ALTER TABLE sport_materiel ADD COLUMN IF NOT EXISTS retire_le date")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS sport_entretien (
            id serial PRIMARY KEY,
            materiel_id integer NOT NULL REFERENCES sport_materiel(id) ON DELETE CASCADE,
            nom text NOT NULL,
            tous_km numeric(10,1) CHECK (tous_km IS NULL OR tous_km > 0),
            tous_jours integer CHECK (tous_jours IS NULL OR tous_jours > 0),
            fait_le date NOT NULL DEFAULT current_date,
            actif boolean NOT NULL DEFAULT true,
            cree_le timestamptz NOT NULL DEFAULT now(),
            CHECK (tous_km IS NOT NULL OR tous_jours IS NOT NULL)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS sport_entretien_fait (
            id serial PRIMARY KEY,
            entretien_id integer NOT NULL REFERENCES sport_entretien(id) ON DELETE CASCADE,
            fait_le date NOT NULL,
            km numeric(10,1),
            cree_le timestamptz NOT NULL DEFAULT now()
        )
    """)


# ---------------------------------------------------------------------------
# Etape 22 — Refonte Finance (lot 33) : comptes reels (solde calcule depuis des releves
#            et les mouvements), virements, import du releve bancaire, regles de
#            categorie, budgets, abonnements, projets lies a un compte
# ---------------------------------------------------------------------------
@etape(22, "finance : comptes reels, releves de solde, virements, imports, regles, budgets, abonnements")
def _finance_refonte(cur):
    # Comptes : type, compte par defaut (celui des mouvements sans compte precise), archive.
    cur.execute("ALTER TABLE compte ADD COLUMN IF NOT EXISTS type text NOT NULL DEFAULT 'epargne' "
                "CHECK (type IN ('courant', 'epargne', 'investissement', 'credit', 'especes'))")
    cur.execute("ALTER TABLE compte ADD COLUMN IF NOT EXISTS defaut boolean NOT NULL DEFAULT false")
    cur.execute("ALTER TABLE compte ADD COLUMN IF NOT EXISTS archive boolean NOT NULL DEFAULT false")
    cur.execute("ALTER TABLE compte ADD COLUMN IF NOT EXISTS banque text")
    cur.execute("ALTER TABLE compte ADD COLUMN IF NOT EXISTS ordre integer NOT NULL DEFAULT 0")
    cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS compte_un_seul_defaut ON compte ((true)) WHERE defaut")
    # Releves de solde : le solde d'un compte a la fin d'un jour (saisi, lu dans un releve
    # importe, ou a la creation). Le solde a toute autre date = releve le plus proche
    # + mouvements et virements entre les deux.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS finance_releve (
            id serial PRIMARY KEY,
            compte_id integer NOT NULL REFERENCES compte(id) ON DELETE CASCADE,
            le date NOT NULL,
            solde numeric(14,2) NOT NULL,
            source text NOT NULL DEFAULT 'manuel',
            cree_le timestamptz NOT NULL DEFAULT now(),
            UNIQUE (compte_id, le)
        )
    """)
    # Compte courant par defaut, cree une seule fois (s'il n'y a aucun compte par defaut).
    cur.execute("SELECT 1 FROM compte WHERE defaut")
    if cur.fetchone() is None:
        cur.execute("INSERT INTO compte (nom, solde, type, defaut, ordre) "
                    "VALUES ('Compte courant', 0, 'courant', true, -1)")
    # Chaque compte qui n'a encore aucun releve recoit son solde actuel comme premier releve.
    cur.execute("""INSERT INTO finance_releve (compte_id, le, solde, source)
                   SELECT c.id, current_date, c.solde, 'creation' FROM compte c
                   WHERE NOT EXISTS (SELECT 1 FROM finance_releve r WHERE r.compte_id = c.id)""")
    cur.execute("""
        CREATE OR REPLACE FUNCTION finance_compte_defaut() RETURNS integer
        LANGUAGE sql STABLE AS $$ SELECT id FROM compte WHERE defaut ORDER BY id LIMIT 1 $$
    """)
    # Imports de releves bancaires (fichier CSV, OFX ou QIF depose dans le hub).
    cur.execute("""
        CREATE TABLE IF NOT EXISTS finance_import (
            id serial PRIMARY KEY,
            compte_id integer NOT NULL REFERENCES compte(id) ON DELETE CASCADE,
            nom_fichier text NOT NULL DEFAULT '',
            format text NOT NULL DEFAULT '',
            lignes integer NOT NULL DEFAULT 0,
            ajoutees integer NOT NULL DEFAULT 0,
            rapprochees integer NOT NULL DEFAULT 0,
            doublons integer NOT NULL DEFAULT 0,
            du date,
            au date,
            importe_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    # Mouvements : compte (par defaut le compte courant), import d'origine et cle anti-doublon.
    cur.execute("ALTER TABLE finance_mouvement ADD COLUMN IF NOT EXISTS compte_id integer "
                "REFERENCES compte(id) ON DELETE CASCADE")
    cur.execute("ALTER TABLE finance_mouvement ALTER COLUMN compte_id SET DEFAULT finance_compte_defaut()")
    cur.execute("UPDATE finance_mouvement SET compte_id = finance_compte_defaut() WHERE compte_id IS NULL")
    cur.execute("ALTER TABLE finance_mouvement ADD COLUMN IF NOT EXISTS import_id integer "
                "REFERENCES finance_import(id) ON DELETE SET NULL")
    cur.execute("ALTER TABLE finance_mouvement ADD COLUMN IF NOT EXISTS cle_import text")
    cur.execute("ALTER TABLE finance_mouvement ADD COLUMN IF NOT EXISTS note text")
    cur.execute("ALTER TABLE finance_mouvement ADD COLUMN IF NOT EXISTS modifie_le timestamptz")
    cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS finance_mouvement_cle_import "
                "ON finance_mouvement (compte_id, cle_import) WHERE cle_import IS NOT NULL")
    cur.execute("CREATE INDEX IF NOT EXISTS finance_mouvement_compte_date ON finance_mouvement (compte_id, date_op)")
    # Virements entre deux comptes : ni depense ni revenu.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS finance_virement (
            id serial PRIMARY KEY,
            de_compte_id integer NOT NULL REFERENCES compte(id) ON DELETE CASCADE,
            vers_compte_id integer NOT NULL REFERENCES compte(id) ON DELETE CASCADE,
            montant numeric(12,2) NOT NULL CHECK (montant > 0),
            date_op date NOT NULL DEFAULT current_date,
            libelle text,
            cree_le timestamptz NOT NULL DEFAULT now(),
            CHECK (de_compte_id <> vers_compte_id)
        )
    """)
    # Cles de releve absorbees : ligne importee puis transformee en virement. Elle reste
    # reconnue comme « deja importee » si le meme releve est importe de nouveau.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS finance_cle_absorbee (
            compte_id integer NOT NULL REFERENCES compte(id) ON DELETE CASCADE,
            cle text NOT NULL,
            cree_le timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (compte_id, cle)
        )
    """)
    # Regles de categorie : un libelle qui contient ces mots -> cette categorie.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS finance_regle (
            id serial PRIMARY KEY,
            motif text NOT NULL,
            categorie_id integer NOT NULL REFERENCES finance_categorie(id) ON DELETE CASCADE,
            utilisee integer NOT NULL DEFAULT 0,
            cree_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    # Budget mensuel par categorie de depense.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS finance_budget (
            categorie_id integer PRIMARY KEY REFERENCES finance_categorie(id) ON DELETE CASCADE,
            montant numeric(12,2) NOT NULL CHECK (montant > 0),
            cree_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    # Abonnements : cout, frequence, prochaine echeance (calculee depuis « echeance ») et
    # rappel avant renouvellement. Ils ne creent pas de mouvement (le releve importe ou les
    # operations recurrentes s'en chargent).
    cur.execute("""
        CREATE TABLE IF NOT EXISTS finance_abonnement (
            id serial PRIMARY KEY,
            nom text NOT NULL,
            montant numeric(12,2) NOT NULL CHECK (montant > 0),
            frequence_mois smallint NOT NULL DEFAULT 1 CHECK (frequence_mois IN (1, 2, 3, 6, 12)),
            echeance date NOT NULL DEFAULT current_date,
            categorie_id integer REFERENCES finance_categorie(id) ON DELETE SET NULL,
            compte_id integer REFERENCES compte(id) ON DELETE SET NULL,
            rappel_jours smallint NOT NULL DEFAULT 7 CHECK (rappel_jours BETWEEN 0 AND 60),
            actif boolean NOT NULL DEFAULT true,
            note text,
            cree_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    # Projets d'epargne : compte dedie (sa jauge suit alors le solde du compte) et date visee.
    cur.execute("ALTER TABLE projet ADD COLUMN IF NOT EXISTS compte_id integer "
                "REFERENCES compte(id) ON DELETE SET NULL")
    cur.execute("ALTER TABLE projet ADD COLUMN IF NOT EXISTS echeance date")



@etape(23, "finance : rattrapage de l'etape 22 (table finance_cle_absorbee ajoutee apres une premiere livraison)")
def _finance_rattrapage(cur):
    # La premiere version livree du lot 33 n'avait pas la table finance_cle_absorbee : une base
    # migree avec elle est en version 22 sans cette table (« UndefinedTable » a l'import et a la
    # synchro). L'etape 22 n'est faite que de « IF NOT EXISTS » et d'insertions
    # conditionnelles : la rejouer ajoute seulement ce qui manque.
    _finance_refonte(cur)


# ---------------------------------------------------------------------------
# Etape 24 — lot 39 : livres EPUB
# ---------------------------------------------------------------------------
@etape(24, "livres : bibliotheque EPUB et place dans chaque livre")
def _livres(cur):
    # Le .epub et sa couverture sont dans /app/data/livres. La place dans le livre est un
    # chapitre + un nombre de caracteres : elle ne depend ni de l'ecran ni de la taille du texte.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS livre (
            id serial PRIMARY KEY,
            titre text NOT NULL,
            auteur text NOT NULL DEFAULT '',
            langue text NOT NULL DEFAULT '',
            nom_original text NOT NULL,
            nom_stockage text NOT NULL,
            taille bigint NOT NULL,
            sha256 text NOT NULL UNIQUE,
            couverture text,
            chapitres jsonb NOT NULL,
            sommaire jsonb NOT NULL DEFAULT '[]'::jsonb,
            chapitre integer NOT NULL DEFAULT 0,
            caractere integer NOT NULL DEFAULT 0,
            pourcent real NOT NULL DEFAULT 0,
            position_le timestamptz,
            ajoute_le timestamptz NOT NULL DEFAULT now(),
            termine_le timestamptz
        )
    """)

# ---------------------------------------------------------------------------
# Etape 25 — lot 41 : jeton « navi »
# ---------------------------------------------------------------------------
@etape(25, "acces : jeton « navi » pour la prise MCP")
def _jeton_navi(cur):
    # Un seul chemin permis a ce jeton : /api/mcp (acces.py, navi_prise.py).
    cur.execute("ALTER TABLE jeton_api DROP CONSTRAINT IF EXISTS jeton_api_droits_check")
    cur.execute("ALTER TABLE jeton_api ADD CONSTRAINT jeton_api_droits_check "
                "CHECK (droits IN ('lecture', 'proposition', 'ecriture', 'kiosque', 'navi'))")


# ---------------------------------------------------------------------------
# Etape 26 — lot 43 : Navi avec Hermes
# ---------------------------------------------------------------------------
@etape(26, "Navi : depense des modeles en ligne, moteur de chaque reponse")
def _navi_agent(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS navi_usage (
            id bigserial PRIMARY KEY,
            quand timestamptz NOT NULL DEFAULT now(),
            fournisseur text NOT NULL,
            modele text NOT NULL,
            conversation_id bigint,
            entree integer NOT NULL DEFAULT 0,
            cache_lu integer NOT NULL DEFAULT 0,
            cache_ecrit integer NOT NULL DEFAULT 0,
            sortie integer NOT NULL DEFAULT 0,
            cout numeric(12,6) NOT NULL DEFAULT 0
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS navi_usage_quand_idx ON navi_usage (quand)")
    # Reponse donnee par un modele en ligne : seules ces reponses (et leur question) peuvent y repartir.
    cur.execute("ALTER TABLE navi_message ADD COLUMN IF NOT EXISTS en_ligne boolean NOT NULL DEFAULT false")


# ---------------------------------------------------------------------------
# Etape 27 — Navi travaille seule (lot 48) : ce qu'elle a change, avec de quoi revenir en arriere
# ---------------------------------------------------------------------------
@etape(27, "Navi : historique de ce qu'elle fait seule")
def _navi_action(cur):
    # evenement_id et proposition_id sans contrainte : l'historique survit a la suppression de l'evenement.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS navi_action (
            id bigserial PRIMARY KEY,
            quand timestamptz NOT NULL DEFAULT now(),
            tache text NOT NULL CHECK (tache IN ('meteo', 'veille')),
            etat text NOT NULL CHECK (etat IN ('faite', 'proposee', 'retiree', 'annulee')),
            evenement_id integer,
            proposition_id integer,
            titre text NOT NULL DEFAULT '',
            avant jsonb,
            apres jsonb,
            raison text NOT NULL DEFAULT '',
            annulee_le timestamptz
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS navi_action_quand ON navi_action (quand DESC)")
    cur.execute("CREATE INDEX IF NOT EXISTS navi_action_evenement ON navi_action (evenement_id)")


# ---------------------------------------------------------------------------
# Etape 28 — Reseau : appareil associe a une fiche de contact, alertes selon ta presence (lot 52)
# ---------------------------------------------------------------------------
@etape(28, "reseau : appareils associes aux contacts, alertes selon la presence")
def _reseau_visiteurs(cur):
    # contact : chemin de la note dans le coffre (Contact/...) ; contact_nom : le nom retenu a ce
    # moment-la, garde si la note disparait. prevenir : quand annoncer l'arrivee de cette personne.
    cur.execute("ALTER TABLE appareil_reseau ADD COLUMN IF NOT EXISTS contact text NOT NULL DEFAULT ''")
    cur.execute("ALTER TABLE appareil_reseau ADD COLUMN IF NOT EXISTS contact_nom text NOT NULL DEFAULT ''")
    cur.execute("ALTER TABLE appareil_reseau ADD COLUMN IF NOT EXISTS prevenir text NOT NULL DEFAULT 'toujours' "
                "CHECK (prevenir IN ('toujours', 'absent', 'jamais'))")
    # contexte : ou etait l'utilisateur quand l'appareil est arrive. Vide = arrivee pas encore jugee.
    cur.execute("ALTER TABLE reseau_presence ADD COLUMN IF NOT EXISTS contexte text NOT NULL DEFAULT '' "
                "CHECK (contexte IN ('', 'chez_moi', 'absent', 'inconnu'))")
    # Appareils deja la au moment de la mise a jour : deja signales, a ne pas annoncer une deuxieme fois.
    cur.execute("UPDATE reseau_presence SET contexte='inconnu' WHERE actif AND contexte=''")


# ---------------------------------------------------------------------------
# Etape 29 — lot 58 : notifications gardees par le hub et envoyees a l'appli du telephone
# ---------------------------------------------------------------------------
@etape(29, "notifications : gardees par le hub, jeton du telephone")
def _notifications(cur):
    # Gardees 30 jours : le telephone recoit au retour ce qu'il a manque (notifications.py).
    cur.execute("""
        CREATE TABLE IF NOT EXISTS notification (
            id bigserial PRIMARY KEY,
            creee_le timestamptz NOT NULL DEFAULT now(),
            sujet text NOT NULL,
            titre text NOT NULL,
            message text NOT NULL DEFAULT '',
            priorite smallint NOT NULL DEFAULT 3 CHECK (priorite BETWEEN 1 AND 5),
            tags jsonb NOT NULL DEFAULT '[]'::jsonb
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS notification_creee_le_idx ON notification (creee_le)")
    # Jeton du telephone : lire les notifications, rien d'autre (acces.py).
    cur.execute("ALTER TABLE jeton_api DROP CONSTRAINT IF EXISTS jeton_api_droits_check")
    cur.execute("ALTER TABLE jeton_api ADD CONSTRAINT jeton_api_droits_check "
                "CHECK (droits IN ('lecture', 'proposition', 'ecriture', 'kiosque', 'navi', 'notifications'))")


# ---------------------------------------------------------------------------
# Etape 30 — lot 59 : appareils connectes et code de la tablette
# ---------------------------------------------------------------------------
@etape(30, "securite : appareils connectes, code de la tablette")
def _connexions(cur):
    cur.execute("ALTER TABLE session ADD COLUMN IF NOT EXISTS id bigserial")
    cur.execute("ALTER TABLE session ADD COLUMN IF NOT EXISTS appareil text NOT NULL DEFAULT ''")
    cur.execute("ALTER TABLE session ADD COLUMN IF NOT EXISTS ip text NOT NULL DEFAULT ''")
    cur.execute("ALTER TABLE session ADD COLUMN IF NOT EXISTS vue_le timestamptz")
    # Une seule ligne ; seul le hachage du code y est. essais : essais rates de suite (auth.py).
    cur.execute("""
        CREATE TABLE IF NOT EXISTS code_tablette (
            id integer PRIMARY KEY DEFAULT 1 CHECK (id = 1),
            salt text NOT NULL,
            hash text NOT NULL,
            iterations integer NOT NULL,
            essais integer NOT NULL DEFAULT 0,
            maj timestamptz NOT NULL DEFAULT now()
        )
    """)


# ---------------------------------------------------------------------------
# Etape 31 — lot 60 : ressenti apres chaque seance
# ---------------------------------------------------------------------------
@etape(31, "sport : ressenti des seances (effort, forme)")
def _ressenti(cur):
    # effort : 1 (tres facile) a 10 (maximal). forme : 1 (tres basse) a 5 (excellente), apres la seance.
    # ressenti_le : quand l'utilisateur a repondu ; rempli sans note = question passee, a ne plus poser.
    cur.execute("ALTER TABLE fit_seance ADD COLUMN IF NOT EXISTS ressenti_effort smallint "
                "CHECK (ressenti_effort BETWEEN 1 AND 10)")
    cur.execute("ALTER TABLE fit_seance ADD COLUMN IF NOT EXISTS ressenti_forme smallint "
                "CHECK (ressenti_forme BETWEEN 1 AND 5)")
    cur.execute("ALTER TABLE fit_seance ADD COLUMN IF NOT EXISTS ressenti_le timestamptz")


# ---------------------------------------------------------------------------
# Etape 32 — lot 61 : evenements sportifs et type des semaines
# ---------------------------------------------------------------------------
@etape(32, "sport : evenements a preparer, type des semaines")
def _objectifs(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS objectif_sport (
            id serial PRIMARY KEY,
            nom text NOT NULL,
            type text NOT NULL DEFAULT 'competition' CHECK (type IN ('competition', 'test', 'voyage', 'autre')),
            jour date NOT NULL,
            jour_fin date CHECK (jour_fin > jour),
            principal boolean NOT NULL DEFAULT false,
            prepa_debut date CHECK (prepa_debut < jour),
            lieu text NOT NULL DEFAULT '',
            details text NOT NULL DEFAULT '',
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    # type vide : la semaine reprend ce que dit la note de l'utilisateur (plan_sport.py).
    cur.execute("""
        CREATE TABLE IF NOT EXISTS semaine_sport (
            lundi date PRIMARY KEY CHECK (extract(isodow FROM lundi) = 1),
            type text CHECK (type IN ('travail', 'allegee', 'affutage', 'repos'))
        )
    """)


# ---------------------------------------------------------------------------
# Etape 33 — lot 62 : menu de la semaine
# ---------------------------------------------------------------------------
@etape(33, "cuisine : menu de la semaine")
def _menu(cur):
    # Repas auxquels une recette peut servir, separes par des virgules : NULL = dejeuner et diner, vide = jamais.
    cur.execute("ALTER TABLE recette ADD COLUMN IF NOT EXISTS menu_repas text")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS menu_semaine (
            lundi date PRIMARY KEY,
            valide_le timestamptz,              -- l'utilisateur a valide : les courses de cette semaine sont suivies
            mot text,                           -- phrase de Navi
            compose_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    # Une ligne par repas ; une case videe garde sa ligne (recette_id et titre a NULL).
    cur.execute("""
        CREATE TABLE IF NOT EXISTS menu_repas (
            id serial PRIMARY KEY,
            jour date NOT NULL,
            repas text NOT NULL CHECK (repas IN ('petit_dej', 'dejeuner', 'collation', 'diner')),
            recette_id integer REFERENCES recette(id) ON DELETE SET NULL,
            titre text,                         -- repas libre (« restaurant ») : sans recette
            portions numeric(5,2) NOT NULL DEFAULT 1,
            source text NOT NULL DEFAULT 'hub',  -- hub, navi ou moi
            verrouille boolean NOT NULL DEFAULT false,
            mange_le timestamptz,
            maj timestamptz NOT NULL DEFAULT now(),
            UNIQUE (jour, repas)
        )
    """)


# ---------------------------------------------------------------------------
# Etape 34 — lot 69 : une connexion se valide sur le telephone, la tablette ou avec un code papier
# ---------------------------------------------------------------------------
@etape(34, "connexion : validation par le telephone, la tablette ou un code papier")
def _double_auth(cur):
    # Une seule ligne. Eteinte tant que les trois moyens n'ont pas ete essayes.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS double_auth (
            id integer PRIMARY KEY CHECK (id = 1),
            active boolean NOT NULL DEFAULT false,
            activee_le timestamptz,
            essai_telephone timestamptz,
            essai_tablette timestamptz,
            essai_papier timestamptz,
            lien_empreinte text,                -- code a taper dans l'appli pour relier un telephone (5 minutes)
            lien_expire timestamptz,
            lien_essais integer NOT NULL DEFAULT 0
        )
    """)
    # Cle publique seulement : la cle qui signe ne sort jamais de la puce du telephone.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS telephone_cle (
            id serial PRIMARY KEY,
            nom text NOT NULL,
            cle text NOT NULL,
            cree_le timestamptz NOT NULL DEFAULT now(),
            vue_le timestamptz,
            revoque_le timestamptz
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS connexion_demande (
            id text PRIMARY KEY,
            attente text NOT NULL UNIQUE,       -- empreinte du cookie du navigateur qui attend
            sorte text NOT NULL CHECK (sorte IN ('connexion', 'essai')),
            numero integer NOT NULL,
            appareil text NOT NULL DEFAULT '',
            ip text NOT NULL DEFAULT '',
            passage boolean NOT NULL DEFAULT false,
            etat text NOT NULL DEFAULT 'attente' CHECK (etat IN ('attente', 'validee', 'refusee', 'utilisee')),
            rates integer NOT NULL DEFAULT 0,
            par text,                           -- telephone, soi (l'appli pour elle-meme), tablette ou papier
            telephone_id integer,
            cree_le timestamptz NOT NULL DEFAULT now(),
            expire timestamptz NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS code_secours (
            id serial PRIMARY KEY,
            empreinte text NOT NULL UNIQUE,
            cree_le timestamptz NOT NULL DEFAULT now(),
            utilise_le timestamptz
        )
    """)
    cur.execute("ALTER TABLE session ADD COLUMN IF NOT EXISTS passage boolean NOT NULL DEFAULT false")
    cur.execute("ALTER TABLE session ADD COLUMN IF NOT EXISTS telephone_id integer")


# ---------------------------------------------------------------------------
# Etape 35 — lot 70 : mails tries par Navi
# ---------------------------------------------------------------------------
@etape(35, "Navi : mails (tri en lecture seule)")
def _mails(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS mail_boite (
            id serial PRIMARY KEY,
            adresse text NOT NULL UNIQUE,
            essai_le timestamptz,
            releve_le timestamptz,              -- dernier releve reussi
            erreur text
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS mail (
            id serial PRIMARY KEY,
            boite_id integer NOT NULL REFERENCES mail_boite(id) ON DELETE CASCADE,
            cle text NOT NULL,                  -- identifiant donne par Gmail, le meme dans tous les dossiers
            dossier text NOT NULL CHECK (dossier IN ('inbox', 'spam')),
            present boolean NOT NULL DEFAULT true,
            recu_le timestamptz NOT NULL,
            nom text NOT NULL DEFAULT '',
            adresse text NOT NULL DEFAULT '',
            objet text NOT NULL DEFAULT '',
            message_id text NOT NULL DEFAULT '',
            liste boolean NOT NULL DEFAULT false,
            verifie boolean NOT NULL DEFAULT false,   -- Gmail confirme que le mail vient bien de ce domaine
            origine text NOT NULL DEFAULT '',         -- domaine qui a vraiment envoye, vide si inconnu
            texte text,                               -- debut du mail, efface des qu'il est trie
            resume text,
            categorie text CHECK (categorie IN ('repondre', 'savoir', 'sans_interet', 'spam')),
            source text,                              -- gmail, onglet, regle, navi, moi ou hub
            essais integer NOT NULL DEFAULT 0,
            traite_le timestamptz,
            UNIQUE (boite_id, cle)
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS mail_recu_idx ON mail (recu_le)")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS mail_regle (
            id serial PRIMARY KEY,
            adresse text NOT NULL UNIQUE,
            categorie text NOT NULL CHECK (categorie IN ('repondre', 'savoir', 'sans_interet', 'spam'))
        )
    """)


# ---------------------------------------------------------------------------
# Etape 36 — fiches de Navi (lot 71)
# ---------------------------------------------------------------------------
@etape(36, "Navi : lectures de ses fiches courtes")
def _navi_fiches(cur):
    # Sert seulement a dire quelles fiches ne sont jamais ouvertes. Le texte des fiches reste dans le coffre.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS navi_fiche (
            chemin text PRIMARY KEY,
            lectures integer NOT NULL DEFAULT 0,
            premiere timestamptz NOT NULL DEFAULT now(),
            derniere timestamptz NOT NULL DEFAULT now()
        )
    """)


# ---------------------------------------------------------------------------
# Etape 37 — lot 72 : ce que Navi ecrit directement, heure de fin des evenements
# ---------------------------------------------------------------------------
@etape(37, "Navi : ecritures directes annulables ; agenda : heure de fin et chevauchements")
def _navi_direct(cur):
    # lignes : [{table, id, avant, apres}], de quoi remettre l'etat d'avant (navi_direct.py).
    # domaine est libre : chaque module de Navi a le sien. avis_le : annoncee dans l'avis du jour.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS navi_ecriture (
            id bigserial PRIMARY KEY,
            quand timestamptz NOT NULL DEFAULT now(),
            domaine text NOT NULL,
            texte text NOT NULL,
            raison text NOT NULL DEFAULT '',
            lignes jsonb NOT NULL,
            etat text NOT NULL DEFAULT 'faite' CHECK (etat IN ('faite', 'annulee')),
            annulee_le timestamptz,
            avis_le timestamptz
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS navi_ecriture_quand ON navi_ecriture (quand)")
    # heure_fin : heure locale, le dernier jour de l'evenement ; NULL = fin inconnue.
    cur.execute("ALTER TABLE evenement ADD COLUMN IF NOT EXISTS heure_fin time")
    cur.execute("ALTER TABLE evenement_externe ADD COLUMN IF NOT EXISTS heure_fin time")
    # libre : marque « disponible » dans Outlook, ou annule ; n'occupe pas le creneau.
    cur.execute("ALTER TABLE evenement_externe ADD COLUMN IF NOT EXISTS libre boolean NOT NULL DEFAULT false")
    # Chevauchements que l'utilisateur juge normaux (chevauchements.py) : une fois, ou toujours pour ces deux titres.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS chevauchement_normal (
            cle text PRIMARY KEY,
            libelle text NOT NULL,
            cree_le timestamptz NOT NULL DEFAULT now()
        )
    """)


# ---------------------------------------------------------------------------
# Etape 38 — lot 73 : ce que Navi a deja regarde dans l'argent (elle ne refait pas ce que l'utilisateur a annule)
# ---------------------------------------------------------------------------
@etape(38, "Navi : depenses et abonnements deja regardes")
def _navi_argent(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS navi_depense_vue (
            mouvement_id integer PRIMARY KEY REFERENCES finance_mouvement(id) ON DELETE CASCADE,
            quand timestamptz NOT NULL DEFAULT now()
        )
    """)
    # cle : « nouveau:<commercant> » ou « prix:<abonnement>:<montant> ».
    cur.execute("""
        CREATE TABLE IF NOT EXISTS navi_abonnement_vu (
            cle text PRIMARY KEY,
            quand timestamptz NOT NULL DEFAULT now()
        )
    """)


@etape(39, "messages : conversations suivies, messages recus et brouillons de Navi")
def _039(cur):
    """Lot 74. Contenu garde 30 jours. « fil » : cle de la conversation sur le telephone (une empreinte).
    message_brouillon.texte : ce que Navi a ecrit ; envoye : le texte exact que l'utilisateur a accorde.
    etat : attente, pret, laisse (a l'utilisateur d'ecrire), valide, envoi, envoye, echec, ignore, remplace."""
    cur.execute("""
        CREATE TABLE IF NOT EXISTS message_fil (
            id serial PRIMARY KEY,
            source text NOT NULL,
            contact text NOT NULL,
            nom text NOT NULL,
            fil text NOT NULL,
            reponse boolean NOT NULL DEFAULT false,
            maj timestamptz NOT NULL DEFAULT now(),
            UNIQUE (source, contact)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS message (
            id serial PRIMARY KEY,
            fil_id integer NOT NULL REFERENCES message_fil(id) ON DELETE CASCADE,
            moi boolean NOT NULL,
            texte text NOT NULL,
            heure timestamptz NOT NULL,
            recu_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS message_unique ON message (fil_id, heure, moi, md5(texte))")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS message_brouillon (
            id serial PRIMARY KEY,
            fil_id integer NOT NULL REFERENCES message_fil(id) ON DELETE CASCADE,
            message_id integer NOT NULL REFERENCES message(id) ON DELETE CASCADE,
            etat text NOT NULL DEFAULT 'attente',
            texte text,
            envoye text,
            note text,
            essais integer NOT NULL DEFAULT 0,
            incertain boolean NOT NULL DEFAULT false,
            cree_le timestamptz NOT NULL DEFAULT now(),
            pret_le timestamptz,
            valide_le timestamptz,
            pris_le timestamptz,
            fini_le timestamptz
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS message_brouillon_fil ON message_brouillon (fil_id, id DESC)")


@etape(40, "Navi : boites Outlook (mails)")
def _mail_outlook(cur):
    """Lot 76. jeton : renouvellement donne par Microsoft, lecture seule ; jamais renvoye par une route."""
    cur.execute("""
        CREATE TABLE IF NOT EXISTS mail_outlook (
            boite_id integer PRIMARY KEY REFERENCES mail_boite(id) ON DELETE CASCADE,
            jeton text NOT NULL,
            a_relier boolean NOT NULL DEFAULT false,   -- Microsoft a refuse le jeton : attendre l'utilisateur
            relie_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("ALTER TABLE mail ADD COLUMN IF NOT EXISTS lien text")     # Outlook donne le lien de chaque mail



@etape(41, "messages : ce que Navi propose de noter sur les fiches")
def _message_fait(cur):
    """Lot 77. genre : savoir, ton ou echange ; etat : propose, note, ignore. extrait : le message d'ou vient le fait. Garde 30 jours.
    fiche_lu : dernier message de la conversation deja relu pour la fiche."""
    cur.execute("ALTER TABLE message_fil ADD COLUMN IF NOT EXISTS fiche_lu integer NOT NULL DEFAULT 0")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS message_fait (
            id serial PRIMARY KEY,
            contact text NOT NULL,
            nom text NOT NULL,
            source text NOT NULL,
            genre text NOT NULL,
            texte text NOT NULL,
            extrait text,
            heure timestamptz NOT NULL,
            etat text NOT NULL DEFAULT 'propose',
            cree_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    # Anciens messages importes. messages : [[moi, texte, ms]], vide des que la relecture est finie. etat : choix, attente, fini, echec.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS message_import (
            id serial PRIMARY KEY,
            source text NOT NULL,
            nom text NOT NULL,
            contact text,
            etat text NOT NULL DEFAULT 'choix',
            messages jsonb NOT NULL,
            total integer NOT NULL,
            position integer NOT NULL DEFAULT 0,
            faits jsonb NOT NULL DEFAULT '[]',
            essais integer NOT NULL DEFAULT 0,
            note text,
            debut bigint,
            fin bigint,
            cree_le timestamptz NOT NULL DEFAULT now(),
            fini_le timestamptz
        )
    """)



@etape(42, "messages : de quoi creer une fiche depuis une conversation importee")
def _message_import_infos(cur):
    """Lot 78. infos : {nom, telephone, instagram…} lus dans l'export. Le carnet d'adresses importe attend dans la meme table, source « carnet »."""
    cur.execute("ALTER TABLE message_import ADD COLUMN IF NOT EXISTS infos jsonb")


@etape(43, "Navi : depenses non reconnues redemandees, depenses annulees laissees")
def _navi_depense_raison(cur):
    """Lot 80. raison : « rangee » (Navi l'a rangee : de nouveau sans categorie, c'est que l'utilisateur a annule) ou « inconnu » (Navi n'a
    pas su). avec : le modele et les categories de cette reponse ; s'ils changent, Navi reessaie. Avant ce lot, les deux
    etaient confondues : une depense non reconnue etait laissee pour toujours."""
    cur.execute("ALTER TABLE navi_depense_vue ADD COLUMN IF NOT EXISTS raison text NOT NULL DEFAULT 'rangee'")
    cur.execute("ALTER TABLE navi_depense_vue ADD COLUMN IF NOT EXISTS avec text NOT NULL DEFAULT ''")
    cur.execute("""
        UPDATE navi_depense_vue v SET raison = 'inconnu' WHERE NOT EXISTS (
            SELECT 1 FROM navi_ecriture e, jsonb_array_elements(e.lignes) l
            WHERE l->>'table' = 'finance_mouvement' AND l->>'id' = v.mouvement_id::text)
    """)


@etape(44, "finance : destinataires qui sont en fait un autre compte de l'utilisateur")
def _virement_regle(cur):
    """Lot 81. motif : les mots du libelle (finance_import.motif_de), a l'identique. Choisi par l'utilisateur, jamais devine."""
    cur.execute("""
        CREATE TABLE IF NOT EXISTS finance_virement_regle (
            id serial PRIMARY KEY,
            motif text NOT NULL UNIQUE,
            compte_id integer NOT NULL REFERENCES compte(id) ON DELETE CASCADE,
            cree_le timestamptz NOT NULL DEFAULT now()
        )
    """)


@etape(45, "finance : virements reconnus dans les deux sens, compte par compte")
def _virement_regle_sens(cur):
    """Lot 82. sens : 'vers' (une depense part vers compte_id) ou 'depuis' (un revenu vient de compte_id). source_id : le compte
    du releve ; NULL pour les choix du lot 81, valables partout."""
    cur.execute("""
        ALTER TABLE finance_virement_regle
            ADD COLUMN IF NOT EXISTS sens text NOT NULL DEFAULT 'vers' CHECK (sens IN ('vers','depuis')),
            ADD COLUMN IF NOT EXISTS source_id integer REFERENCES compte(id) ON DELETE CASCADE,
            DROP CONSTRAINT IF EXISTS finance_virement_regle_motif_key
    """)
    cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS finance_virement_regle_uniq "
                "ON finance_virement_regle (motif, sens, (COALESCE(source_id, 0)))")


@etape(46, "finance : un projet peut suivre plusieurs comptes")
def _projet_comptes(cur):
    """Lot 83. comptes : la liste des comptes suivis. Un compte supprime y reste (il est ignore) : restaure, il est suivi de nouveau.
    NULL (projet restaure d'une corbeille plus ancienne) : on prend compte_id, garde egal au premier compte de la liste."""
    cur.execute("ALTER TABLE projet ADD COLUMN IF NOT EXISTS comptes integer[]")
    cur.execute("UPDATE projet SET comptes = CASE WHEN compte_id IS NULL THEN '{}' ELSE ARRAY[compte_id] END WHERE comptes IS NULL")


@etape(47, "finance : le mois ou une operation compte (salaire, loyer)")
def _mois_compte(cur):
    """Lot 83. mois_compte : le 1er du mois ou l'operation compte, NULL = le mois de sa date. Voir finance_mois.py."""
    cur.execute("ALTER TABLE finance_mouvement ADD COLUMN IF NOT EXISTS mois_compte date, ADD COLUMN IF NOT EXISTS mois_source text")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS finance_mois_regle (
            id serial PRIMARY KEY,
            type text NOT NULL CHECK (type IN ('depense','revenu')),
            motif text NOT NULL,
            a_partir integer NOT NULL,
            cree_le timestamptz NOT NULL DEFAULT now(),
            UNIQUE (type, motif)
        )
    """)




@etape(48, "contacts : une photo par fiche")
def _048(cur):
    """Lot 84. L'image est dans /app/data/contacts, la fiche (note du coffre) n'est pas modifiee."""
    cur.execute("""
        CREATE TABLE IF NOT EXISTS contact_photo (
            id serial PRIMARY KEY,
            contact text NOT NULL UNIQUE,
            fichier text NOT NULL,
            mis_le timestamptz NOT NULL DEFAULT now()
        )
    """)



@etape(49, "messages : ce que l'utilisateur demande de repondre")
def _049(cur):
    """Lot 85. NULL : brouillon prepare d'office ; "" : redemande sans precision."""
    cur.execute("ALTER TABLE message_brouillon ADD COLUMN IF NOT EXISTS demande text")



@etape(50, "messages : photos des conversations")
def _050(cur):
    """Lot 87. image : empreinte donnee par le telephone ; fichier : nom dans /app/data/messages-photos."""
    cur.execute("""
        CREATE TABLE IF NOT EXISTS message_photo (
            id serial PRIMARY KEY,
            fil_id integer NOT NULL REFERENCES message_fil(id) ON DELETE CASCADE,
            message_id integer REFERENCES message(id) ON DELETE CASCADE,
            image text UNIQUE,
            fichier text,
            etat text NOT NULL DEFAULT 'attendue',
            cree_le timestamptz NOT NULL DEFAULT now()
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS message_photo_message ON message_photo (message_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS message_photo_fil ON message_photo (fil_id)")


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------
_VERROU = 482917    # identifiant arbitraire du verrou PostgreSQL des migrations


def _attendre_base(essais=30):
    """La base peut demarrer apres l'application : on patiente (~60 s max)."""
    for i in range(essais):
        try:
            with connexion() as conn, conn.cursor() as cur:
                cur.execute("SELECT 1")
            return
        except (psycopg.OperationalError, psycopg_pool.PoolTimeout) as e:
            print(f"Base pas encore prete ({i + 1}/{essais}) :", e)
            time.sleep(2)
    raise RuntimeError("Impossible de se connecter a la base")


def migrer():
    """Applique les etapes manquantes. Appele au demarrage de l'application."""
    os.makedirs(FICHIERS_DIR, exist_ok=True)
    os.makedirs(MINIATURES_DIR, exist_ok=True)  # cree aussi le dossier des photos
    _attendre_base()
    numeros = [n for n, _, _ in ETAPES]
    if numeros != sorted(set(numeros)):
        raise RuntimeError("migrations.py : numeros d'etapes en double ou dans le desordre")

    with connexion() as conn, conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS schema_version (
                version integer PRIMARY KEY,
                description text NOT NULL,
                appliquee_le timestamptz NOT NULL DEFAULT now()
            )
        """)
        conn.commit()

    appliquees = 0
    for numero, description, fonction in ETAPES:
        with connexion() as conn:
            with conn.transaction(), conn.cursor() as cur:
                # Verrou : une seule instance applique les migrations a la fois.
                cur.execute("SELECT pg_advisory_xact_lock(%s)", (_VERROU,))
                cur.execute("SELECT 1 FROM schema_version WHERE version=%s", (numero,))
                if cur.fetchone():
                    continue
                print(f"Migration {numero} : {description}…")
                try:
                    fonction(cur)
                except Exception as e:
                    raise RuntimeError(f"Migration {numero} ({description}) en echec : {e}") from e
                cur.execute("INSERT INTO schema_version (version, description) VALUES (%s, %s)",
                            (numero, description))
            appliquees += 1
    print(f"Schema de la base : version {numeros[-1]} ({appliquees} etape(s) appliquee(s) au demarrage)")

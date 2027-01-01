"""Connexion partagee a PostgreSQL (pool) pour main.py et sport_fit.py.

Au lieu d'ouvrir une connexion neuve a chaque requete, on garde quelques
connexions ouvertes et on les reutilise. Utilisation :

    with connexion() as conn, conn.cursor() as cur:
        cur.execute(...)

En sortie du bloc, la transaction est validee (ou annulee en cas d'erreur)
et la connexion retourne dans le pool.

Lot 45 : un endpoint peut en appeler un autre qui ouvre sa propre connexion (l'accueil
le fait). Avant, une dizaine de ces demandes arrivant ensemble prenaient toutes les
connexions, puis chacune attendait une seconde connexion que personne ne rendait : le
hub entier restait fige 30 secondes, puis repondait par des erreurs. Maintenant, seules
PLACES demandes tiennent une connexion en meme temps (les autres attendent leur tour) et
le pool en garde assez pour que chacune en ouvre jusqu'a PROFONDEUR a la fois.
"""
import os
import threading
from contextlib import contextmanager

from psycopg_pool import ConnectionPool, PoolTimeout

DSN = (
    f"host={os.environ.get('POSTGRES_HOST', 'db')} "
    f"port={os.environ.get('POSTGRES_PORT', '5432')} "
    f"dbname={os.environ['POSTGRES_DB']} "
    f"user={os.environ['POSTGRES_USER']} "
    f"password={os.environ['POSTGRES_PASSWORD']}"
)

PLACES = 10              # demandes qui utilisent la base en meme temps
PROFONDEUR = 3           # connexions imbriquees au plus dans une meme demande (2 constatees)
ATTENTE_S = 15           # attente maximale d'une place, puis d'une connexion (secondes)

_places = threading.BoundedSemaphore(PLACES)
_fil = threading.local()

_pool = ConnectionPool(
    DSN,
    min_size=4,          # lot 40 : la page envoie plusieurs demandes a la fois, sans attendre de connexion
    max_size=PLACES * PROFONDEUR,       # PostgreSQL en accepte 100 par defaut
    timeout=ATTENTE_S,
    max_idle=600,        # ferme les connexions inutilisees depuis 10 min (au-dela de min_size)
    check=ConnectionPool.check_connection,  # verifie la connexion avant de la preter
                                            # (utile apres un redemarrage de la base)
    open=False,          # ouvert au demarrage de l'application (ouvrir_pool)
    name="hub",
)


def ouvrir_pool():
    # wait=False : l'application demarre meme si la base n'est pas encore prete ;
    # init_db() reessaie de son cote.
    _pool.open(wait=False)


def fermer_pool():
    _pool.close()


@contextmanager
def connexion():
    # Le compteur est garde dans une variable : un flux (Navi) peut finir dans un autre fil que celui du depart.
    ouvertes = getattr(_fil, "ouvertes", None)
    if ouvertes is None:
        ouvertes = _fil.ouvertes = [0]
    premiere = ouvertes[0] == 0
    if premiere and not _places.acquire(timeout=ATTENTE_S):
        raise PoolTimeout(f"aucune place libre pour la base apres {ATTENTE_S} s")
    ouvertes[0] += 1
    try:
        with _pool.connection() as conn:
            yield conn
    finally:
        ouvertes[0] -= 1
        if premiere:
            _places.release()

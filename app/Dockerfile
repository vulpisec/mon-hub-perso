FROM python:3.12-slim
WORKDIR /app

# Messages print() envoyés immédiatement aux journaux (sinon retenus en mémoire tampon).
ENV PYTHONUNBUFFERED=1

# ffmpeg + ffprobe : miniatures des vidéos + lecture date/GPS/durée.
# tzdata : fuseaux horaires (TZ=Europe/Paris, défini dans docker-compose.yml).
# Placé avant l'installation pip pour profiter du cache Docker (couche stable).
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg tzdata \
    && rm -rf /var/lib/apt/lists/*

# Compte sans privilèges qui fait tourner l'application (UID fixe 10001).
# Ses deux dossiers de données existent dans l'image : un volume neuf en reprend le propriétaire.
RUN useradd --system --uid 10001 --user-group --home-dir /app --shell /usr/sbin/nologin hub \
    && mkdir -p /app/data /app/obsidian && chown hub:hub /app/data /app/obsidian

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Le code reste propriété de root : le compte hub peut le lire, pas le modifier.
COPY . .

USER hub
# Lot 58 : un telephone a l'ecoute garde une liaison ouverte ; a l'arret, le hub ne l'attend que 3 secondes.
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "3"]

# Licences des composants tiers

## Joints à ce dépôt

| Composant | Licence | Emplacement |
| --- | --- | --- |
| Leaflet 1.9.4 | BSD-2-Clause | `app/static/vendor/leaflet/` (licence jointe) |
| marked 15.0.12 | MIT | `app/static/js/vendor/marked.min.js` (licence : `LICENCE-marked.txt`) |
| DOMPurify 3.4.17 | Apache-2.0 ou MPL-2.0 | `app/static/js/vendor/purify.min.js` (licence : `LICENCE-dompurify.txt`) |
| Roboto, JetBrains Mono | SIL OFL 1.1 | `app/static/fonts/ile/` (licences jointes) |
| Fond en courbes de niveau, personnage Hermes | MIT (projet « Île », même auteur) | `app/static/fonds/courbes.webp`, `app/static/hermes.png` |

## Installés à la construction de l'image, non joints

FastAPI (MIT), Uvicorn (BSD-3-Clause), psycopg (LGPL-3.0), python-multipart (Apache-2.0), Pillow (MIT-CMU), icalendar (BSD-2-Clause), recurring-ical-events (LGPL-3.0), pypdf (BSD-3-Clause), cryptography (Apache-2.0 ou BSD-3-Clause), et le SDK FIT de Garmin, soumis à son propre accord (*FIT Protocol License Agreement*), à lire avant tout usage commercial.

Les images Docker (PostgreSQL, Caddy, Vaultwarden, Hermes Agent, Python) et les services interrogés (Open-Meteo, Open Food Facts, OpenStreetMap, Nominatim, Ciqual) ont aussi leurs conditions d'utilisation.

Les noms et marques cités appartiennent à leurs propriétaires. Ce projet n'est affilié à aucun d'eux.

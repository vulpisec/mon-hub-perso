# Mon Hub Perso

A self-hosted personal dashboard that brings together what people usually hand over to ten online services: sleep and training, food, calendar, finances, notes, documents, photos, passwords, the state of the home network, and an assistant that can run entirely on local models.

Its principle fits in one sentence: **nothing leaves the machine without a reason that has been weighed**. The hub has no door open to the Internet. It is used from home or through a VPN.

**[Lire cette page en français](README.md)**

![Home page of the hub, with the weather, food to finish and last night's sleep](docs/captures/accueil.png)

<sub>Every screenshot shows made-up data (`app/donnees_exemple.py`). The interface is in French.</sub>

## Network and security

![Security diagram: a single entry point through Caddy, separate networks with no way out, a locked-in AI agent, and exits chosen one by one](docs/schemas/securite-en.svg)

- **A single entry point.** Caddy is the only container that publishes ports. The database and the password vault sit on an `internal` Docker network: even if compromised, they cannot send anything out.
- **The AI runtime is locked in.** It only sees the hub, and has no egress, no disk and no API key. A relay inside the hub picks the model, removes tools that are not allowed, tracks spending and decides what may leave, domain by domain.
- **Docker access is isolated.** The Docker socket is equivalent to root: a single container sees it, and that container has no network, no secrets and no Linux capabilities. It is off by default.
- **Signing in takes an approval.** PBKDF2 with 600,000 rounds, sessions and tokens stored only as hashes, throttled attempts, and a second factor: a signature on the phone, a code on the tablet, or a single-use paper code.
- **Narrow tokens.** Six scopes. A "proposal" token changes nothing by itself: its writes wait for approval.
- **Strict pages.** The content security policy forbids any inline script and any script or style from elsewhere. No CDN: libraries and fonts are served by the hub.
- **Outside content does not give orders.** Once the assistant has read text from outside, its writes become proposals to approve.
- **Tests guard these choices.** About 1,800 automated tests. Some of them read `docker-compose.yml` and the `Caddyfile`, and fail if a port opens, if a secret is written in clear text or if the database gains a way out.

### Threats considered

| Threat | Answer |
| --- | --- |
| A device on the home network turns hostile | HTTPS everywhere, password and second factor, throttling, a notification after five failed attempts |
| A website you visit tries to act on the hub | `SameSite=Lax`, `HttpOnly`, `Secure` cookie, and an `Origin` check on every write |
| Booby-trapped text (product name, note, book, email) contains code | Escaping, DOMPurify, strict CSP |
| Booby-trapped text gives orders to the assistant | Its writes become proposals, and the limits live in the code, not in the prompt |
| A container is compromised | Separate networks, unprivileged user, read-only code, `no-new-privileges` |
| An online model learns too much | Finance, contacts, notes and work are closed by default, and the hub does the filtering |
| A copy of the database leaks | The hub's password, sessions, tokens and codes are only stored as hashes |
| A mistake deletes data | 30-day recycle bin, writes that can be undone, backups read back before the old one is removed |

### Known limits

- The container that reads Docker metrics would give control of the server to whoever takes it over. It has no network and is off by default.
- Images and packages are not pinned. This favours security fixes and relies on the tests to catch a breakage.
- Nothing is encrypted at rest: the server's disk has to be. A backup archive contains the `.env` file and the vault.
- The application can read the credentials of the services it connects to.
- Inline styles and remote `https:` images are still allowed.
- The very first visitor chooses the password, so this must be done right after the first start.
- Coros has no read-only authorisation. The hub restricts itself to a closed list of read tools, but a stolen token could do more.
- There has been no external audit.

The full version, in French, is in [docs/SECURITE.md](docs/SECURITE.md).

## What it does

| Area | Content |
| --- | --- |
| Health and sport | Smartwatches of any brand (sleep, recovery, activity), analysis of `.fit`, `.gpx` and `.tcx` workouts (pace, power, zones, load, records), how each session felt, training load guard, goals |
| Food | Fridge and expiry dates, recipes, macros, calorie target based on training load, weekly menu, shopping list |
| Calendar | Several calendars, ICS subscriptions, overlaps, reminders |
| Finances | Statements from almost any bank (CSV, Excel, CAMT, MT940, OFX, QIF) imported without duplicates, computed balance, budgets, subscriptions, net worth |
| Notes, documents, books, photos | Obsidian-compatible vault, automatic filing of PDFs, EPUB reader, gallery and map |
| Home network | Devices present, alert on an unknown device, services and disks, on a wall tablet |
| "Navi" assistant | Local model (Ollama) or an online one of your choice, writes that can be undone, every figure computed by the code |

Every deletion goes through a 30-day recycle bin, and a test reads the code to check it.

<p>
  <img src="docs/captures/seance.png" width="49%" alt="Details of a bike ride: speed, power, heart rate, altitude">
  <img src="docs/captures/bilan.png" width="49%" alt="Monthly review: sleep and training compared with the previous month">
  <img src="docs/captures/finance.png" width="49%" alt="Monthly finances by category">
  <img src="docs/captures/acces.png" width="49%" alt="Connected devices and sign-in approval">
</p>

![The hub on a phone: home, food and workouts](docs/captures/telephone.png)

## Watches, sport apps, banks and email

| | Supported |
| --- | --- |
| Watches | Polar, Garmin and Coros through their official interfaces. Apple Health export. Any other watch with a CSV or JSON file, one line per day |
| Sport apps | Any app or device that exports `.fit`, `.gpx` or `.tcx`. Automatic connector for Wahoo |
| Banks | CAMT.052/053/054, MT940, OFX, QFX, QIF, CSV and XLSX statements. The hub never connects to a bank and never asks for a banking password |
| Email | Any IMAP mailbox, plus Outlook. Read only |
| Home network and storage | Freebox router and TrueNAS storage only, both optional |

**What has not been tried:** in this version, connectors and file formats are checked by automated tests, against fake services and sample files. They have not been tried with real Garmin or Coros accounts, nor with a real statement from every bank.

## Try it

You need Linux, Docker with Compose, and about 2 GB of free memory.

```sh
cp .env.example .env
chmod 600 .env
```

In `.env`, set `HUB_IP` (the server's address) and `POSTGRES_PASSWORD` (create one with `openssl rand -hex 24`), then:

```sh
docker compose up -d --build
docker compose exec app python donnees_exemple.py
```

Open `https://SERVER_ADDRESS/` and choose the password. The second command is optional: it fills an empty hub with made-up data, and refuses to touch a hub that already contains something.

The browser warns about an unknown certificate until Caddy's root certificate is installed on your devices. The full guide, in French, covers this along with names, connected services, backups and restore: [docs/INSTALLATION.md](docs/INSTALLATION.md).

## Tests

```sh
outils/tests-hub.sh
```

The tests run in separate containers, with an empty in-memory database and a network with no way out. They read neither the real database nor the `.env` file.

## Technology

Python and FastAPI, PostgreSQL 16, psycopg 3, JavaScript with no framework and no build step, Caddy, Vaultwarden, Docker Compose.

A few choices:

- **Simple modules rather than layers.** One area, one Python file, one JavaScript file, hand-written SQL.
- **A schema that moves forward in steps.** Each change is a new numbered migration, and a test keeps a fingerprint of every published one.
- **The code computes, the model talks.** Totals, load and plans are computed in Python, and the assistant receives them ready-made.
- **A failure does not spread.** Every outside service is optional. If one does not answer, its card says so and the rest of the page works.

"Lot N" comments in the code date the development steps: the hub was built in small numbered deliveries, each tested before the next.

## Written with the help of an AI

The code, the tests and the documentation were written with Claude, Anthropic's AI. The requirements, the choices (what leaves the machine, what stays isolated, what is refused), the deployment and the daily use are mine.

## What is not in this repository

- **The Android apps.** They add notifications, fingerprint approval and message reading. The hub works without them, but those features stay off.
- **The server administration tool** (deployment, updates, restarts). It has root rights, so it lives outside the hub.

This is a personal project, made for a single user. The interface, the code comments and the detailed documentation are in French. It is published as an example, with no promise of support.

## Licence

[MIT](LICENSE). Bundled libraries and fonts keep their own licences: [LICENCES-TIERS.md](LICENCES-TIERS.md).

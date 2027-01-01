# Montres, sport, banques et mails

Le hub ne dépend d'aucune marque. Chaque domaine a une entrée commune, et des connecteurs facultatifs par-dessus.

**À savoir avant de s'y fier :** dans cette version, les connecteurs et les formats de fichiers ont été vérifiés par des tests automatiques, avec de faux services et des fichiers d'exemple. Ils n'ont pas été essayés avec de vrais comptes Garmin ou Coros, ni avec un vrai fichier de chaque banque.

## Montres connectées

| Montre | Comment | Ce qui arrive |
| --- | --- | --- |
| Polar | Connexion officielle (AccessLink). Identifiants d'application dans `.env` | Nuits, récupération, activité, séances |
| Garmin | Clé personnelle officielle (Garmin Personal API), `GARMIN_CLE_API` dans `.env` | Nuits, récupération, activité, séances. Pas le détail minute par minute des phases de sommeil |
| Coros | Connexion au serveur MCP officiel, rien à mettre dans `.env` sauf la région (`COROS_REGION`) | Nuits, variabilité cardiaque, pas, séances, dans les limites fixées par Coros (une lecture par heure au plus) |
| Apple Watch, et toute montre qui écrit dans Apple Santé | Importer l'export d'Apple Santé (`export.zip`) | Nuits, fréquence cardiaque, respiration, pas, calories, séances |
| Toutes les autres | Importer un tableau CSV ou JSON, une ligne par jour, ou l'envoyer par script à `POST /api/montre/jours` | Les colonnes présentes dans le fichier |

Une seule montre est reliée à la fois. Les données déjà reçues restent quand on en change.

Le serveur de Coros est prévu pour des assistants, pas pour des tableaux de bord : son format peut changer sans prévenir. Son autorisation donne aussi accès à des outils d'écriture : le hub n'appelle que les outils de lecture d'une liste fermée.

Colonnes du tableau : `date` est obligatoire, les autres sont facultatives. Les noms anglais courants (`sleep_score`, `hrv`, `steps`…) sont compris aussi.

```csv
date,coucher,lever,score,profond_min,leger_min,paradoxal_min,eveil_min,fc,vfc,respiration,pas,kcal_total
2026-12-30,23:10,07:05,82,95,240,110,20,49,68,13.8,9200,2540
```

## Applications de sport

Toute application ou montre qui sait exporter une séance convient : déposer le fichier `.fit`, `.gpx` ou `.tcx` dans la page Séances. Le `.fit` est le plus complet.

Un connecteur automatique existe pour Wahoo. Sa structure (`app/appli_sport.py`) permet d'en ajouter d'autres.

## Banques

Le hub ne se connecte à aucune banque et ne demande jamais un identifiant bancaire. On télécharge un relevé depuis le site de sa banque, puis on l'importe.

| Format | Où on le trouve |
| --- | --- |
| CAMT.052, .053, .054 (XML) | Norme ISO 20022, courante en Suisse et en Europe |
| MT940 | Ancienne norme SWIFT, encore proposée par beaucoup de banques |
| OFX, QFX, QIF | Logiciels de comptabilité, banques françaises et américaines |
| CSV | Presque partout. Séparateur, encodage et colonnes sont reconnus en français, anglais, allemand, italien et espagnol, et se corrigent à l'écran |
| XLSX | Classeurs Excel |

Un relevé importé deux fois ne crée pas de doublon. Un relevé en PDF n'est pas lu.

## Mails

| Messagerie | Comment |
| --- | --- |
| Toute messagerie qui parle IMAP | `sudo outils/mails-autoriser.sh`, avec un mot de passe d'application et l'adresse du serveur IMAP |
| Gmail | Le même script. Les onglets Promotions et Réseaux sociaux sont aussi reconnus |
| Outlook, Hotmail | Depuis la page Mails, par la connexion de Microsoft |

La lecture est en lecture seule : rien n'est envoyé, déplacé ni marqué comme lu.

Pour afficher un expéditeur comme « vérifié », le hub se fie au contrôle fait par la messagerie. En dehors de Gmail et d'Outlook, il faut lui donner le nom que la messagerie écrit au début de ses en-têtes `Authentication-Results` (`MAIL_1_CONTROLE`). Sans ce nom, aucun expéditeur n'est dit vérifié : c'est voulu, car un expéditeur malveillant peut inventer cet en-tête.

## Réseau et stockage de la maison

Ces deux connecteurs restent liés à un produit, et le hub fonctionne sans eux : la liste des appareils présents vient d'une Freebox, l'état des disques d'un serveur TrueNAS. Une autre box ou un autre serveur demanderait un nouveau module.

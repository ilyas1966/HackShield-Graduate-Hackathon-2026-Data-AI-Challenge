# VeriClaim Hackathon

**[Download the final technical report (PDF, 16 pages)](https://raw.githubusercontent.com/ilyas1966/HackShield-Graduate-Hackathon-2026-Data-AI-Challenge/e55dcd8611651ab5ad5a0393f937be2485fc92dc/report/VeriClaim-Technical-Report.pdf)**

VeriClaim est un prototype de tri et d'arbitrage de sinistres d'assurance. La CLI traite un dossier automobile et produit une décision traçable, un score de risque et, si nécessaire, une demande de revue humaine.

## Local claims review desk

The judge-facing branch is `BRANCH_Ar-Pharazôn`. Its verified application release is [`cf84e2c`](https://github.com/ilyas1966/HackShield-Graduate-Hackathon-2026-Data-AI-Challenge/commit/cf84e2cb3605f62de8c6b93b9b5fd76c6842cc96). From a fresh GitHub clone of that commit, all 102 Python tests and both browser tests passed. R65 reproduced the archived decision with network access blocked and both API keys unset. The [submission guide](SUBMISSION.md) includes the four-case comparison and offline replay instructions.

From the repository root, use Python 3.11 or newer for the complete application. Install Poppler and English Tesseract for native and scanned PDF processing. Use Node 22.12 or newer for the frontend.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

In a second terminal, from the same repository root:

```sh
cd frontend
npm ci
npm run dev -- --host 127.0.0.1 --port 5173
```

Open [the local review desk](http://127.0.0.1:5173). Select CLM-SYN-001, run analysis, inspect the estimate and policy citations, then preview and download the decision letter. Open R65 for the archived, source-free contextual replay. The desk can also accept a new synthetic dossier. Model files are optional. Keep this single-user application on loopback. [API, model setup, evaluation and limitations](evaluation/sprint/README.md) · [Implemented architecture](ARCHITECTURE.md#development-branch-implementation)

## Exécuter les quatre dossiers en local

Depuis la racine du dépôt, avec Python 3.10 ou ultérieur, installer les dépendances de validation et de lecture des images. Le traitement des dossiers fonctionne ensuite hors ligne.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m vericlaim run CLM-SYN-001 --save-store /tmp/vericlaim-001.json
python -m vericlaim run CLM-SYN-002
python -m vericlaim run CLM-SYN-003
python -m vericlaim run CLM-SYN-004
python -m vericlaim replay /tmp/vericlaim-001.json
python -m unittest discover -s tests -v
```

Pour traiter le dossier autonome fourni par les organisateurs et rejouer la décision hors ligne :

```sh
python -m vericlaim run CLM-DEMO-001 --dataset data/sample-claim --save-store /tmp/vericlaim-demo-001.json
python -m vericlaim replay /tmp/vericlaim-demo-001.json
```

Le dossier indique une franchise de 300 € mais ne fournit ni période de validité ni texte des clauses. La décision demande une revue humaine et conserve le devis et les pièces visuelles.

Chaque commande de traitement écrit une décision JSON sur la sortie standard. Une erreur de validation produit une erreur JSON sur la sortie d'erreur et un code de sortie non nul. Une demande de revue humaine est un résultat valide. L'option `--dataset CHEMIN` de la commande `run` permet d'utiliser une copie du dossier `data/synthetic-dataset` en conservant ses liens relatifs vers les pièces.

| Dossier synthétique | Décision attendue | Justification |
| --- | --- | --- |
| `CLM-SYN-001` | `covered` / `automatic`, 1 550 € | Le devis de 1 850 € corrobore la déclaration. La police prévoit une franchise de 300 €. Clauses C-01 et C-05. |
| `CLM-SYN-002` | `undetermined` / `human_review` | Le formulaire déclare 4 200 € et le devis manque. Le risque reste indéterminé. Clause C-03. |
| `CLM-SYN-003` | `undetermined` / `fraud_review`, risque élevé | Le formulaire déclare 9 800 €, le devis indique 1 850 € et sa date précède le sinistre de sept jours. Un spécialiste examine ces deux incohérences. Clauses C-01 et C-04. |
| `CLM-SYN-004` | `not_covered` / `automatic`, risque faible | La déclaration décrit une panne moteur sans collision. La police couvre la responsabilité civile et la clause C-02 exclut cette panne de la garantie collision. |

Pour le dossier 001, le raisonneur retrouve la règle de franchise dans le texte de la police. Cette clause porte ici l’identifiant C-05. Une exonération ou une disposition concurrente exige une revue humaine. L’arbitre vérifie le résultat à partir des seules preuves conservées.

Le coordinateur extrait les faits du formulaire, du devis et des images, puis associe les clauses à la police. Dans un store de version 2, `attachment_manifest` identifie les pièces, `stage_outcomes` décrit les échecs récupérables, et `fraud`, `consistency` et `contract_finding` conservent les résultats utilisés pour décider. Chaque preuve indique son origine. L'arbitre reçoit uniquement l'EvidenceStore validé. La commande `replay` permet de reproduire la décision à partir de ce fichier.

Pour une collision, chaque écart vaut 0,5 point dans ce prototype. Un montant différent de celui du devis ou un devis antérieur au sinistre déclenche une revue humaine. Les deux écarts réunis portent le score à 1 et déclenchent une revue spécialisée au titre de C-04. La couverture reste indéterminée pendant l'examen. Un score de 0 indique qu'aucun de ces deux signaux n'a été observé. Pour une collision sans devis exploitable, le risque reste inconnu.

Toute décision automatique exige une confiance d'au moins 0,8 pour chaque preuve et clause citée. Pour le refus du dossier 004, les éléments déterminants sont le type et les circonstances du sinistre, les garanties de la police et la clause C-02.

### Devis texte, PDF natifs et documents scannés

Le traitement des PDF et les tests associés utilisent localement Poppler (`pdfinfo`, `pdftotext`, `pdfimages`, `pdftoppm`) et Tesseract avec son modèle anglais. Sur macOS, exécuter `brew install poppler tesseract`. Sur Debian ou Ubuntu, installer `poppler-utils`, `tesseract-ocr` et `tesseract-ocr-eng`. Le traitement des dossiers texte et le rejeu des preuves restent disponibles indépendamment de ces outils.

Le manifeste `attachment_manifest` conserve le type déclaré, le format détecté, le rôle et le résultat de classification de chaque pièce. Les devis encodés en UTF-8 ont le type de preuve `text`. Les PDF ont le type `pdf`. Les valeurs du devis citent leur ligne source ou leur page PDF (numérotation à partir de 1), leur méthode d’extraction et un extrait. L’extracteur accepte les totaux en euros et les dates ISO précédés de libellés français ou anglais pris en charge, tels que « Montant total TTC » et « Estimate date ». Il distingue les pages avec texte natif des pages qui nécessitent un rendu et une reconnaissance optique. Une même page contenant à la fois des champs de devis natifs et une image est soumise à une revue afin de vérifier les montants éventuellement présents dans l’image. La lecture des tableaux complexes et de l’écriture manuscrite reste hors du périmètre vérifié. Un PDF chiffré, une extraction incertaine, un total concurrent ou un outil nécessaire indisponible déclenchent une revue avec les preuves déjà collectées.

## Vérifier les dommages illustrés

Avec `--save-store`, les entrées dont le `source_type` vaut `image` indiquent la pièce, la vue reconnue et la présence ou l'absence d'un marquage de dommage. La comparaison porte sur les affirmations explicites du formulaire et la même vue du véhicule. Un désaccord entraîne une revue humaine et cite la pièce concernée. Le score de fraude utilise les deux signaux documentaires décrits ci-dessus.

Le détecteur analyse les pixels des schémas SVG fournis et de leurs exports PNG. Il repère les roues ou les feux pour identifier la vue, puis cherche le marquage rouge dans la silhouette. Une image illisible ou une vue non reconnue produit une observation `unknown` dans l'EvidenceStore. Pour les photos JPEG, PNG et WebP, le modèle local propose des zones de dommage à inspecter. La commande `python -m vericlaim photo chemin/voiture.jpg` affiche les coordonnées normalisées dans l’image orientée, le score de chaque zone et l’empreinte du fichier. Une liste vide signifie que le dommage reste indéterminé. Le détecteur v2 est utilisé par défaut. Pour reproduire la version précédente, ajouter `--model v1` à la commande `photo`. Ces propositions servent à la revue humaine. [Évaluation sur VehiDE](evaluation/vehide/README.md)

La commande suivante reproduit le traitement du même dossier avec le formulaire et le devis seuls. Le protocole compare les deux modes sur 16 dossiers synthétiques réservés à l'évaluation. [Protocole et résultats](evaluation/image_damage/README.md)

```sh
python -m vericlaim run CLM-SYN-001 --no-images
python evaluation/image_damage/evaluate.py
```

## Demarrage rapide

1. Lire [BRIEF.md](BRIEF.md), puis choisir un niveau d'ambition.
2. Prendre connaissance du contrat [contracts/evidence-store.schema.json](contracts/evidence-store.schema.json).
3. Executer la chaine sur [data/sample-claim](data/sample-claim/).
4. Mesurer le resultat avec [EVALUATION.md](EVALUATION.md).
5. Pour noter les equipes, suivre [EVALUATOR_GUIDE.md](EVALUATOR_GUIDE.md).
6. Completer [SUBMISSION.md](SUBMISSION.md) avant la soutenance.
7. Pour le workflow des branches et les acces directs, suivre [COLLABORATION.md](COLLABORATION.md).
8. Pour les resultats et metriques a fournir, suivre [RESULTS_EXPECTATIONS.md](RESULTS_EXPECTATIONS.md).

## Travail demande aux equipes

Construire un prototype qui transforme un dossier de sinistre automobile en decision exploitable et verifiable.

Le prototype doit au minimum :

- recevoir et valider un dossier de sinistre ;
- analyser au moins deux modalites, par exemple formulaire + image ou formulaire + document ;
- produire des conclusions structurees dans l'EvidenceStore ;
- rechercher les clauses pertinentes du contrat et citer les preuves utilisees ;
- calculer un score de risque de fraude avec des signaux explicables ;
- prendre une decision ou orienter le dossier vers une revue humaine ;
- gerer au moins un fichier manquant, une information contradictoire ou une sortie invalide ;
- fournir une demonstration, des tests et des mesures ;
- documenter les choix techniques, les limites, la latence et le cout estime.

Les equipes peuvent choisir le niveau de base, intermediaire ou avance decrit dans [BRIEF.md](BRIEF.md). Elles doivent privilegier une chaine complete et mesuree plutot qu'une couverture superficielle de toutes les modalites.

## Dataset principal recommande

Le projet recommande **VehiDE** pour l'analyse des dommages automobiles. Il contient environ 13 945 photos haute resolution et plus de 32 000 instances annotees. La page du dataset indique une licence Apache 2.0. Les instructions de telechargement reproductibles sont dans [data/vehide/README.md](data/vehide/README.md).

Les images ne sont pas incluses dans GitHub en raison de leur taille ; chaque equipe les telecharge localement.

Le pack de cas synthetiques inclut aussi des declarations, polices, clauses de contrat et resultats attendus pour tester le flux complet : [data/synthetic-dataset/README.md](data/synthetic-dataset/README.md).



## Principes non negociables

- Les donnees de demonstration sont synthetiques : ne jamais deposer de donnees personnelles reelles.
- L'arbitre ne lit que l'EvidenceStore, jamais les pieces brutes.
- Toute affirmation de decision doit citer un `evidence_id` existant.
- Une sortie invalide doit etre rejetee explicitement et rester observable.
- Les secrets restent dans un fichier `.env` local et ne sont jamais commites.

## Structure

```text
BRIEF.md                 Sujet et objectifs
ARCHITECTURE.md          Architecture cible et flux de demo
DATASETS.md              Donnees autorisees et regles de confidentialite
EVALUATION.md            Mesures et grille de notation
SUBMISSION.md            Checklist de rendu des equipes
EVALUATOR_GUIDE.md       Procedure de notation commune
contracts/               Contrats JSON de l'interface entre agents
data/sample-claim/       Dossier synthetique de demonstration
data/synthetic-dataset/  Cas, polices et contrat synthetiques
data/vehide/             Instructions pour le dataset image principal
```

## Services optionnels

Une implementation locale est acceptable. Les services suivants sont facultatifs : un fournisseur LLM, Supabase pour la persistance et Langfuse pour la tracabilite. Les equipes doivent documenter leurs choix et les limites de leur prototype.

## Licence des donnees

Chaque equipe doit verifier la licence des jeux de donnees externes utilises et l'indiquer dans sa presentation. Le dossier `data/sample-claim` est synthetique et fourni uniquement pour la demonstration.

## Démo de vérification directe d’une déclaration sur photo

La commande suivante rejoue la réponse Gemini du pilote P02 à la déclaration « One of the rear lamp covers is broken. ». Les six dossiers de démonstration associent les déclarations du pilote à une police synthétique. Les clichés P01 et P02 doivent être présents dans `data/raw/vehide/validation/validation/`. Les réponses enregistrées permettent une démonstration hors ligne.

```sh
.venv/bin/python -m vericlaim run DEMO-C13 --dataset data/vlm-demo \
  --photo-records data/vlm-demo/direct-responses.json --save-store /tmp/vericlaim-photo.json
.venv/bin/python -m vericlaim replay /tmp/vericlaim-photo.json
```

Dans `photo_assessments`, chaque verdict possède une justification, la déclaration exacte du champ `incident.description`, sa référence JSON, l’identifiant de la preuve photo, le SHA-256 du fichier, le mode d’exécution et la version renvoyée par Gemini. La liste est distincte des observations visuelles réutilisables. Pour les collisions, l’auditeur vérifie les déclarations explicites sur l’état visible d’une pièce extérieure. Une contradiction portant sur un élément matériel entraîne une revue humaine si un réviseur a confirmé l’observation. Le score de fraude reste calculé à partir de ses signaux indépendants. Une vue insuffisante ou un résultat sans confirmation laisse le point à vérifier si la décision en dépend. Le jugement humain dans `grounding_review` identifie son auteur et sa source. Son empreinte lie la déclaration, la photo, la version du modèle, le verdict et sa raison. Le dossier cite séparément la photo et son évaluation. Le mode enregistré exige une correspondance exacte entre la déclaration et l’empreinte de la photo.

Pour vérifier un nouveau dossier en ligne, définir `GEMINI_API_KEY` et utiliser `--verify-photos` à la place de `--photo-records ...`. Cette option envoie la description et chaque photo du dossier à Gemini, avec un appel par photo. Utiliser uniquement des pièces autorisées pour cet envoi. Si Gemini est indisponible ou renvoie une réponse invalide, le traitement conserve les preuves et poursuit les autres pièces. Chaque entrée de `photo_verification_failures` consigne l’état `extraction_failed`, le motif, le modèle demandé, la déclaration et la référence à la photo. La couverture passe en revue humaine. Les dossiers présentant déjà des signaux suffisants de fraude restent orientés vers la revue spécialisée.

Pour reproduire cette panne hors ligne avec le cliché P02 installé localement, masquer la clé pour cette commande. Le fichier enregistré permet de rejouer le même résultat.

```sh
env -u GEMINI_API_KEY .venv/bin/python -m vericlaim run DEMO-C13 --dataset data/vlm-demo --verify-photos --save-store /tmp/vericlaim-photo-failure.json
.venv/bin/python -m vericlaim replay /tmp/vericlaim-photo-failure.json
```

### Clauses et champ d’application du contrat

La police peut fournir `contract_ref`, un chemin relatif au dossier, par exemple `"contract_ref": "wordings/motor-2029.md"`. À défaut de référence explicite, le moteur exige un seul document contractuel identifiable parmi les pièces et le répertoire `contracts/`. Le prototype lit des clauses Markdown telles que `## Clause MOTOR.14 - Collision damage`. Chaque clause conserve son identifiant d’origine, ses lignes source et l’empreinte SHA-256 du document. Les identifiants et le nom du fichier peuvent changer sans modifier l’interprétation.

Pour chaque question de couverture, exclusion, preuve, revue fraude ou franchise, le moteur recherche les clauses candidates puis vérifie si la formulation et le titre permettent d’appliquer une règle prise en charge. Le vocabulaire d’interprétation automatique couvre un ensemble limité de règles automobiles en anglais. Un avenant contradictoire, une restriction non comprise ou une clause nécessaire absente bloque la décision automatique. La justification `contract_finding` et ses citations sont enregistrées puis recalculées au replay sans relire le contrat.

### Vérification locale d’un remboursement antérieur

L’option `run --authorized-payment-record /chemin/export.json` accepte une seule écriture transmise explicitement par un opérateur autorisé pour le dossier en cours. Le prototype suppose que l’opérateur a obtenu l’export auprès du registre approprié. Il ne consulte aucun système externe. Le fichier JSON comporte exactement les champs suivants.

```json
{"for_claim_id":"DOSSIER-12","prior_claim_id":"OLD-51","repair_ref":"JOB-82","vehicle_plate":"AB123","payment_id":"PAY-77","status":"settled","amount_eur":1850}
```

Une mention explicite en anglais dans le devis (par exemple « This repair was already reimbursed under claim OLD-51. ») demande une vérification humaine. Pour une revue spécialisée, il faut une écriture réglée correspondant à la référence antérieure, au montant du devis, à la ligne « Repair reference: JOB-82 » et à la plaque déclarée par le demandeur et l’atelier. Les statuts possibles sont `settled`, `pending` et `reversed`. Une absence de correspondance sur cette écriture laisse le remboursement signalé à vérifier. Le rejeu utilise exclusivement les preuves enregistrées.

### Revue contextuelle interrompue

Avec `context-review --gemini --save-store`, une indisponibilité de Gemini, une sortie mal formée ou une citation invalide produit un store de revue. Le champ `context_failure` contient le motif, le modèle demandé, la version du prompt et l’empreinte du paquet de preuves. La décision est transmise en revue humaine sans montant accordé. Une revue fraude déjà justifiée conserve sa priorité. La commande `replay` reproduit ce résultat hors ligne. Pour réessayer, utiliser le store B original comme entrée.

### Renvois dans le contrat

Le moteur recherche les clauses pertinentes dans le contrat lié à la police et suit les renvois explicites de type `Article`, `Clause` ou `Section` avec un identifiant. Il retrouve aussi un avenant qui mentionne la clause applicable. Les clauses liées sont citées avec leurs identifiants, résolus vers les lignes du document dans l’EvidenceStore. Un renvoi supplémentaire à interpréter entraîne une revue humaine. Les tests couvrent un avenant indirect, une exception avec négation, une variante lexicale et un contrat ordinaire. Ce périmètre reste limité aux contrats structurés pris en charge.

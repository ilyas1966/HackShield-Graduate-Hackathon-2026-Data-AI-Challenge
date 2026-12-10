# Checklist de rendu

## A remettre

- [ ] depot lisible avec instructions d'installation ;
- [ ] prototype executable sur au moins un dossier complet ;
- [ ] schema ou contrat de l'EvidenceStore ;
- [ ] au moins une decision avec citations verifiables ;
- [ ] score de fraude et explication des signaux ;
- [ ] cas d'erreur ou de revue humaine ;
- [ ] evaluation avec protocole et chiffres ;
- [ ] limites, cout, latence et risques ;
- [ ] presentation de 5 a 8 minutes ;
- [ ] aucune donnee personnelle ni secret dans le depot.

## Format de demonstration

1. Presenter le dossier entrant.
2. Montrer les sorties des specialistes.
3. Montrer l'EvidenceStore et les identifiants de preuves.
4. Afficher la decision, les citations et le score de fraude.
5. Executer un cas degrade et expliquer le comportement attendu.

## Questions de soutenance

- Quelle partie est deterministe et quelle partie est probabiliste ?
- Comment empechez-vous l'arbitre d'utiliser une piece brute ?
- Comment detectez-vous une citation inventee ?
- Quels cas doivent obligatoirement etre transmis a un humain ?
- Qu'avez-vous mesure, et quelles erreurs restent non mesurees ?

## Démonstration hors ligne avec C (6 minutes)

| Temps | À montrer au jury |
| --- | --- |
| 0–1 min | Traiter CLM-SYN-001. Retrouver les 1 550 € éligibles dans le devis de 1 850 €, la franchise de 300 € et les clauses C-01 et C-05. |
| 1–4 min | Rejouer R65 avec B puis C. Suivre les deux citations de la question jusqu’à la déclaration et à la note de l’atelier. |
| 4–5 min | Traiter CLM-SYN-002. Le devis absent entraîne une revue humaine. Sur R65, le devis existe mais concerne un autre véhicule. |
| 5–6 min | Présenter les quatre routages ci-dessous, les deux corrections et le temps de traitement. |

### Rejouer R65 et suivre les citations

Depuis la racine du dépôt, après l’[installation locale](README.md), exécuter ces commandes. Les deux rejouements utilisent les stores sauvegardés. Les pièces brutes, les photos et la clé Gemini ne sont pas nécessaires.

```sh
runs=evaluation/routing/paired-02/runs
env -u GEMINI_API_KEY .venv/bin/python -m vericlaim replay "$runs/R65-B-store.json"
env -u GEMINI_API_KEY .venv/bin/python -m vericlaim replay "$runs/R65-C-store.json"
```

1. **Décision de B.** Le montant déclaré correspond au devis de 1 340 €. Après la franchise de 160 €, B affiche 1 180 € éligibles et la route `automatic`. [Décision B](evaluation/routing/paired-02/runs/R65-B.json)
2. **Question de C.** Dans la sortie de C, ouvrir `context_review.findings[0]`. Gemini demande le devis ou le rapport d’inspection du véhicule du demandeur. Ses deux citations désignent des entrées du tableau `evidences` du store. [Store C](evaluation/routing/paired-02/runs/R65-C-store.json)
3. **Vérification des sources.** Pour `ev-form-incident`, lire `claim.json#/incident/description` : le demandeur présente le devis comme celui de son propre véhicule. Pour `ev-repair-estimate`, lire `attributes.reported_statements`, ligne 3 de `garage.txt` : « This estimate is for a courtesy van. The customer vehicle has not yet been inspected. »
4. **Routage final.** L’arbitre vérifie l’empreinte du paquet et la présence des deux extraits dans les preuves sauvegardées. La question reste ouverte : le devis du véhicule assuré manque. Le résultat est `undetermined`, route `human_review`, score de fraude 0, sans montant accordé. Le rejeu utilise la réponse Gemini enregistrée. [Décision C](evaluation/routing/paired-02/runs/R65-C.json)

### Comparaison sur quatre dossiers synthétiques

Les routes attendues ont été figées avant toute exécution. A est la première version déterministe, B y ajoute des preuves et des comparaisons déterministes, et C soumet les preuves de B à Gemini pour formuler des questions citées. L’arbitre conserve la décision de routage. [Protocole](evaluation/routing/paired-02/protocol.md) · [Routes attendues](evaluation/routing/paired-02/expected.json)

| Dossier | Route attendue | A | B | C |
| --- | --- | --- | --- | --- |
| K47 · Hayon réparable, remplacement demandé | Revue humaine | Automatique | Automatique | Revue humaine |
| M83 · Remise en peinture corroborée | Automatique | Automatique | Automatique | Automatique |
| J29 · Montant et chronologie contradictoires | Revue fraude | Revue fraude | Revue fraude | Revue fraude |
| R65 · Devis pour un véhicule de prêt | Revue humaine | Automatique | Automatique | Revue humaine |
| **Routes conformes** | | **2/4** | **2/4** | **4/4** |

Le gain observé porte sur deux accords automatiques évités. Les trois versions ont orienté J29 vers la revue fraude. Ces quatre cas construits et étiquetés par l’équipe ne permettent pas d’estimer la précision en production. Sur les passages réussis, la latence moyenne mesurée était de 15,3 s pour C et 0,18 s pour B. Le coût estimé sur le palier gratuit était de 0 USD ; la facturation du compte n’a pas été vérifiée. La première tentative sur M83 a reçu une erreur 429. Les quatre décisions de C ont ensuite été vérifiées par rejeu hors ligne. [Résultats détaillés](evaluation/routing/paired-02/summary.json)

Les six verdicts du pilote photo et les dix-huit jugements sur leurs justifications peuvent être réévalués hors ligne. Les données distribuées et les pièces à obtenir séparément sont précisées dans le [protocole du pilote photo](evaluation/vlm/README.md#reproduce-the-six-pair-pilot-offline).

Le script de comparaison historique vérifie les empreintes du code utilisé pour l’expérience. Pour reproduire son tableau depuis cette branche, utiliser la révision figée avec les dépendances locales installées.

```sh
frozen=$(mktemp -d)
git archive 4c35e11 | tar -x -C "$frozen"
env -u GEMINI_API_KEY .venv/bin/python "$frozen/evaluation/routing/paired-02/score.py"
cmp "$frozen/evaluation/routing/paired-02/summary.json" evaluation/routing/paired-02/summary.json
```

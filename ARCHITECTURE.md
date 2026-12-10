# Architecture de reference

```text
Dossier entrant
    |
    v
Validation -> Classification -> Orchestrateur deterministe
                                |        |        |
                                v        v        v
                         Image agent  PDF agent  Form/audio agent
                                \        |        /
                                 v       v       v
                              EvidenceStore
                                  |
                 +----------------+----------------+
                 v                                 v
          Raisonneur contrat                 Agregateur fraude
                 |                                 |
                 +----------------+----------------+
                                  v
                         Auditeur de coherence
                                  |
                         Arbitre aveugle
                                  |
                    Decision ou revue humaine
                                  |
                         Lettre de sortie
```

## Regle d'architecture

Le coordinateur est du code. Il determine les etapes, les retries et les etats d'erreur. Un modele de langage ne doit pas decider dynamiquement quelles etapes de controle sont necessaires.

## Frontiere EvidenceStore

Les specialistes lisent les pieces qui correspondent a leur role et ecrivent des preuves structurees. L'arbitre recoit uniquement le contenu valide de l'EvidenceStore. Le test minimal consiste a executer l'arbitre avec les pieces brutes indisponibles.

## Etats d'erreur minimaux

- `invalid_input` : dossier incomplet ou type de fichier non supporte ;
- `low_quality` : image, audio ou document inutilisable ;
- `extraction_failed` : extraction partielle ou en echec ;
- `citation_invalid` : preuve citee absente de l'EvidenceStore ;
- `needs_human_review` : ambiguite, risque eleve ou confiance insuffisante.

## Technologies possibles

Python, Pydantic, FastAPI, pytest, Next.js et TypeScript sont recommandes mais non obligatoires. LiteLLM, Transformers, Supabase et Langfuse sont des options. Une solution sans cloud est recevable si elle est reproductible.
## Development branch implementation

The review desk is a local modular monolith. The browser collects inputs and displays the server's results. One Python process owns intake, specialist orchestration and arbitration. The official CLI and standalone replay entry points remain available.

```mermaid
flowchart TD
    Web["React / TypeScript / Tailwind"] --> API["FastAPI routes + Pydantic"]
    API --> Service["ClaimService: intake, catalog, snapshots"]
    Service --> Core["build_store: validation, classification, extraction"]
    CLI["vericlaim run"] --> Core
    Core --> Base["Form, policy, PDF/OCR, estimate, image, fraud and consistency evidence"]
    Base --> Enrich["enrich_store: deterministic specialist order"]
    Enrich --> Contract["Bound clause inventory → BM25 + linked clauses → optional local contract question"]
    Enrich --> Audio["WAV → timestamped speech → comparison to a cited written statement"]
    Enrich --> Vision["Exact claim or estimate statement × image → reviewed recording, diagram or local VLM"]
    Contract --> Store["Persisted EvidenceStore"]
    Audio --> Store
    Vision --> Store
    Base --> Store
    Archived["Archived Arm C store / CLI replay"] --> Arbiter
    Store --> Arbiter["decide: validate, recompute, apply review requirements, verify citations"]
    Arbiter --> Result["Coverage, route, eligible amount, evidence and review reasons"]
    Result --> Web
    Result --> Letter["Deterministic letter → text download / browser print"]
```

| Responsibility | Implementation and boundary |
| --- | --- |
| Intake and application | `backend/app/main.py` declares routes. `schemas.py` defines HTTP contracts. `services/claims.py` validates bounded uploads, creates isolated dossier directories, coordinates the core and atomically saves JSON. Operator configuration controls storage, origins and model paths. |
| Document evidence | `vericlaim/extract.py`, `documents.py`, `pdf_pages.py` and `contracts.py` load the dossier, classify attachments and bind estimate fields and policy clauses to source locations. PDF evidence records native or OCR extraction. Policy PDFs carry first/last page and methods for the clause span. |
| Contract review | `contract_retrieval.py` ranks structure-aware spans inside one bound policy. `contract_rag.py` verifies the packet and structured question. `contract_local.py` invokes an optional local GGUF model. An unresolved condition or provider error can withhold automatic processing. The established contract reasoner owns the actual coverage calculation. |
| Audio and image review | `audio_agent.py` derives timestamped speech evidence and compares explicit component conditions. `vision_agent.py` compares material form and workshop statements to individual images. `vision_model.py` validates local model answers. New model observations are unreviewed. The local bounding-box detector remains advisory. |
| Fraud, consistency and arbitration | Existing fraud aggregation, consistency and historical contextual review feed `decision.py`. `specialists.py` validates each enabled specialist against the store, preserves a specialist-fraud route and can withhold payment for ordinary review. It adds no fraud points. The arbiter has no access to a raw dossier, recognizer, model file or remote service. |
| Persistence and presentation | `storage.py` atomically replaces complete snapshots. Repeat analysis reuses an existing snapshot. `services/letters.py` runs blind arbitration before producing the letter and resolves cited policy IDs. The frontend reads analysis, evidence and letter endpoints. |

An EvidenceStore is a trusted local snapshot with internal consistency checks. A party with write access to the complete snapshot can replace evidence and recompute hashes. The desk has no signing authority, authentication, multi-user queue or human approval endpoint. Model provenance, replay and observed limitations are recorded in the [development evaluation](evaluation/sprint/README.md).

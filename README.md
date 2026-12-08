# Funding Workflow Automation

Automatisation du traitement des demandes de financement : soumission, OCR, extraction, contrôle des pièces, routage, décision (automatique ou humaine) et journal d'audit chaîné.

> **État : semaine 2 (socle technique).** Le monorepo contient les contrats de données, les fixtures, l'infrastructure Docker (FastAPI, PostgreSQL + pgvector, Redis, Celery), les migrations Alembic et la table d'audit append-only. Le modèle LLM sera en cloud (fournisseur à choisir). Aucune logique métier n'est encore implémentée.

## Démarrage rapide

### Tests unitaires (sans Docker)

Prérequis : **Python 3.11 ou plus** (voir `requires-python` dans `pyproject.toml`). Sur macOS, le `python3` du système est souvent en 3.9 : utiliser par exemple `python3.11` installé via Homebrew.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pytest
python tools/gen_fixtures.py --check
```

`requirements-dev.txt` inclut `requirements.txt` : les tests d'import de l'infrastructure ont besoin des dépendances d'exécution (SQLAlchemy, pgvector, FastAPI, Celery).

### Infrastructure complète (Docker)

```bash
docker compose up --build
```

Services lancés :
- **API** : http://localhost:8000 (FastAPI, healthcheck sur `/health`)
- **PostgreSQL** : localhost:5432 (avec pgvector)
- **Redis** : localhost:6379
- **Worker Celery** : traitement asynchrone (OCR, extraction)

### Migrations

```bash
# Depuis le conteneur api ou en local avec DATABASE_URL_SYNC configuré
alembic upgrade head
```

## Box 1 : identité, échanges client et formulaire

La Box 1 traite un programme de subvention **fictif**, sur données synthétiques uniquement. Voir [docs/box1.md](docs/box1.md).

```bash
python tools/download_face_models.py                   # une fois, pour le mode réel
python tools/run_box1_demo.py                          # démo locale sur http://localhost:8010
python tools/eval_box1.py --out docs/box1-evaluation.json
```

## Box 2 : agent Intake

Lecture du bilan et du devis, relances et routage R1 à R9 sur le dossier transmis par la Box 1. Voir [docs/box2.md](docs/box2.md).

## Agent Analyse

Ratios et score calculés en code, note de synthèse rédigée par un LLM local (Ollama, `mistral:latest` par défaut), puis décision du comité. Voir [docs/analysis.md](docs/analysis.md).

## Agent Conformité

Après l'analyse : KYC du dirigeant, bénéficiaires effectifs, criblage sanctions (exact et approché) et politique interne fictive (règles en code, articles retrouvés par RAG). Toute alerte, même faible, gèle le dossier jusqu'à la décision d'un réviseur conformité. Voir [docs/compliance.md](docs/compliance.md).

## Startup fictive FOC

Dossier de référence complet et prérempli pour tout le projet : [fixtures/startups/README-FOC.md](fixtures/startups/README-FOC.md). Dans la démo : menu « Startup de référence ».

Exemple secondaire : la startup fictive FICT-ENT-001 ([fixtures/startups/FICT-ENT-001.json](fixtures/startups/FICT-ENT-001.json)), un dossier simple (R9) et sa variante sensible (devis à plus de 30 % du chiffre d'affaires, R7), testés dans `tests/test_startups.py`. La référence commune reste FOC.

## Tests

`pytest` est configuré dans `pyproject.toml`, avec `packages/` ajouté au chemin d'import. Les tests vérifient :
- `tests/test_models_serialization.py` : sérialisation JSON aller-retour et invariants des modèles Pydantic ;
- `tests/test_fixtures.py` : chargement, marquage fictif, routage et bornes des fixtures ;
- `tests/test_audit_chain_vectors.py` : les deux vecteurs SHA-256 de `docs/audit-chain.md` ;
- `tests/test_audit_hash.py` : `compute_audit_hash` reproduit exactement les vecteurs de référence ;
- `tests/test_infra_imports.py` : import des modules DB, API et config sans erreur.

## Où trouver quoi

| Chemin | Contenu |
|---|---|
| [docs/](docs/) | Cadrage : glossaire, périmètre, routage, contrats de données, chaîne d'audit, questions ouvertes |
| [packages/core/models.py](packages/core/models.py) | Modèles Pydantic v2 et paramètres de cadrage |
| [packages/db/](packages/db/) | Couche base de données : modèles SQLAlchemy, engine async, calcul de hash d'audit |
| [packages/api/](packages/api/) | Application FastAPI (config, routeurs, healthcheck) |
| [packages/box1/](packages/box1/) | Box 1 : scan de pièce, vérification faciale, portail client, formulaire |
| [packages/box2/](packages/box2/) | Box 2 : agent Intake (extraction, routage, relances) |
| [packages/analysis/](packages/analysis/) | Agent Analyse (ratios, score, note Ollama, comité) |
| [packages/compliance/](packages/compliance/) | Agent Conformité (KYC, bénéficiaires effectifs, sanctions, politique, RAG) |
| [packages/startups/](packages/startups/) | Startup fictive FOC |
| [config/funds/](config/funds/) | Profils de fonds (subvention fictive) |
| [packages/worker/](packages/worker/) | Worker Celery (tâches OCR et extraction, stubs) |
| [alembic/](alembic/) | Migrations : schéma initial + table d'audit append-only avec triggers |
| [fixtures/dossiers/](fixtures/dossiers/) | 27 dossiers de test **fictifs** |
| [tools/](tools/) | `gen_fixtures.py` : générateur des fixtures |
| [tests/](tests/) | Tests unitaires |
| [docker-compose.yml](docker-compose.yml) | Orchestration des services |

## Règles du dépôt

- **Données fictives uniquement.** Aucune donnée réelle ni dérivée de personnes réelles (voir `fixtures/dossiers/README.md`).
- Documentation et commentaires en français, noms de code en anglais.
- Toute décision métier ambiguë va dans `docs/open-questions.md` avant d'être codée.
- Pour changer le vocabulaire, on modifie d'abord `docs/glossary.md`, puis le code et les autres documents.
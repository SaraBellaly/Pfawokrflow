# Agent Conformité

L'agent Conformité vérifie que l'organisation et les personnes qui demandent la subvention ont le droit de la recevoir, au regard de la lutte contre le blanchiment, des sanctions et des règles internes du fonds. **Toute alerte, même faible, gèle le dossier et le transmet à un humain.** Cahier des charges : agent « Conformité : KYC, AML, règles », §5 étape 4 et cas d'escalade.

```
analyzed (agent Analyse)
  → KYC du dirigeant, bénéficiaires effectifs, criblage sanctions, politique interne (code) + articles retrouvés (RAG)
  → aucune alerte          : auto_forward → compliance_cleared → comité (conditions éventuelles transmises)
  → au moins une alerte    : escalate → compliance_hold (gel) → réviseur conformité
        → lève le gel      : human_approve → compliance_cleared → comité (sans ce réviseur, art. 8)
        → rejette          : human_reject → rejected
```

Le contrôle démarre **tout seul** juste après l'analyse. L'agent ne rejette jamais et ne lève jamais un gel. Le client n'est **pas** prévenu du gel (art. 9 : pas de divulgation d'un soupçon).

## Qui est contrôlé

| Personne ou entité | Source |
|---|---|
| Organisation (raison sociale, n° de registre, identifiant fiscal) | Dossier Box 1 et formulaire |
| Représentant légal (dirigeant) | Formulaire |
| Demandeur (nom, date de naissance) | Identité vérifiée en Box 1 (pièce, visage, vivacité) |
| Chaque bénéficiaire effectif (nom, date de naissance, part) | Nouveau champ `beneficial_owners` du formulaire |

Format du champ `beneficial_owners` : `Nom Prénom, AAAA-MM-JJ, 60 %; Autre Nom, AAAA-MM-JJ, 40 %`. Le champ est **facultatif en Box 1** (la Box 1 ne bloque pas dessus) : une déclaration absente ou illisible devient une alerte de l'agent Conformité (Q21).

## Contrôles et articles de la politique

La politique fictive est un document en articles : [`fixtures/compliance/politique-conformite-fictive.md`](../fixtures/compliance/politique-conformite-fictive.md). Chaque règle est **appliquée en code** et cite son article.

| Article | Contrôle | Code(s) | Effet |
|---|---|---|---|
| Art. 2 | Criblage sanctions : identifiant identique, nom identique (alerte forte) ; nom proche ou homonyme avec une autre date de naissance (alerte faible) ; nom absent | `SANCTIONS_IDENTIFIER`, `SANCTIONS_EXACT`, `SANCTIONS_APPROXIMATE`, `SANCTIONS_NOT_SCREENED` | Alerte |
| Art. 3 | KYC du dirigeant : identité vérifiée en Box 1, et dirigeant = personne vérifiée | `KYC_UNAVAILABLE`, `KYC_REPRESENTATIVE_NOT_VERIFIED` | Alerte |
| Art. 3 | Identité validée après revue humaine en Box 1 | `KYC_REVIEWED_BY_HUMAN` | Information |
| Art. 4 | Bénéficiaires effectifs : déclarés, lisibles, total ≤ 100 % ; chacun est criblé (art. 2) | `BENEFICIAL_OWNERS_MISSING`, `_INVALID`, `_OVER_100` | Alerte |
| Art. 5 | Double financement : subvention du fonds depuis moins de 24 mois (registre fictif) | `PRIOR_FUNDING` | Alerte |
| Art. 6 | Subvention > 30 000,00 € : versement sur justificatifs de dépenses | `EXPENSE_PROOF_REQUIRED` | **Condition** pour le comité |
| Art. 7 | Moins de 12 mois d'activité : versement en deux tranches ; date absente | `YOUNG_COMPANY_TRANCHES`, `ACTIVITY_START_UNKNOWN` | Condition ; alerte si date absente |
| Art. 8 | Le réviseur qui lève le gel ne siège pas au comité du dossier | contrôlé dans `AnalysisAgent.committee_decision` | Refus |

Une **condition** ne gèle pas le dossier : elle est affichée au comité, qui la reprend dans sa décision. C'est le cas de la FOC : aucune alerte, une condition (art. 6, 42 000 €), comme dans l'exemple du cahier des charges (« une règle de garantie à respecter pour ce montant »).

## Comparaison des noms (criblage sanctions)

Contrairement à R1 et R7 (Q16 : pas de similarité approximative), le criblage accepte volontairement des faux positifs, puisqu'un humain tranche :

- normalisation commune (`core/names.py`) ; forme juridique ignorée pour une organisation ; ordre des mots ignoré ; les marqueurs `FICTIF`/`FICTIVE` sont ignorés ;
- **identique** : mêmes mots (ou mêmes lettres aux espaces près : « TransGlobex ») ;
- **proche** : score ≥ 0,85 (`difflib`), sur les mots triés, sur les lettres collées, ou mot à mot (chaque mot ≥ 0,80) quand un nom a un mot de plus (plafonné à 0,99 : jamais « identique ») ;
- une organisation n'est comparée qu'aux entrées « organisation », une personne aux entrées « personne ».

`tests/test_compliance.py` vérifie qu'aucun nom des fixtures, des startups et de 1 000 personnes synthétiques ne déclenche d'alerte.

## RAG sur la politique

Le RAG ne décide rien. Pour chaque constat, il retrouve les deux articles les plus proches de son message et les montre au réviseur (`packages/compliance/rag.py`) :

- **embeddings Ollama** (`OLLAMA_EMBED_MODEL`, par défaut `nomic-embed-text`) si le modèle est installé (`ollama pull nomic-embed-text`) ;
- sinon **recherche par mots** (TF-IDF, cosinus), sans dépendance. Si les embeddings échouent en cours de route, l'index bascule sur la recherche par mots.

Mesure de qualité : `rag_hit` indique si l'article appliqué par le code fait partie des passages retrouvés. Il est tracé dans l'audit et testé : la recherche par mots retrouve l'article pour les 14 codes de constat. L'index tient en mémoire (9 articles) ; le stockage dans **pgvector** viendra avec la base de l'orchestrateur.

## Traçabilité

| Événement | Contenu (aucun nom de personne ni d'organisation) |
|---|---|
| `compliance_screening_completed` | Liste de sanctions et politique (identifiant, version, SHA-256), méthode RAG, rôles contrôlés, constats (code, article, niveau, entrée de liste, type et score de correspondance, `rag_hit`), résultat `clear` / `hold` |
| `decision_recorded` (`stage: compliance`) | `auto_forward` ou `escalate` de `compliance-agent`, puis `human_approve` / `human_reject` du réviseur |
| `escalated_to_human` (`stage: compliance`) | Nombre d'alertes |
| `compliance_review_completed` | Réviseur, résultat (`lifted` / `rejected`), codes des alertes revues |

## Données fictives

| Fichier | Contenu |
|---|---|
| `fixtures/compliance/sanctions_list.json` | 5 entrées fictives (2 organisations, 2 personnes, 1 leurre), avec alias, dates de naissance et identifiants |
| `fixtures/compliance/politique-conformite-fictive.md` | Politique de conformité en 9 articles |
| `fixtures/compliance/prior_beneficiaries.json` | Registre fictif des bénéficiaires antérieurs (art. 5) |

Dans la démo (étape 7), les exemples `conformite_sanction` (organisation sur la liste : alerte forte) et `conformite_nom_proche` (nom proche : alerte faible) sont gelés après l'analyse ; la FOC passe au comité avec une condition.

## Limites

- Listes et politique **fictives** : ce n'est pas un contrôle KYC/AML réel (pas de liste ONU, UE ou OFAC, pas de registre des bénéficiaires effectifs).
- Pas encore de contrôle **PPE** (personnes politiquement exposées) ni de **pays à risque** (type GAFI) : voir Q22.
- La liste est lue dans un fichier local, pas par une API ou un serveur MCP comme le prévoit le cahier des charges.
- Les seuils de la comparaison approchée ne sont pas calibrés (Q19).

## Tests

```bash
python -m pytest tests/test_compliance.py tests/test_foc.py tests/test_box1_demo.py
```

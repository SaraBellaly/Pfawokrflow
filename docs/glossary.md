# Glossaire : vocabulaire commun

Ce document est la **source unique** du vocabulaire. Les autres documents (`scope.md`, `routing-rules.md`, `data-contracts.md` et `audit-chain.md`) ainsi que le code (`packages/core/models.py`) utilisent exactement ces termes. Pour changer une valeur, on modifie d'abord ce glossaire, puis le code et les autres documents.

Les valeurs entre `backticks` sont les valeurs techniques (en anglais). Les libellés sont en français.

## Statuts de dossier : `DossierStatus`

| Valeur | Libellé | Signification |
|---|---|---|
| `submitted` | Soumis | Dossier reçu, aucun traitement commencé |
| `ocr_in_progress` | OCR en cours | Lecture des pièces en cours |
| `extraction_in_progress` | Extraction en cours | Extraction des champs en cours |
| `awaiting_documents` | En attente de pièces | Pièce obligatoire manquante, relance client en cours. **Aucun routage n'est calculé.** |
| `under_review` | En analyse | Pièces complètes, règles de routage en cours d'évaluation |
| `pending_human_review` | En attente de validation humaine | Dossier routé `sensitive`, dans la file du validateur humain |
| `ready_for_analysis` | Prêt pour l'étape suivante | Dossier validé par l'Intake (`auto_forward` ou `human_approve`) et transmis à l'étape suivante (analyse) |
| `analyzed` | Analysé | Ratios, score et note de synthèse produits par l'agent Analyse ; en attente du contrôle de conformité |
| `compliance_hold` | Gelé (conformité) | L'agent Conformité a émis au moins une alerte, même faible : le dossier attend un réviseur conformité (voir `compliance.md`) |
| `compliance_cleared` | Conformité vérifiée | Aucune alerte, ou gel levé par un réviseur : le dossier attend la décision du comité |
| `approved` | Approuvé | Décision finale positive du comité (`human_approve`) après l'analyse |
| `rejected` | Rejeté | Décision finale négative (`human_reject` uniquement) |

## Types de pièce : `PieceType`

| Valeur | Libellé | Obligatoire |
|---|---|---|
| `identity_document` | Pièce d'identité du représentant légal | Oui |
| `balance_sheet` | Bilan comptable (dernier exercice) | Oui |
| `quote` | Devis de l'investissement financé | Oui |
| `proof_of_address` | Justificatif de domicile / siège | Non (optionnel, non bloquant, Q1) |

## Statuts OCR : `OcrStatus`

| Valeur | Signification |
|---|---|
| `pending` | Pas encore traitée (ou pièce manquante) |
| `done` | Texte obtenu, tous les champs obligatoires ont une confiance **≥ 0,80** |
| `failed` | Échec technique : aucun texte exploitable |
| `unreadable` | Texte obtenu mais au moins un champ extrait a une confiance **strictement inférieure à 0,80** (champs concernés : Q18, à trancher) |

## Routage : `RoutingDecision`

| Valeur | Libellé | Effet |
|---|---|---|
| `simple` | Dossier simple | Décision automatique `auto_forward` : transmission à l'étape suivante |
| `sensitive` | Dossier sensible | Décision `escalate`, puis validation humaine |
| *(absent / `null`)* | Pas de routage | Dossier en `awaiting_documents`. Le routage sera calculé plus tard. |

## Types de décision : `DecisionType`

| Valeur | Auteur autorisé | Signification |
|---|---|---|
| `auto_forward` | agent | Transmission automatique d'un dossier `simple` à l'étape suivante (ce n'est pas une approbation) |
| `escalate` | agent | Transmission d'un dossier `sensitive` au validateur humain |
| `human_approve` | humain | Approbation par le validateur |
| `human_reject` | humain | Rejet par le validateur (l'agent ne rejette jamais, Q7) |
| `request_documents` | agent (Q15) | Demande de pièces complémentaires (relance) |

La relance automatique pour pièce manquante produit une `Decision` `request_documents` de l'agent, et les événements `missing_piece_detected` et `client_reminder_sent` (Q15).

## Auteur : `AuthorType`

`agent` (un composant automatique, identifié par son nom) ou `human` (un validateur, identifié par son identifiant).

## Événements d'audit : `AuditEventType`

| Valeur | Émis quand |
|---|---|
| `dossier_submitted` | Le dossier est créé |
| `piece_received` | Une pièce est attachée au dossier |
| `ocr_completed` | L'OCR d'une pièce se termine (`done` ou `unreadable`) |
| `ocr_failed` | L'OCR d'une pièce échoue techniquement (`failed`) |
| `fields_extracted` | Les champs d'une pièce sont extraits |
| `missing_piece_detected` | Une pièce obligatoire manquante est détectée |
| `client_reminder_sent` | Une relance client est émise (simulée au MVP) |
| `routing_decided` | Le routage est calculé |
| `escalated_to_human` | Le dossier entre dans la file du validateur |
| `decision_recorded` | Une décision (agent ou humain) est enregistrée |
| `status_changed` | Le statut du dossier change |
| `identity_document_scanned` | Box 1 : la pièce d'identité est lue et contrôlée |
| `face_verification_completed` | Box 1 : la comparaison faciale et la vivacité sont terminées |
| `identity_review_completed` | Box 1 : un humain valide une identité signalée |
| `documents_sent_to_client` | Box 1 : le paquet du fonds est mis à disposition du client (envoi simulé) |
| `client_response_received` | Box 1 : le client a déposé sa réponse sur le portail |
| `application_form_completed` | Box 1 : le formulaire de demande est rempli et contrôlé |
| `application_review_completed` | Box 1 : un humain valide un formulaire signalé |
| `intake_handoff_created` | Box 1 : le dossier est prêt pour l'agent Intake (Box 2) |
| `analysis_completed` | Agent Analyse : score, recommandation et note de synthèse produits |
| `compliance_screening_completed` | Agent Conformité : KYC, bénéficiaires effectifs, sanctions et politique contrôlés (constats, versions des listes) |
| `compliance_review_completed` | Un réviseur conformité lève le gel ou rejette le dossier |

## Autres termes

- **Champ obligatoire** : champ que l'extraction doit produire pour un type de pièce (`MANDATORY_FIELDS`, voir `data-contracts.md` §4). Les champs soumis au seuil de confiance (ceux-ci seulement, ou tous) restent à trancher (Q18).
- **Liste sensible** : liste **fictive** de clients à escalader systématiquement (`fixtures/dossiers/_sensitive_list.json`). Au MVP, elle remplace un vrai contrôle KYC/AML.
- **Liste de sanctions** : liste **fictive** d'organisations et de personnes interdites de financement (`fixtures/compliance/sanctions_list.json`), criblée par l'agent Conformité. À ne pas confondre avec la liste sensible (R1).
- **Bénéficiaire effectif** : personne physique qui détient plus de 25 % du capital ou des droits de vote de l'organisation (champ `beneficial_owners` du formulaire).
- **Alerte / condition (conformité)** : une alerte gèle le dossier (`compliance_hold`) ; une condition ne gèle pas, elle est transmise au comité (ex. versement sur justificatifs).
- **Relance** : message au client demandant une pièce manquante. Au MVP, la relance est simulée (aucun email réel). Le compteur `reminder_count` est incrémenté.
- **Comparaison de noms** (Q16, option C) : normalisation (majuscules, sans accents, ponctuation remplacée par des espaces, espaces réduits), puis la forme juridique est ramenée à une forme canonique (`S.A.R.L.` → `SARL`) et comparée séparément du nom. Pas de similarité approximative. Voir `packages/core/names.py`.
- **Chaîne d'audit** : suite d'`AuditEvent` chaînés par SHA-256 (voir `audit-chain.md`). Sa portée (par dossier ou globale) est à trancher (Q14).

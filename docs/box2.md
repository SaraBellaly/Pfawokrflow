# Box 2 : agent Intake

L'agent Intake reçoit le dossier `submitted` créé par la Box 1, lit le **bilan** et le **devis**, gère les pièces manquantes et applique les règles R1 à R9 de [routing-rules.md](routing-rules.md). Décisions de l'équipe appliquées : voir [open-questions.md](open-questions.md) (Q12, Q15, Q16, D1 à D3).

```
dossier submitted (Box 1)
  → extraction du bilan et du devis (PDF texte ou scan, OCR local)
  → pièce manquante ? → relance (R4, décision request_documents) → … → R5 après 2 relances
  → règles R1, R2, R3, R6, R7
  → simple : auto_forward → ready_for_analysis (étape suivante)
  → sensible : escalate → pending_human_review → human_approve (étape suivante) ou human_reject
```

| Module | Rôle |
|---|---|
| `packages/core/names.py` | Comparaison des raisons sociales (Q16, option C) |
| `packages/box2/routing.py` | Règles R1 à R9, déterministes |
| `packages/box2/extraction.py` | Champs du bilan et du devis, avec confiance (libellés français, montants « 210 000,00 ») |
| `packages/box2/intake.py` | Agent : extraction, relances, décisions, revue humaine, audit |
| `packages/box2/synthetic_docs.py`, `scenarios.py` | Bilans et devis fictifs, cas de test |

Points de conception :
- **Q12** : un dossier incomplet ne déclenche que R4 ; les autres règles attendent le dossier complet.
- **R7** ne compare que des pièces lisibles : une valeur mal lue relève de R6, pas d'une fausse incohérence.
- L'audit **prolonge la chaîne de la Box 1** (même dossier) ; il ne contient ni nom de personne ni valeur extraite, seulement des identifiants, des statuts et des niveaux de confiance.
- L'agent ne rejette jamais ; seul un validateur peut rejeter.

## Tests

```bash
python -m pytest tests/test_box2_routing.py tests/test_box2_intake.py
```

- `test_box2_routing.py` : le moteur reproduit le résultat attendu des **27 fixtures** (critère du MVP), plus les cas de comparaison de noms.
- `test_box2_intake.py` : 8 scénarios sur de vrais PDF synthétiques (texte et scans), relances puis réception, R5 après 2 relances, décision humaine.

Dans la démo, les cas « Box 2 » du menu d'exemples déroulent tout le parcours jusqu'à l'étape 5.

## Limites

- L'extraction repose sur des libellés (« Chiffre d'affaires », « Total TTC »…) : une vraie liasse fiscale ou un devis au format très différent sera souvent déclaré illisible, donc escaladé (R6).
- La liste sensible est fictive et ne remplace pas un contrôle KYC/AML.

# Agent Analyse

L'agent Analyse prend un dossier `ready_for_analysis` (sortie de la Box 2) et prépare la décision du comité.

```
ready_for_analysis → ratios + score (code) → note de synthèse (Ollama, local) → analyzed
  → agent Conformité (voir compliance.md) → compliance_cleared → comité : approved ou rejected
```

## Ce qui est calculé en code (`packages/analysis/scoring.py`)

Grille `grille-subvention-v1`, sur 100 points :

| Critère | Calcul | Barème |
|---|---|---|
| Marge nette | résultat net / chiffre d'affaires | ≥ 10 % : 20 ; ≥ 5 % : 15 ; ≥ 0 : 8 ; sinon 0 |
| Endettement | dettes / capitaux propres | ≤ 0,5 : 20 ; ≤ 1 : 15 ; ≤ 2 : 8 ; sinon 0 |
| Poids du devis | devis TTC / chiffre d'affaires | ≤ 15 % : 15 ; ≤ 30 % : 10 ; sinon 0 |
| Apport propre | apport / coût total | ≥ 40 % : 15 ; ≥ 30 % : 10 ; ≥ 20 % : 5 ; sinon 0 |
| Ancienneté | depuis le début d'activité | ≥ 3 ans : 10 ; ≥ 1 an : 6 ; sinon 2 |
| Effectif | nombre de salariés | ≥ 10 : 10 ; ≥ 3 : 6 ; sinon 3 |
| Cohérence devis / coût | devis TTC / coût total | ≤ 100 % : 10 ; sinon 0 |

Recommandation **calculée** : ≥ 70 favorable, 50 à 69 réservé, < 50 défavorable. Elle éclaire le comité, elle ne décide pas. Une donnée manquante vaut 0 point et apparaît en vigilance. **Ces barèmes sont une proposition à valider par l'équipe.**

## Ce que fait le LLM (`packages/analysis/llm.py`)

- Ollama en local (`OLLAMA_MODEL`, par défaut `mistral:latest` ; `OLLAMA_URL`, par défaut `http://127.0.0.1:11434`). Aucune donnée ne quitte la machine.
- Il reçoit uniquement les chiffres déjà calculés et rédige une note (synthèse, points forts, points de vigilance) en JSON, température 0.
- **Garde-fou** : tout nombre de la note absent des données fournies fait rejeter la réponse ; une réponse mal formée aussi. La note est alors rédigée à partir d'un modèle fixe, et le motif est affiché et tracé (`llm_status`).
- Sans Ollama, l'analyse fonctionne quand même (note issue du modèle fixe).

## Décision du comité

Le comité ne décide qu'**après l'agent Conformité** (statut `compliance_cleared`) ; le réviseur qui a levé un gel conformité ne peut pas siéger (article 8 de la politique). Un membre du comité approuve (`human_approve`, statut `approved`) ou rejette (`human_reject`, statut `rejected`), avec une justification obligatoire, en reprenant les conditions posées par la conformité. L'événement `analysis_completed` et la décision prolongent la chaîne d'audit du dossier.

## Tests

`tests/test_foc.py` rejoue la startup FOC de la Box 1 jusqu'au comité, vérifie le score attendu (86/100, favorable), le garde-fou (chiffre inventé, JSON invalide) et, si Ollama tourne, une vraie note.

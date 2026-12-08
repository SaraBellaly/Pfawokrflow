# Startup fictive FOC

**FOC (FICTIF) SARL** est la startup de référence du projet : un dossier de subvention complet, cohérent et prérempli, qui traverse toutes les étapes (Box 1, Box 2, analyse). **Tout est inventé** : personne, entreprise, numéros, montants, documents.

| Élément | Valeur fictive |
|---|---|
| Activité | Logiciel d'optimisation des tournées de livraison pour le e-commerce, Casablanca |
| Création | 2023-02-01, 8 salariés |
| Fondatrice | Salma FICTIF-FOC (pièce de l'État fictif UTO, n° FC2468135) |
| Identifiants | RC `FICT-RC-FOC-2023`, IF `FICT-IF-FOC-001`, CNSS `FICT-CNSS-FOC-001` |
| Bilan 2025 | CA 420 000 €, résultat 29 400 €, capitaux propres 140 000 €, dettes 98 000 € |
| Projet | Module d'optimisation des tournées par IA : 75 000 € (subvention 42 000 €, apport 33 000 €) |
| Bénéficiaires effectifs | Salma Fictif-Foc (70 %), Yanis Fictif-Foc (30 %) |
| Devis | Nova Data Services (FICTIF) SAS : 40 000 € HT, 48 000 € TTC |
| Résultat attendu | Box 1 conforme → Box 2 R9 → analyse 86/100, favorable → conformité sans alerte, une condition (art. 6 : versement sur justificatifs, 42 000 € > 30 000 €) → comité |

Fichiers à déposer dans la démo (dossier `FOC/`) : `demandeur.json`, `1_piece_identite.jpg`, `2_selfie.jpg`, `3_vivacite/`, `4_reponse_client/` (6 PDF). La fiche complète et les résultats attendus sont dans `FOC.json`.

Régénérer : `python tools/gen_foc.py` (vérifier : `--check`). Les attestations sont datées du `reference_date` de `FOC.json` et valables 90 jours ; dans la démo, le cas « Startup de référence » est régénéré chaque jour à la date du jour.

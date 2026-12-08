# Box 1 : identité, échanges client et formulaire de demande

La Box 1 prépare un dossier de **subvention** avant l'agent Intake (Box 2). Toutes les données sont synthétiques et aucun service externe n'est appelé.

```
pièce + selfie + séquence de vivacité
  → contrôles d'identité → (revue humaine si signalement)
  → paquet du fonds + lien portail (envoi simulé)
  → réponse du client → contrôle du contenu des documents → décision automatique (D4) :
      validés   → formulaire de demande → dossier `submitted` transmis aussitôt à la Box 2
      invalidés → statut `response_rejected`, motifs envoyés au client (e-mail simulé)
```

## Ce qui est réalisé

| Besoin | Réalisation | Code |
|---|---|---|
| Scanner CIN, passeport, titre de séjour | Redressement, contrôle qualité, OCR local, lecture MRZ TD1/TD3, sommes de contrôle OACI, comparaison MRZ / zone visuelle / identité déclarée, expiration | `scan.py`, `mrz.py`, `ocr.py` |
| Reconnaissance faciale | Comparaison 1:1 portrait / selfie et contrôle de clignement, en local | `face.py` |
| Préparer et transmettre les documents | Profil de fonds, liste des pièces, formulaire PDF pré-rempli, lien signé et expirant, e-mail simulé | `funds.py`, `documents.py`, `portal.py` |
| Recevoir la réponse et remplir le formulaire | Dépôt sur portail, lecture du PDF, attestations fiscale et sociale (texte ou scan), règles du fonds, formulaire final | `certificates.py`, `service.py` |
| Traçabilité | Événements chaînés par SHA-256, sans donnée personnelle en clair | `service.py` |

Aucun document n'est envoyé tant que l'identité n'est pas validée ; un signalement sur l'identité part en revue humaine.

### Validation automatique des documents (décision D4)

Dès que le client dépose sa réponse, l'agent lit chaque document (formulaire, attestations, budget, bilan, devis) et décide seul, **sans validateur humain** :

| Résultat | Condition | Suite |
|---|---|---|
| Validés (`auto_validated`) | Aucun signalement bloquant | Statut `ready_for_intake`, dossier `submitted` créé et transmis tout de suite à l'agent Intake |
| Invalidés (`auto_rejected`) | Au moins un signalement bloquant | Statut `response_rejected`, rien n'est transmis, le client reçoit la liste des motifs (e-mail simulé) |

Chaque `Issue` porte un champ `blocking`. Tous les signalements sont bloquants, sauf :
- `DOCUMENT_MISSING` pour le **bilan** ou le **devis** : la Box 2 relance le client (R4, R5, décision D3) ;
- `TAX_VERIFICATION_NOT_AVAILABLE` / `SOCIAL_VERIFICATION_NOT_AVAILABLE` (mode réel) : l'authenticité ne peut pas être vérifiée auprès de l'organisme émetteur, la décision repose sur le contenu lu.

La décision est tracée dans l'événement `application_form_completed` (`decision`, `decided_by: box1-agent`, `blocking_issues`). Un dossier invalidé ne peut plus être transmis ; le client doit déposer un nouveau dossier.

## Données synthétiques

`synthetic.py` produit des pièces de l'État fictif `UTO` (code de spécimen de l'OACI), avec filigrane « SPECIMEN FICTIF », sans emblème ni modèle officiel. Les visages sont des dessins paramétriques et les attestations viennent d'une « administration fictive ». Tout est régénéré pendant les tests : aucun fichier binaire n'est versionné.

## Limites à connaître

- **`HogFaceEngine` n'est pas un moteur de reconnaissance faciale réel.** Il est calibré sur les visages dessinés. Pour de vrais visages, il faut brancher un modèle validé via `FaceEngine`, recalibrer les seuils et mesurer les biais.
- Le contrôle de vivacité détecte un clignement. Il ne protège pas contre le rejeu d'une vidéo ni contre un deepfake.
- La zone du portrait et les libellés lus sont ceux des pièces synthétiques : de vrais modèles de pièces demandent des gabarits, l'arabe et un détecteur de visage.
- Le service garde les dossiers en mémoire : il n'écrit pas encore dans PostgreSQL, et le portail n'est monté que dans la démo locale, pas dans `api.main`.
- L'envoi d'e-mail et la vérification des attestations sont simulés.
- Un usage réel de données biométriques exige un cadre légal préalable (loi 09-08 et CNDP au Maroc), un consentement explicite et une durée de conservation définie.

## Mode réel

La démo propose deux modes : **données fictives** (par défaut, tous les tests) et **données réelles** (tes propres documents).

```bash
python tools/download_face_models.py   # une seule fois : YuNet + SFace (OpenCV, Apache 2.0), empreinte vérifiée
```

| Étape | Mode réel |
|---|---|
| Pièce | Recto + verso de la CNIE, ou page du passeport. L'identité vient de la MRZ (lecture directe puis grille, seuil d'encre adaptatif). Le recto sert au portrait et au recoupement numéro/nom. |
| Visage | Détection YuNet + comparaison SFace, en local. Seuil 0,363 publié par OpenCV, **non recalibré** ; zone de revue 0,30–0,363. |
| Vivacité | Rotation de la tête : la position du nez par rapport aux yeux doit varier, et la personne doit rester la même sur toute la séquence. La caméra du navigateur peut capturer le selfie et la séquence. |
| Attestations | Contrôle générique (raison sociale, identifiant, mention de régularité, date). L'authenticité ne peut pas être vérifiée auprès de la DGI ou de la CNSS : signalement **non bloquant**, la décision automatique repose sur le contenu. |

Rien n'est enregistré : images et fichiers restent en mémoire le temps du traitement. Le journal d'audit ne contient aucune donnée personnelle en clair.

**Non validé** : ces réglages n'ont pas été mesurés sur de vrais documents ni de vrais visages. Les tests du mode réel utilisent des images synthétiques et vérifient seulement le câblage. La détection de vivacité ne résiste pas à une vidéo rejouée ni à un deepfake.

## Démo : déposer ses documents

```bash
.venv/bin/python tools/run_box1_demo.py
```

Ouvrir ensuite http://localhost:8010. Au démarrage, `samples/box1/` est régénéré si besoin (27 dossiers fictifs, non versionnés). Chaque dossier contient `demandeur.json`, `1_piece_identite.jpg`, `2_selfie.jpg`, `3_vivacite/` et `4_reponse_client/`.

L'application écoute seulement sur la machine locale. Les dossiers en cours disparaissent à son arrêt.

## Tests et évaluation

```bash
python -m pytest tests/test_box1.py
python tools/eval_box1.py --out docs/box1-evaluation.json
```

Les chiffres de `box1-evaluation.json` valent uniquement pour ces données synthétiques.

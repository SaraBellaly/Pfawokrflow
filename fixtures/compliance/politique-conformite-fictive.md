---
policy_id: POL-CONF-FICT
version: 2026-12-01
fund_id: FUND-FICT-SUBV-001
fictitious: true
---

# Politique de conformité du Fonds d'appui à l'innovation (FICTIF)

Document entièrement fictif, rédigé pour le démonstrateur. Il ne reproduit aucune politique réelle. Chaque article ci-dessous correspond à une règle appliquée en code par l'agent Conformité (`packages/compliance/policy.py`), qui cite l'article dans ses alertes et ses conditions.

## Article 1 : Objet et principe de prudence

La présente politique fixe les contrôles de conformité préalables à l'attribution d'une subvention : lutte contre le blanchiment de capitaux et le financement du terrorisme, respect des mesures de sanctions et de gel des avoirs, et règles internes du fonds. Toute alerte, même faible, suspend le dossier : il est gelé et transmis à un réviseur conformité. Aucune subvention ne peut être attribuée à un dossier gelé.

## Article 2 : Criblage sanctions et gel des avoirs

L'organisation demandeuse, son représentant légal (dirigeant), le demandeur et chacun des bénéficiaires effectifs déclarés sont comparés à la liste de sanctions en vigueur. Un identifiant identique (numéro de registre, identifiant fiscal) ou un nom identique constitue une alerte forte. Un nom proche (faute de frappe, translittération, ordre des mots, mot en plus ou en moins) constitue une alerte faible. Un homonyme dont la date de naissance diffère reste une alerte faible : seul un réviseur peut l'écarter. Il est interdit de mettre des fonds à la disposition d'une personne ou d'une entité inscrite.

## Article 3 : Connaissance du client (KYC) du dirigeant

L'identité du demandeur est vérifiée sur pièce d'identité et par comparaison faciale avec contrôle de vivacité avant toute instruction. Le représentant légal (dirigeant) déclaré dans le formulaire doit être la personne dont l'identité a été vérifiée. Si le dirigeant n'est pas la personne vérifiée, ou si la vérification d'identité n'est pas disponible, le dossier fait l'objet d'une alerte. Une identité validée après revue humaine est signalée pour information au réviseur.

## Article 4 : Bénéficiaires effectifs

Le demandeur déclare dans le formulaire toutes les personnes physiques qui détiennent, directement ou indirectement, plus de 25 % du capital ou des droits de vote de l'organisation : nom, date de naissance et pourcentage de détention, sous la forme « Nom Prénom, AAAA-MM-JJ, 60 % », les personnes étant séparées par un point-virgule. L'absence de déclaration, une déclaration illisible ou un total de détention supérieur à 100 % constituent une alerte. Chaque bénéficiaire effectif est criblé conformément à l'article 2.

## Article 5 : Double financement

Une organisation ayant déjà bénéficié d'une subvention du fonds au cours des 24 derniers mois ne peut pas en recevoir une nouvelle sans examen. La correspondance avec le registre des bénéficiaires antérieurs, par numéro de registre ou par raison sociale identique, constitue une alerte.

## Article 6 : Garantie d'emploi des fonds pour les montants élevés

Lorsque la subvention demandée dépasse 30 000,00 €, son versement est conditionné à la production des justificatifs de dépenses (factures acquittées) correspondant au devis financé. Cette règle ne constitue pas une alerte : c'est une condition transmise au comité, qui l'inscrit dans sa décision.

## Article 7 : Jeunes entreprises

Lorsque l'organisation a moins de 12 mois d'activité à la date du contrôle, la subvention est versée en deux tranches : 50 % à la signature, 50 % sur présentation d'un rapport d'avancement du projet. Cette règle ne constitue pas une alerte : c'est une condition transmise au comité.

## Article 8 : Revue humaine et séparation des tâches

Seul un réviseur conformité peut lever le gel d'un dossier ou le rejeter, avec une justification écrite. Le réviseur qui a levé le gel ne peut pas siéger au comité qui décide de la subvention pour ce même dossier. L'agent Conformité ne lève jamais un gel et ne rejette jamais un dossier.

## Article 9 : Confidentialité du gel

Le demandeur n'est pas informé du gel ni de ses motifs : aucune communication ne doit révéler un soupçon de blanchiment ou une correspondance sur une liste de sanctions. Le journal d'audit conserve les décisions sans données personnelles en clair.

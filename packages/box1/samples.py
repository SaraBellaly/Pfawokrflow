"""Écrit des dossiers synthétiques sous forme de fichiers à déposer dans la démo."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from PIL import Image

from box1 import synthetic as syn
from box1.documents import build_form, prefill_values
from box1.funds import load_fund
from box1.scenarios import IDENTITY_SCENARIOS, RESPONSE_SCENARIOS, identity_inputs


#: À incrémenter quand le contenu des exemples change : la démo les régénère alors au démarrage.
SAMPLES_VERSION = 5

DESCRIPTIONS = {
    "cin_valide": "CIN valide, tout est conforme", "passeport_valide": "Passeport valide", "titre_sejour_valide": "Titre de séjour valide",
    "image_floue": "Photo de la pièce trop floue", "image_sombre": "Photo de la pièce trop sombre", "piece_expiree": "Pièce d'identité expirée",
    "nom_visuel_modifie": "Nom modifié sur la zone visuelle", "mrz_alteree": "MRZ altérée", "mauvais_demandeur": "Pièce d'une autre personne que le demandeur",
    "selfie_autre_personne": "Selfie d'une autre personne", "photo_immobile": "Photo immobile à la place de la vivacité", "photo_deplacee": "Photo déplacée devant la caméra",
    "reponse_complete": "Réponse client complète", "attestations_scannees": "Attestations fournies sous forme de scans", "piece_manquante": "Budget prévisionnel manquant",
    "champ_manquant": "Titre du projet non renseigné", "montant_invalide": "Nombre de salariés invalide", "identifiant_modifie": "Identifiant fiscal modifié dans le formulaire",
    "montant_trop_eleve": "Subvention au-delà du plafond", "taux_depasse": "Taux de subvention dépassé", "budget_desequilibre": "Budget déséquilibré",
    "fiscal_non_regulier": "Attestation fiscale non régulière", "fiscal_expire": "Attestation fiscale trop ancienne", "cnss_autre_societe": "Attestation CNSS d'une autre société",
    "cnss_autre_numero": "Attestation CNSS avec un autre numéro", "code_revoque": "Attestation fiscale révoquée", "code_inconnu": "Attestation CNSS au code inconnu",
    "intake_simple": "Box 2 : bilan et devis cohérents", "intake_scans": "Box 2 : bilan et devis scannés", "intake_devis_autre_societe": "Box 2 : devis au nom d'une autre société",
    "intake_forme_juridique": "Box 2 : forme juridique différente sur le devis", "intake_devis_trop_eleve": "Box 2 : devis > 30 % du chiffre d'affaires",
    "startup_foc": "Startup de référence FOC : dossier complet jusqu'à l'analyse",
    "intake_bilan_illisible": "Box 2 : bilan et devis illisibles", "intake_liste_sensible": "Box 2 : client sur la liste sensible", "intake_devis_manquant": "Box 2 : devis manquant",
    "conformite_sanction": "Conformité : organisation sur la liste de sanctions (gel)", "conformite_nom_proche": "Conformité : nom proche d'une organisation sanctionnée (gel)",
}


def _write_guide(output: Path, cases: list[dict], today: date) -> None:
    lines = ["# Documents synthétiques de la Box 1", "", f"Générés le {today.isoformat()}. Toutes les données sont fictives.", "",
             "| Dossier | Cas testé | Box 1 | Box 2 (règles → statut) |", "|---|---|---|---|"]
    for case in cases:
        codes = ", ".join(f"`{code}`" for code in case["expected_issues"])
        result = ("Passe sans signalement" if not case["expected_issues"] else "Revue d'identité : " + codes if case["category"] == "identite"
                  else "Documents invalidés : " + codes if case["category"] == "reponse_client" else "Transmis, pièce laissée à la Box 2 : " + codes)
        intake = case["expected_intake"]
        lines.append(f"| `{case['name']}` | {DESCRIPTIONS[case['name']]} | {result} | {', '.join(intake['rules'])} → `{intake['status']}` |")
    lines += ["", "## Quel fichier déposer ?", "", "| Champ de l'application | Fichier |", "|---|---|",
              "| Pièce d'identité | `1_piece_identite.jpg` |", "| Selfie | `2_selfie.jpg` |",
              "| Images de vivacité | les 6 images de `3_vivacite/` |", "| Identité déclarée | `demandeur.json` |",
              "| Formulaire de réponse | `4_reponse_client/application_form.pdf` |", "| Attestation fiscale | `4_reponse_client/tax_certificate.pdf` |",
              "| Attestation CNSS | `4_reponse_client/social_certificate.pdf` |", "| Budget prévisionnel | `4_reponse_client/project_budget.pdf` |",
              "| Bilan | `4_reponse_client/balance_sheet.pdf` |", "| Devis | `4_reponse_client/quote.pdf` |", ""]
    (output / "LISEZ-MOI.md").write_text("\n".join(lines), encoding="utf-8")


def _save(image: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image.convert("RGB").save(path, "JPEG", quality=93)


def _write_case(root: Path, name: str, category: str, expected: frozenset[str], applicant, document, selfie, frames,
                person: syn.SyntheticPerson, today: date, options: dict | None = None, intake: tuple[list[str], str] = (["R9"], "ready_for_analysis")) -> dict:
    folder = root / name
    (folder / "demandeur.json").parent.mkdir(parents=True, exist_ok=True)
    (folder / "demandeur.json").write_text(applicant.model_dump_json(indent=2) + "\n", encoding="utf-8")
    _save(document, folder / "1_piece_identite.jpg")
    _save(selfie, folder / "2_selfie.jpg")
    frame_names = []
    for index, frame in enumerate(frames, 1):
        frame_names.append(f"3_vivacite/image_{index}.jpg")
        _save(frame, folder / frame_names[-1])
    template = build_form(load_fund(), "MODELE", prefill_values(applicant, f"{applicant.given_names} {applicant.surname}"), "Formulaire de réponse")
    response = {}
    (folder / "4_reponse_client").mkdir(exist_ok=True)
    for document_id, content in syn.build_client_response(person, template, today, **(options or {})).items():
        response[document_id] = f"4_reponse_client/{document_id}.pdf"
        (folder / response[document_id]).write_bytes(content)
    return {"name": name, "category": category, "expected_issues": sorted(expected), "applicant": "demandeur.json",
            "document": "1_piece_identite.jpg", "selfie": "2_selfie.jpg", "frames": frame_names, "response": response,
            "expected_intake": {"rules": intake[0], "status": intake[1]}}


def generate_samples(output: Path, today: date | None = None, only: set[str] | None = None) -> dict:
    today = today or date.today()
    output.mkdir(parents=True, exist_ok=True)
    cases, registry = [], {}
    for scenario in IDENTITY_SCENARIOS:
        offset = 100 if scenario.wrong_applicant else 0
        person = syn.make_person(scenario.person + offset)
        registry |= {syn.certificate_code(person, "tax"): "valid", syn.certificate_code(person, "social"): "valid"}
        if only is None or scenario.name in only:
            applicant, document, selfie, frames = identity_inputs(scenario)
            cases.append(_write_case(output, scenario.name, "identite", scenario.expected, applicant, document, selfie, frames, person, today))
    for index, scenario in enumerate(RESPONSE_SCENARIOS):
        person = syn.make_person(800 + index)
        registry |= {syn.certificate_code(person, "tax"): scenario.registry.get("tax", "valid"),
                     syn.certificate_code(person, "social"): scenario.registry.get("social", "valid")}
        if only is None or scenario.name in only:
            document = syn.capture_document(syn.render_identity_document(person), scenario.name)
            cases.append(_write_case(output, scenario.name, "reponse_client", scenario.expected, person.applicant, document, syn.selfie(person.key),
                                     syn.blink_sequence(person.key), person, today, scenario.options))
    from box2.scenarios import INTAKE_SCENARIOS, financial_documents

    for index, scenario in enumerate(INTAKE_SCENARIOS):
        person = syn.make_person(850 + index)
        organization = scenario.organization or person.applicant.organization_name
        applicant = person.applicant.model_copy(update={"organization_name": organization})
        registry |= {syn.certificate_code(person, "tax"): "valid", syn.certificate_code(person, "social"): "valid"}
        if only is None or scenario.name in only:
            document = syn.capture_document(syn.render_identity_document(person), scenario.name)
            options = {"intake": scenario.name, "organization": organization, "tax": {"organization": organization}, "social": {"organization": organization}}
            expected = frozenset({"DOCUMENT_MISSING"}) if scenario.omit else frozenset()
            entry = _write_case(output, scenario.name, "intake", expected, applicant, document, syn.selfie(person.key),
                                syn.blink_sequence(person.key), person, today, options, (list(scenario.expected_rules), scenario.expected_status))
            entry["expected_compliance"] = scenario.expected_compliance
            if scenario.omit:  # pièce envoyée par le client après la relance de l'agent
                simple = next(item for item in INTAKE_SCENARIOS if item.name == "intake_simple")
                followup = financial_documents(organization, simple, f"{person.key}-relance")
                (output / scenario.name / "5_apres_relance").mkdir(exist_ok=True)
                entry["followup"] = {}
                for name in scenario.omit:
                    entry["followup"][name] = f"5_apres_relance/{name}.pdf"
                    (output / scenario.name / entry["followup"][name]).write_bytes(followup[name])
            cases.append(entry)
    from startups import foc

    registry |= foc.certificate_codes()
    if only is None or "startup_foc" in only:
        folder = output / "startup_foc"
        for name, content in foc.box1_files(today).items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(content)
        cases.append({"name": "startup_foc", "category": "startup", "expected_issues": [], "applicant": "demandeur.json",
                      "document": "1_piece_identite.jpg", "selfie": "2_selfie.jpg",
                      "frames": [f"3_vivacite/image_{index}.jpg" for index in range(1, 7)],
                      "response": {name: f"4_reponse_client/{name}.pdf" for name in ("application_form", "tax_certificate", "social_certificate",
                                                                                     "project_budget", "balance_sheet", "quote")},
                      "expected_intake": {"rules": ["R9"], "status": "ready_for_analysis"}, "expected_compliance": "compliance_cleared"})
    manifest = {"version": SAMPLES_VERSION, "generated_on": today.isoformat(), "notice": "Données entièrement fictives.", "cases": cases}
    (output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "registre_attestations.json").write_text(json.dumps(registry, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _write_guide(output, cases, today)
    return manifest

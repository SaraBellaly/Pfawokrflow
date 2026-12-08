"""Parcours de la démo Box 1 avec de vrais fichiers synthétiques envoyés par HTTP."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("rapidocr_onnxruntime")
from fastapi.testclient import TestClient

from box1.demo_app import create_demo_app
from box1.face import HogFaceEngine
from box1.ocr import RapidOcrEngine
from box1.samples import generate_samples
from box1.scenarios import NOW, TODAY


class FakeLlm:
    model = "fake-llm"

    def complete(self, system: str, prompt: str) -> str:
        return json.dumps({"synthese": "Score de 86/100.", "points_forts": ["Marge nette de 7,0 %"], "points_vigilance": []})


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    folder = tmp_path_factory.mktemp("samples")
    generate_samples(folder, TODAY, {"cin_valide", "piece_expiree", "fiscal_non_regulier", "intake_devis_manquant", "intake_devis_autre_societe", "startup_foc", "conformite_sanction"})
    app = create_demo_app(folder, ocr=RapidOcrEngine(), face=HogFaceEngine(), clock=lambda: NOW, today=TODAY, llm=FakeLlm(), embedder=None)
    return TestClient(app, base_url="http://localhost"), folder, {item["name"]: item for item in json.loads((folder / "manifest.json").read_text())["cases"]}


def start(client: TestClient, folder: Path, case: dict) -> dict:
    root = folder / case["name"]
    files = [("document", ("cin.jpg", (root / case["document"]).read_bytes(), "image/jpeg")),
             ("selfie", ("selfie.jpg", (root / case["selfie"]).read_bytes(), "image/jpeg"))]
    files += [("frames", (Path(name).name, (root / name).read_bytes(), "image/jpeg")) for name in case["frames"]]
    response = client.post("/api/applications", data={"applicant": (root / case["applicant"]).read_text()}, files=files)
    assert response.status_code == 200, response.text
    return response.json()


def answer(client: TestClient, folder: Path, case: dict, token: str) -> None:
    files = {key: (f"{key}.pdf", (folder / case["name"] / path).read_bytes(), "application/pdf") for key, path in case["response"].items()}
    assert client.post(f"/box1/portal/{token}/response", files=files).status_code == 200


def test_uploaded_cin_goes_through_all_steps(demo) -> None:
    client, folder, cases = demo
    case = cases["cin_valide"]
    view = start(client, folder, case)
    assert view["status"] == "identity_verified" and view["identity"]["kind"] == "national_id"
    assert set(view["thresholds"]) == {"face_match", "face_review", "liveness", "engine"} and view["mode"] == "synthetic"
    assert client.get("/").text.count("<script>") == 1
    sent = client.post(f"/api/applications/{view['application_id']}/send").json()
    assert sent["case"]["status"] == "documents_sent" and "formulaire_reponse.pdf" in sent["case"]["package"]
    answer(client, folder, case, sent["token"])
    done = client.get(f"/api/applications/{view['application_id']}").json()
    assert done["status"] == "ready_for_intake" and done["form"]["issues"] == []
    assert client.get(f"/api/applications/{view['application_id']}/final-form.pdf").content.startswith(b"%PDF-")
    assert done["handoff"]["dossier"]["status"] == "submitted"  # transmis sans clic ni validateur
    assert done["intake"]["status"] == "ready_for_analysis" and done["intake"]["triggered_rules"] == ["R9"]
    assert client.post(f"/api/applications/{view['application_id']}/handoff").status_code in (404, 405)


def test_expired_cin_stops_until_human_review(demo) -> None:
    client, folder, cases = demo
    view = start(client, folder, cases["piece_expiree"])
    url = f"/api/applications/{view['application_id']}"
    assert view["status"] == "identity_review" and "DOCUMENT_EXPIRED" in {item["code"] for item in view["identity"]["issues"]}
    assert client.post(f"{url}/send").status_code == 409
    reviewed = client.post(f"{url}/identity-review", json={"reviewer_id": "validateur", "justification": "Cas de test"})
    assert reviewed.json()["status"] == "identity_verified" and client.post(f"{url}/send").status_code == 200


def test_bad_certificate_is_rejected_automatically(demo) -> None:
    client, folder, cases = demo
    case = cases["fiscal_non_regulier"]
    view = start(client, folder, case)
    url = f"/api/applications/{view['application_id']}"
    answer(client, folder, case, client.post(f"{url}/send").json()["token"])
    result = client.get(url).json()
    assert result["status"] == "response_rejected" and [item["code"] for item in result["form"]["issues"]] == ["TAX_NOT_REGULAR"]
    assert result["handoff"] is None and result["intake"] is None
    assert result["outbox"][-1]["subject"].endswith("documents non conformes")
    assert client.post(f"{url}/response-review", json={"reviewer_id": "validateur", "justification": "Cas de test"}).status_code in (404, 405)


def test_invalid_inputs_and_unlisted_files_are_refused(demo) -> None:
    client, folder, cases = demo
    case = cases["cin_valide"]
    assert client.get("/api/samples/cin_valide/../manifest.json").status_code == 404
    assert client.get("/api/samples/cin_valide/autre.txt").status_code == 404
    image = ("x.jpg", b"pas une image", "image/jpeg")
    response = client.post("/api/applications", data={"applicant": (folder / case["name"] / case["applicant"]).read_text()},
                           files=[("document", image), ("selfie", image), *[("frames", image)] * 4])
    assert response.status_code == 422
    assert TestClient(client.app, base_url="http://evil.example").get("/").status_code == 400


def test_config_and_real_mode_upload(demo) -> None:
    client, folder, cases = demo
    config = client.get("/api/config").json()
    assert config["engines"]["synthetic"]["engine"] == "hog-synthetic-demo-v3"
    case = cases["cin_valide"]
    root = folder / case["name"]
    files = [("document", ("recto.jpg", (root / case["document"]).read_bytes(), "image/jpeg")),
             ("document_back", ("verso.jpg", (root / case["document"]).read_bytes(), "image/jpeg")),
             ("selfie", ("selfie.jpg", (root / case["selfie"]).read_bytes(), "image/jpeg"))]
    files += [("frames", (Path(name).name, (root / name).read_bytes(), "image/jpeg")) for name in case["frames"]]
    response = client.post("/api/applications", data={"applicant": (root / case["applicant"]).read_text(), "mode": "real"}, files=files)
    if config["real_mode_available"]:
        assert response.status_code == 200 and response.json()["mode"] == "real"
        assert response.json()["thresholds"]["engine"] == config["engines"]["real"]["engine"]
    else:
        assert response.status_code == 409
    bad = client.post("/api/applications", data={"applicant": (root / case["applicant"]).read_text(), "mode": "autre"}, files=files)
    assert bad.status_code == 422


def test_box2_missing_quote_reminders_then_document(demo) -> None:
    client, folder, cases = demo
    case = cases["intake_devis_manquant"]
    view = start(client, folder, case)
    url = f"/api/applications/{view['application_id']}"
    answer(client, folder, case, client.post(f"{url}/send").json()["token"])
    result = client.get(url).json()
    assert result["status"] == "ready_for_intake"  # devis absent : non bloquant, la Box 2 relance (R4)
    intake = result["intake"]
    assert intake["status"] == "awaiting_documents" and intake["missing_pieces"] == ["quote"] and intake["reminder_count"] == 1
    assert [rule["state"] for rule in intake["rules"] if rule["rule"] == "R3"] == ["skipped"]
    dossier = intake["dossier_id"]
    assert client.post(f"/api/intake/{dossier}/no-response").json()["reminder_count"] == 2
    assert client.post(f"/api/intake/{dossier}/documents", files={"quote": ("q.pdf", b"pas un pdf")}).status_code == 422
    quote = (folder / case["name"] / case["followup"]["quote"]).read_bytes()
    done = client.post(f"/api/intake/{dossier}/documents", files={"quote": ("quote.pdf", quote, "application/pdf")}).json()
    assert done["status"] == "ready_for_analysis" and done["triggered_rules"] == ["R9"]
    assert client.post(f"/api/intake/{dossier}/no-response").status_code == 409


def test_box2_sensitive_case_needs_validator(demo) -> None:
    client, folder, cases = demo
    case = cases["intake_devis_autre_societe"]
    view = start(client, folder, case)
    url = f"/api/applications/{view['application_id']}"
    answer(client, folder, case, client.post(f"{url}/send").json()["token"])
    intake = client.get(url).json()["intake"]
    assert intake["status"] == "pending_human_review" and intake["triggered_rules"] == ["R7"]
    dossier = intake["dossier_id"]
    assert client.post(f"/api/intake/{dossier}/decision", json={"reviewer_id": "v", "approve": True, "justification": " "}).status_code == 409
    final = client.post(f"/api/intake/{dossier}/decision", json={"reviewer_id": "v", "approve": True, "justification": "Devis vérifié"}).json()
    assert final["status"] == "ready_for_analysis" and final["decisions"][-1]["type"] == "human_approve"
    assert client.get("/api/intake/INCONNU").status_code == 404


def test_foc_through_analysis_and_committee(demo) -> None:
    client, folder, cases = demo
    case = cases["startup_foc"]
    view = start(client, folder, case)
    assert view["status"] == "identity_verified"
    url = f"/api/applications/{view['application_id']}"
    answer(client, folder, case, client.post(f"{url}/send").json()["token"])
    result = client.get(url).json()
    assert result["status"] == "ready_for_intake"
    intake = result["intake"]
    assert intake["status"] == "ready_for_analysis"
    dossier = intake["dossier_id"]
    assert client.post(f"/api/analysis/{dossier}/decision", json={"reviewer_id": "c", "approve": True, "justification": "x"}).status_code == 409
    analysed = client.post(f"/api/analysis/{dossier}").json()
    # Analyse puis, aussitôt, contrôle de conformité : aucune alerte, une condition (art. 6, montant > 30 000 €).
    assert analysed["status"] == "compliance_cleared" and analysed["analysis"]["score"] == 86
    assert [(f["kind"], f["code"]) for f in analysed["compliance"]["findings"]] == [("condition", "EXPENSE_PROOF_REQUIRED")]
    assert analysed["compliance"]["rag_method"] == "lexical:tfidf" and analysed["compliance"]["findings"][0]["rag_hit"]
    assert analysed["analysis"]["recommendation"] == "favorable" and analysed["analysis"]["note"]["source"] == "llm"
    assert client.post(f"/api/analysis/{dossier}").status_code == 409
    final = client.post(f"/api/analysis/{dossier}/decision", json={"reviewer_id": "comite", "approve": True, "justification": "Dossier solide"}).json()
    assert final["status"] == "approved" and final["decisions"][-1]["type"] == "human_approve"
    assert client.get("/api/config").json()["llm"] == {"available": True, "model": "fake-llm"}


def test_sanctioned_organization_is_frozen_after_the_analysis(demo) -> None:
    client, folder, cases = demo
    case = cases["conformite_sanction"]
    assert case["expected_compliance"] == "compliance_hold"
    view = start(client, folder, case)
    url = f"/api/applications/{view['application_id']}"
    answer(client, folder, case, client.post(f"{url}/send").json()["token"])
    intake = client.get(url).json()["intake"]
    assert intake["status"] == "ready_for_analysis" and intake["triggered_rules"] == ["R9"]
    dossier = intake["dossier_id"]
    frozen = client.post(f"/api/analysis/{dossier}").json()
    assert frozen["status"] == "compliance_hold" and frozen["compliance"]["frozen"]
    alerts = [f for f in frozen["compliance"]["findings"] if f["kind"] == "alert"]
    assert [(f["code"], f["article"], f["sanction"]["entry_id"]) for f in alerts] == [("SANCTIONS_EXACT", "Art. 2", "SANC-FICT-001")]
    assert len(frozen["compliance"]["subjects"]) == 4  # organisation, dirigeant, demandeur, 1 bénéficiaire effectif
    assert all(item["delivery"] == "simulated" for item in frozen["outbox"]) and not any("sanction" in item["body"].lower() for item in frozen["outbox"])
    decision = {"reviewer_id": "comite", "approve": True, "justification": "x"}
    assert client.post(f"/api/analysis/{dossier}/decision", json=decision).status_code == 409  # gelé : pas de comité
    lifted = client.post(f"/api/compliance/{dossier}/review", json={"reviewer_id": "conf-1", "approve": True, "justification": "Faux positif vérifié"}).json()
    assert lifted["status"] == "compliance_cleared"
    assert client.post(f"/api/analysis/{dossier}/decision", json=decision | {"reviewer_id": "conf-1"}).status_code == 409  # art. 8
    final = client.post(f"/api/analysis/{dossier}/decision", json=decision | {"justification": "Accordé"}).json()
    assert final["status"] == "approved"

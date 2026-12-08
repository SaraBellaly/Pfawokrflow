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
    generate_samples(folder, TODAY, {"cin_valide", "piece_expiree", "fiscal_non_regulier", "intake_devis_manquant", "intake_devis_autre_societe", "startup_foc"})
    app = create_demo_app(folder, ocr=RapidOcrEngine(), face=HogFaceEngine(), clock=lambda: NOW, today=TODAY, llm=FakeLlm())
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
    handoff = client.post(f"/api/applications/{view['application_id']}/handoff").json()
    assert handoff["dossier"]["status"] == "submitted"
    assert handoff["intake"]["status"] == "ready_for_analysis" and handoff["intake"]["triggered_rules"] == ["R9"]
    assert client.post(f"/api/applications/{view['application_id']}/handoff").status_code == 409


def test_expired_cin_stops_until_human_review(demo) -> None:
    client, folder, cases = demo
    view = start(client, folder, cases["piece_expiree"])
    url = f"/api/applications/{view['application_id']}"
    assert view["status"] == "identity_review" and "DOCUMENT_EXPIRED" in {item["code"] for item in view["identity"]["issues"]}
    assert client.post(f"{url}/send").status_code == 409
    reviewed = client.post(f"{url}/identity-review", json={"reviewer_id": "validateur", "justification": "Cas de test"})
    assert reviewed.json()["status"] == "identity_verified" and client.post(f"{url}/send").status_code == 200


def test_bad_certificate_requires_response_review(demo) -> None:
    client, folder, cases = demo
    case = cases["fiscal_non_regulier"]
    view = start(client, folder, case)
    url = f"/api/applications/{view['application_id']}"
    answer(client, folder, case, client.post(f"{url}/send").json()["token"])
    result = client.get(url).json()
    assert result["status"] == "response_review" and [item["code"] for item in result["form"]["issues"]] == ["TAX_NOT_REGULAR"]
    assert client.post(f"{url}/handoff").status_code == 409
    assert client.post(f"{url}/response-review", json={"reviewer_id": "validateur", "justification": "Cas de test"}).json()["status"] == "ready_for_intake"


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
    assert client.get(url).json()["status"] == "response_review"
    client.post(f"{url}/response-review", json={"reviewer_id": "validateur", "justification": "Devis attendu en Box 2"})
    intake = client.post(f"{url}/handoff").json()["intake"]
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
    intake = client.post(f"{url}/handoff").json()["intake"]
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
    assert client.get(url).json()["status"] == "ready_for_intake"
    intake = client.post(f"{url}/handoff").json()["intake"]
    assert intake["status"] == "ready_for_analysis"
    dossier = intake["dossier_id"]
    assert client.post(f"/api/analysis/{dossier}/decision", json={"reviewer_id": "c", "approve": True, "justification": "x"}).status_code == 409
    analysed = client.post(f"/api/analysis/{dossier}").json()
    assert analysed["status"] == "analyzed" and analysed["analysis"]["score"] == 86
    assert analysed["analysis"]["recommendation"] == "favorable" and analysed["analysis"]["note"]["source"] == "llm"
    assert client.post(f"/api/analysis/{dossier}").status_code == 409
    final = client.post(f"/api/analysis/{dossier}/decision", json={"reviewer_id": "comite", "approve": True, "justification": "Dossier solide"}).json()
    assert final["status"] == "approved" and final["decisions"][-1]["type"] == "human_approve"
    assert client.get("/api/config").json()["llm"] == {"available": True, "model": "fake-llm"}

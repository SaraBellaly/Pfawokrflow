"""Application locale pour dérouler la Box 1 avec des documents synthétiques."""

from __future__ import annotations

import io
import json
import secrets
import threading
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from box1.certificates import InMemoryCertificateRegistry
from box1.face import HogFaceEngine
from box1.face_real import FaceModelsMissing, OpenCvFaceEngine
from box1.funds import load_fund
from box1.models import Applicant
from box1.ocr import OcrEngine, RapidOcrEngine
from box1.portal import PortalTokens, create_portal_router
from box1.samples import SAMPLES_VERSION, generate_samples
from box1.service import ApplicationCase, Box1Error, Box1Service
from analysis.agent import AnalysisAgent, AnalysisError, AnalysisReport
from analysis.llm import OllamaClient
from box2.intake import IntakeAgent, IntakeCase, IntakeError
from compliance.agent import ComplianceAgent, ComplianceError, ComplianceReport, kyc_from_box1
from compliance.policy import load_prior_beneficiaries
from compliance.rag import OllamaEmbedder, PolicyIndex, load_policy
from compliance.screening import load_sanctions_list
from core.models import PieceType

SENSITIVE_LIST = Path(__file__).resolve().parents[2] / "fixtures" / "dossiers" / "_sensitive_list.json"
RULES = {
    "R1": "Client sur la liste sensible", "R2": "Pays hors périmètre", "R3": "Montant > 50 000 €", "R4": "Pièce manquante (relance)",
    "R5": "Pièce manquante après 2 relances", "R6": "Pièce illisible", "R7": "Incohérence bilan / devis", "R9": "Dossier simple",
}
FIELD_LABELS = {
    "company_name": "Raison sociale", "fiscal_year": "Exercice", "revenue": "Chiffre d'affaires", "net_income": "Résultat net",
    "total_equity": "Capitaux propres", "total_debt": "Total des dettes", "supplier_name": "Fournisseur", "client_name": "Client",
    "quote_number": "N° de devis", "quote_date": "Date", "total_amount_excl_tax": "Total HT", "total_amount_incl_tax": "Total TTC",
    "full_name": "Nom complet", "document_number": "N° de pièce", "birth_date": "Naissance", "expiry_date": "Expiration", "nationality": "Nationalité",
}


def analysis_view(report: AnalysisReport | None) -> dict | None:
    if report is None:
        return None
    card, note = report.card, report.note
    return {"grid_version": card.grid_version, "score": card.score, "max_score": card.max_score, "recommendation": card.recommendation,
            "criteria": [{"key": item.key, "label": item.label, "display": item.display, "points": item.points, "max_points": item.max_points,
                          "comment": item.comment} for item in card.criteria],
            "note": {"summary": note.summary, "strengths": note.strengths, "concerns": note.concerns, "source": note.source,
                     "status": note.status, "model": note.model, "seconds": note.seconds, "rejected_numbers": note.rejected_numbers}}


def compliance_view(report: ComplianceReport | None) -> dict | None:
    if report is None:
        return None

    def finding(item) -> dict:
        alert = item.sanction
        return {"kind": item.kind.value, "code": item.code, "article": item.article_id, "level": item.level.value if item.level else None,
                "message": item.message, "rag_hit": item.rag_hit,
                "sources": [{"article": source.article_id, "title": source.title, "excerpt": source.excerpt, "score": source.score} for source in item.sources],
                "sanction": {"entry_id": alert.entry_id, "listed_name": alert.listed_name, "program": alert.program, "match": alert.match.value,
                             "score": alert.score} if alert and alert.entry_id else None}

    return {"sanctions_list": report.sanctions_list, "sanctions_sha256": report.sanctions_sha256[:12], "policy": report.policy,
            "policy_sha256": report.policy_sha256[:12], "rag_method": report.rag_method, "frozen": report.frozen,
            "subjects": [item.label for item in report.subjects], "findings": [finding(item) for item in report.findings]}


class IntakeDecisionRequest(BaseModel):
    reviewer_id: str
    approve: bool
    justification: str


def intake_view(case: IntakeCase) -> dict:
    outcome = case.outcome
    hits = {}
    for hit in outcome.hits if outcome else []:
        hits.setdefault(hit.rule, []).append(hit.message)
    waiting = outcome is not None and outcome.routing is None
    rules = [{"rule": rule, "label": label, "state": "triggered" if rule in hits else ("skipped" if waiting and rule != "R4" else "clear"),
              "messages": hits.get(rule, [])} for rule, label in RULES.items()]
    dossier = case.dossier
    return {"dossier_id": dossier.dossier_id, "status": dossier.status.value, "routing": outcome.routing.value if outcome and outcome.routing else None,
            "triggered_rules": outcome.triggered_rules if outcome else [], "rules": rules, "reminder_count": dossier.reminder_count,
            "missing_pieces": [item.value for item in outcome.missing_pieces] if outcome else [],
            "pieces": [{"piece_id": piece.piece_id, "piece_type": piece.piece_type.value, "ocr_status": piece.ocr_status.value,
                        "fields": [{"name": item.name, "label": FIELD_LABELS.get(item.name, item.name), "value": item.value,
                                    "confidence": item.confidence} for item in piece.extracted_fields]} for piece in dossier.pieces],
            "decisions": [{"type": item.decision_type.value, "author": item.author_id, "author_type": item.author_type.value,
                           "justification": item.justification, "rules": item.triggered_rules, "at": item.decided_at.isoformat()} for item in case.decisions],
            "outbox": case.outbox,
            "audit": [{"sequence": item.sequence, "event_type": item.event_type.value, "hash": item.current_hash[:12]} for item in case.audit]}

MAX_IMAGE_BYTES = 15 * 1024 * 1024
MAX_FRAMES = 12


class ReviewRequest(BaseModel):
    reviewer_id: str
    justification: str
    corrections: dict[str, str] = {}


class LockedOcr:
    def __init__(self, engine: OcrEngine) -> None:
        self.name, self._engine, self._lock = engine.name, engine, threading.Lock()

    def read(self, image):
        with self._lock:
            return self._engine.read(image)

    def read_line(self, image):
        with self._lock:
            return self._engine.read_line(image)


def case_view(case: ApplicationCase) -> dict:
    return {"application_id": case.application_id, "status": case.status.value, "applicant": case.applicant.model_dump(mode="json"),
            "fund": {"name": case.fund.fund_name, "program": case.fund.program_name,
                     "required_documents": [item.model_dump() for item in case.fund.required_documents],
                     "form_fields": [item.model_dump() for item in case.fund.form_fields]},
            "identity": case.identity.model_dump(mode="json"), "face": case.face.model_dump(mode="json"),
            "package": sorted(case.package), "outbox": case.outbox,
            "form": case.form.model_dump(mode="json") if case.form else None,
            "audit": [{"sequence": item.sequence, "event_type": item.event_type.value, "hash": item.current_hash[:12]} for item in case.audit]}


async def _image(upload: UploadFile) -> Image.Image:
    content = await upload.read(MAX_IMAGE_BYTES + 1)
    if len(content) > MAX_IMAGE_BYTES:
        raise HTTPException(413, f"Image trop volumineuse : {upload.filename}")
    try:
        image = Image.open(io.BytesIO(content))
        image.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise HTTPException(422, f"Image illisible : {upload.filename}") from exc
    image = image.convert("RGB")
    if max(image.size) > 2400:
        image.thumbnail((2400, 2400), Image.Resampling.LANCZOS)
    return image


def create_demo_app(samples_dir: Path, *, ocr: OcrEngine | None = None, face: HogFaceEngine | None = None,
                    clock: Callable[[], datetime] | None = None, today: date | None = None,
                    real_face: OpenCvFaceEngine | None | bool = True, llm=True, embedder=True) -> FastAPI:
    manifest_path = samples_dir / "manifest.json"
    current_day = today or date.today()
    if not manifest_path.exists() or json.loads(manifest_path.read_text(encoding="utf-8")).get("version") != SAMPLES_VERSION \
            or json.loads(manifest_path.read_text(encoding="utf-8"))["generated_on"] != current_day.isoformat():
        generate_samples(samples_dir, current_day)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    cases = {item["name"]: item for item in manifest["cases"]}
    registry = InMemoryCertificateRegistry(json.loads((samples_dir / "registre_attestations.json").read_text(encoding="utf-8")))
    real_error = None
    if real_face is True:
        try:
            real_face = OpenCvFaceEngine()
        except (FaceModelsMissing, ImportError) as exc:
            real_face, real_error = None, str(exc)
    service = Box1Service(load_fund(), LockedOcr(ocr or RapidOcrEngine()), face or HogFaceEngine(), registry,
                          PortalTokens(secrets.token_urlsafe(48)), portal_base_url="/box1/portal",
                          clock=clock or (lambda: datetime.now(timezone.utc)), real_face=real_face or None)
    def thresholds(engine) -> dict | None:
        return None if engine is None else {"face_match": engine.match_threshold, "face_review": engine.review_threshold,
                                            "liveness": engine.liveness_threshold, "engine": engine.name}

    engines = {"synthetic": thresholds(service.face_engine), "real": thresholds(service.real_face_engine)}

    intake = IntakeAgent(LockedOcr(service.ocr) if not isinstance(service.ocr, LockedOcr) else service.ocr,
                         json.loads(SENSITIVE_LIST.read_text(encoding="utf-8"))["entries"], clock=service.clock)

    def open_intake(case: ApplicationCase) -> None:
        """Documents validés par la Box 1 : le dossier part aussitôt à l'agent Intake, sans clic ni validateur."""
        client, dossier = case.handoff
        intake.open_case(client, dossier, service.intake_files(case.application_id), list(case.audit))

    service.on_handoff = open_intake

    def view(case: ApplicationCase) -> dict:
        handoff = None
        if case.handoff is not None:
            client, dossier = case.handoff
            handoff = {"client": client.model_dump(mode="json"), "dossier": dossier.model_dump(mode="json")}
        opened = intake.cases.get(case.application_id)
        return case_view(case) | {"mode": case.mode, "thresholds": engines[case.mode], "handoff": handoff,
                                  "intake": full_view(case.application_id) if opened else None}
    if llm is True:
        client = OllamaClient()
        llm = client if client.available() else None
    analysis = AnalysisAgent(llm or None, clock=service.clock)
    if embedder is True:  # embeddings Ollama si le modèle est installé, sinon recherche par mots
        local = OllamaEmbedder()
        embedder = local if local.available() else None
    compliance = ComplianceAgent(load_sanctions_list(), PolicyIndex(load_policy(), embedder or None),
                                 load_prior_beneficiaries(), clock=service.clock)

    def full_view(dossier_id: str) -> dict:
        return intake_view(intake.cases[dossier_id]) | {"analysis": analysis_view(analysis.reports.get(dossier_id)),
                                                        "compliance": compliance_view(compliance.reports.get(dossier_id))}
    app = FastAPI(title="Démo Box 1", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
    app.state.service = service
    app.include_router(create_portal_router(service))

    @app.exception_handler(AnalysisError)
    async def analysis_error(_: Request, exc: AnalysisError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(ComplianceError)
    async def compliance_error(_: Request, exc: ComplianceError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(IntakeError)
    async def intake_error(_: Request, exc: IntakeError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(Box1Error)
    async def box1_error(_: Request, exc: Box1Error) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=409)

    def get_case(application_id: str) -> ApplicationCase:
        if application_id not in service.cases:
            raise HTTPException(404, "Dossier inconnu.")
        return service.cases[application_id]

    @app.middleware("http")
    async def no_store(request: Request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/", response_class=HTMLResponse)
    def home() -> str:
        return (Path(__file__).with_name("demo.html")).read_text(encoding="utf-8")

    @app.get("/api/config")
    def config() -> dict:
        return {"real_mode_available": service.real_face_engine is not None, "real_mode_error": real_error, "engines": engines,
                "llm": {"available": analysis.llm is not None, "model": getattr(analysis.llm, "model", None)},
                "rag": compliance.index.method}

    @app.get("/api/samples")
    def samples() -> dict:
        return {"generated_on": manifest["generated_on"], "folder": str(samples_dir), "cases": manifest["cases"]}

    @app.get("/api/samples/{name}/{path:path}")
    def sample_file(name: str, path: str) -> FileResponse:
        case = cases.get(name)
        allowed = {case["applicant"], case["document"], case["selfie"], *case["frames"], *case["response"].values(),
                   *case.get("followup", {}).values()} if case else set()
        if path not in allowed:
            raise HTTPException(404, "Fichier inconnu.")
        return FileResponse(samples_dir / name / path)

    @app.post("/api/applications")
    async def create_application(applicant: str = Form(...), document: UploadFile = File(...), selfie: UploadFile = File(...),
                                 frames: list[UploadFile] = File(...), mode: str = Form("synthetic"),
                                 document_back: UploadFile | None = File(None)) -> dict:
        if mode not in ("synthetic", "real"):
            raise HTTPException(422, "Mode inconnu.")
        try:
            declared = Applicant.model_validate_json(applicant)
        except ValidationError as exc:
            raise HTTPException(422, "Identité du demandeur invalide.") from exc
        if not 4 <= len(frames) <= MAX_FRAMES:
            raise HTTPException(422, f"Déposer entre 4 et {MAX_FRAMES} images de vivacité.")
        ordered = sorted(frames, key=lambda item: item.filename or "")
        images = [await _image(item) for item in ordered]
        back = await _image(document_back) if document_back is not None and document_back.filename else None
        case = service.start_application(f"APP-{uuid.uuid4().hex[:12].upper()}", declared, await _image(document), await _image(selfie), images,
                                         document_back=back, mode=mode)
        return view(case)

    @app.get("/api/applications/{application_id}")
    def read_application(application_id: str) -> dict:
        return view(get_case(application_id))

    @app.post("/api/applications/{application_id}/identity-review")
    def identity_review(application_id: str, body: ReviewRequest) -> dict:
        get_case(application_id)
        return view(service.approve_identity(application_id, body.reviewer_id, body.justification))

    @app.post("/api/applications/{application_id}/send")
    def send(application_id: str) -> dict:
        get_case(application_id)
        token = service.send_documents(application_id)
        return {"token": token, "case": view(service.cases[application_id])}

    @app.get("/api/applications/{application_id}/final-form.pdf")
    def final_form(application_id: str) -> Response:
        case = get_case(application_id)
        if case.final_form_pdf is None:
            raise HTTPException(404, "Formulaire non disponible.")
        return Response(case.final_form_pdf, media_type="application/pdf", headers={"Content-Disposition": 'inline; filename="formulaire_demande.pdf"'})

    def get_intake(dossier_id: str) -> str:
        if dossier_id not in intake.cases:
            raise HTTPException(404, "Dossier Intake inconnu.")
        return dossier_id

    @app.get("/api/intake/{dossier_id}")
    def read_intake(dossier_id: str) -> dict:
        return full_view(get_intake(dossier_id))

    @app.post("/api/intake/{dossier_id}/no-response")
    def no_response(dossier_id: str) -> dict:
        get_intake(dossier_id)
        if intake.cases[dossier_id].dossier.status.value != "awaiting_documents":
            raise HTTPException(409, "Aucune pièce n'est attendue.")
        return intake_view(intake.process(dossier_id))

    @app.post("/api/intake/{dossier_id}/documents")
    async def intake_documents(dossier_id: str, request: Request) -> dict:
        get_intake(dossier_id)
        form = await request.form()
        documents: dict[PieceType, bytes] = {}
        for key, value in form.multi_items():
            if key not in ("balance_sheet", "quote") or isinstance(value, str):
                raise HTTPException(422, f"Champ non attendu : {key}")
            content = await value.read(10 * 1024 * 1024 + 1)
            if len(content) > 10 * 1024 * 1024 or not content.startswith(b"%PDF-"):
                raise HTTPException(422, f"{key} doit être un PDF de moins de 10 Mo.")
            documents[PieceType(key)] = content
        if not documents:
            raise HTTPException(422, "Aucune pièce déposée.")
        return intake_view(intake.add_documents(dossier_id, documents))

    @app.post("/api/analysis/{dossier_id}")
    def run_analysis(dossier_id: str) -> dict:
        get_intake(dossier_id)
        application = service.cases.get(dossier_id)
        values = {item.name: item.value for item in application.form.values} if application and application.form else {}
        case = intake.cases[dossier_id]
        analysis.analyse(case, values)
        # Aussitôt après l'analyse, sans clic : contrôle de conformité (KYC, bénéficiaires effectifs, sanctions, politique).
        compliance.check(case, values, kyc_from_box1(application) if application else None, application.applicant if application else None)
        return full_view(dossier_id)

    @app.post("/api/compliance/{dossier_id}/review")
    def compliance_review(dossier_id: str, body: IntakeDecisionRequest) -> dict:
        get_intake(dossier_id)
        compliance.review(intake.cases[dossier_id], body.reviewer_id, body.approve, body.justification)
        return full_view(dossier_id)

    @app.post("/api/analysis/{dossier_id}/decision")
    def committee(dossier_id: str, body: IntakeDecisionRequest) -> dict:
        get_intake(dossier_id)
        analysis.committee_decision(intake.cases[dossier_id], body.reviewer_id, body.approve, body.justification)
        return full_view(dossier_id)

    @app.post("/api/intake/{dossier_id}/decision")
    def intake_decision(dossier_id: str, body: IntakeDecisionRequest) -> dict:
        get_intake(dossier_id)
        return intake_view(intake.human_decision(dossier_id, body.reviewer_id, body.approve, body.justification))

    return app

"""Jetons du portail client et routes FastAPI associées."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request, Response


class InvalidPortalToken(Exception):
    pass


class PortalTokens:
    def __init__(self, secret: str) -> None:
        if len(secret) < 32:
            raise ValueError("le secret du portail doit contenir au moins 32 caractères")
        self._secret = secret.encode()

    def _signature(self, payload: bytes) -> str:
        digest = hmac.new(self._secret, payload, hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()

    def issue(self, application_id: str, expires_at: datetime) -> str:
        data = json.dumps({"application_id": application_id, "expires_at": int(expires_at.timestamp())}, separators=(",", ":")).encode()
        payload = base64.urlsafe_b64encode(data).rstrip(b"=")
        return f"{payload.decode()}.{self._signature(payload)}"

    def verify(self, token: str, now: datetime) -> str:
        try:
            payload, signature = token.split(".", 1)
            if not hmac.compare_digest(signature, self._signature(payload.encode())):
                raise InvalidPortalToken
            data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
            if int(data["expires_at"]) < int(now.timestamp()):
                raise InvalidPortalToken
            return str(data["application_id"])
        except (ValueError, KeyError, TypeError) as exc:
            raise InvalidPortalToken from exc


def create_portal_router(service, max_file_bytes: int = 10 * 1024 * 1024) -> APIRouter:
    from box1.service import ResponseAlreadyReceived

    router = APIRouter(prefix="/box1/portal", tags=["box1"])

    def resolve(token: str):
        try:
            return service.case_from_token(token)
        except InvalidPortalToken as exc:
            raise HTTPException(status_code=401, detail="Lien invalide ou expiré.") from exc

    @router.get("/{token}")
    def portal_summary(token: str) -> dict:
        case = resolve(token)
        return {"application_id": case.application_id, "program": case.fund.program_name, "status": case.status.value,
                "documents_to_download": sorted(case.package), "documents_to_upload": [
                    {"document_id": item.document_id, "label": item.label} for item in case.fund.required_documents]}

    @router.get("/{token}/documents/{name}")
    def download(token: str, name: str) -> Response:
        case = resolve(token)
        if name not in case.package:
            raise HTTPException(status_code=404, detail="Document inconnu.")
        return Response(case.package[name], media_type="application/pdf")

    @router.post("/{token}/response")
    async def upload(token: str, request: Request) -> dict:
        case = resolve(token)
        allowed = {item.document_id for item in case.fund.required_documents}
        form = await request.form()
        files: dict[str, bytes] = {}
        for key, value in form.multi_items():
            if key not in allowed or isinstance(value, str):
                raise HTTPException(status_code=422, detail=f"Champ non attendu : {key}")
            content = await value.read(max_file_bytes + 1)
            if len(content) > max_file_bytes:
                raise HTTPException(status_code=413, detail="Fichier trop volumineux.")
            if not content.startswith(b"%PDF-"):
                raise HTTPException(status_code=422, detail=f"{key} doit être un PDF.")
            files[key] = content
        try:
            result = service.receive_response(case.application_id, files)
        except ResponseAlreadyReceived as exc:
            raise HTTPException(status_code=409, detail="Une réponse a déjà été déposée.") from exc
        return {"status": result.status.value, "issues": [issue.code for issue in result.form.issues]}

    return router

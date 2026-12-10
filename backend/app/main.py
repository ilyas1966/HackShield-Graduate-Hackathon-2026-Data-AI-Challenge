"""Local FastAPI interface for VeriClaim."""

import logging
from typing import Annotated

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import ValidationError
from starlette.requests import Request

from vericlaim.decision import decide
from vericlaim.errors import ClaimError

from .config import Settings
from .schemas import Analysis, Case, Decision, Letter, Store, Submission
from .services.claims import ClaimService, MissingCase, NotAnalyzed
from .services.letters import render_letter

logger = logging.getLogger("vericlaim.api")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.load()
    service = ClaimService(settings)
    api = FastAPI(title="VeriClaim", version="0.1.0")
    api.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.origins),
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )

    @api.middleware("http")
    async def limit_upload(request: Request, call_next):
        if request.method == "POST":
            origin = request.headers.get("origin")
            if (
                origin
                and origin not in settings.origins
                and origin != str(request.base_url).rstrip("/")
            ):
                return JSONResponse(
                    {"detail": "Origin is not allowed."}, status_code=403
                )
            if request.url.path == "/api/claims":
                size = request.headers.get("content-length", "")
                if (
                    not size.isdecimal()
                    or int(size) > settings.max_request
                    or request.headers.get("transfer-encoding")
                ):
                    return JSONResponse(
                        {"detail": "A bounded multipart upload is required."},
                        status_code=413,
                    )
        return await call_next(request)

    @api.exception_handler(ClaimError)
    async def claim_error(request, exc):
        logger.info("claim_processing_error", extra={"error_code": exc.code})
        return JSONResponse({"code": exc.code, "detail": str(exc)}, status_code=422)

    @api.exception_handler(MissingCase)
    async def missing(request, exc):
        return JSONResponse({"detail": "Claim not found."}, status_code=404)

    @api.exception_handler(NotAnalyzed)
    async def pending(request, exc):
        return JSONResponse({"detail": "Analyze this claim first."}, status_code=409)

    @api.get("/api/claims", response_model=list[Case])
    def list_claims():
        return service.list_cases()

    @api.post("/api/claims", response_model=Case, status_code=201)
    def submit(
        dossier: Annotated[str, Form()],
        files: Annotated[list[UploadFile] | None, File()] = None,
    ):
        try:
            form = Submission.model_validate_json(dossier)
        except ValidationError as error:
            raise HTTPException(
                422, "Invalid dossier: " + error.errors(include_input=False)[0]["msg"]
            ) from error
        return service.submit(
            form, [(upload.filename or "", upload.file) for upload in files or []]
        )

    @api.post(
        "/api/claims/{key}/analysis",
        response_model=Analysis,
        response_model_exclude_none=True,
    )
    def analyze(key: str):
        result = service.analyze(key)
        Analysis.model_validate(result)
        # Preserve exact evidence types in canonical hashes during JSON round trips.
        return JSONResponse(result)

    @api.get(
        "/api/claims/{key}/decision",
        response_model=Decision,
        response_model_exclude_none=True,
    )
    def decision(key: str):
        return decide(service.store(key))

    @api.get("/api/claims/{key}/evidence", response_model=Store)
    def evidence(key: str):
        store = service.store(key)
        Store.model_validate(store)
        return JSONResponse(store)

    @api.get("/api/claims/{key}/letter", response_model=Letter)
    def letter(key: str):
        return render_letter(service.store(key))

    @api.get("/api/claims/{key}/letter/download", response_class=PlainTextResponse)
    def download(key: str):
        result = render_letter(service.store(key))
        return PlainTextResponse(
            result.body,
            headers={
                "Content-Disposition": f'attachment; filename="decision-{key}.txt"'
            },
        )

    return api


app = create_app()

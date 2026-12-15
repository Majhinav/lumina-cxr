from __future__ import annotations

import os
import re
import secrets
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any, Literal

import bcrypt
from bson import ObjectId
from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
    status,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field, field_validator
from pymongo import ASCENDING, DESCENDING
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError, PyMongoError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.sessions import SessionMiddleware

from database import create_mongo_client, get_database
from doctor_guidance import generate_pneumonia_guidance, load_doctors
from inference import MAX_UPLOAD_BYTES, predict_uploaded_file
from inference import UploadValidationError
from medical_content import education_for_label
from consult import router as consult_router
from report_pdf import create_scan_pdf


SESSION_SECRET = os.getenv("SESSION_SECRET", "")
if len(SESSION_SECRET) < 32 or SESSION_SECRET.startswith("replace-"):
    raise RuntimeError(
        "Set SESSION_SECRET in .env to a random value of at least 32 characters."
    )

SESSION_MAX_AGE_SECONDS = 8 * 60 * 60
SCAN_STORAGE_DIR = Path(
    os.getenv(
        "SCAN_STORAGE_DIR",
        str(Path(__file__).resolve().parent / "data/private/scans"),
    )
).expanduser().resolve()
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@asynccontextmanager
async def lifespan(application: FastAPI):
    mongo_client = create_mongo_client()
    try:
        mongo_client.admin.command("ping")
    except PyMongoError as exc:
        mongo_client.close()
        raise RuntimeError("Could not connect to the configured MongoDB.") from exc

    database = get_database(mongo_client)
    database["users"].create_index(
        [("email", ASCENDING)], unique=True, name="users_email_unique"
    )
    database["scans"].create_index(
        [("user_id", ASCENDING), ("created_at", DESCENDING)],
        name="scans_by_user_and_date",
    )
    database["verification_requests"].create_index(
        [("user_id", ASCENDING), ("created_at", DESCENDING)],
        name="verification_requests_by_user",
    )
    database["verification_requests"].create_index(
        [("scan_id", ASCENDING)], name="verification_requests_by_scan"
    )
    application.state.mongo_client = mongo_client
    application.state.database = database
    try:
        yield
    finally:
        mongo_client.close()


api_app = FastAPI(title="Lumina CXR API", lifespan=lifespan)
api_app.include_router(consult_router)
api_app.add_middleware(
    SessionMiddleware,
    secret_key=SESSION_SECRET,
    session_cookie="lumina_session",
    max_age=SESSION_MAX_AGE_SECONDS,
    same_site="lax",
    https_only=True,
)


@api_app.exception_handler(RequestValidationError)
async def validation_error_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    safe_errors = [
        {"loc": error["loc"], "msg": error["msg"], "type": error["type"]}
        for error in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content={"detail": safe_errors, "path": request.url.path},
    )


class Credentials(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(min_length=1, max_length=72)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not EMAIL_PATTERN.fullmatch(normalized):
            raise ValueError("Enter a valid email address.")
        return normalized

    @field_validator("password")
    @classmethod
    def fit_bcrypt_limit(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Password must be no more than 72 UTF-8 bytes.")
        return value


class RegisterPayload(Credentials):
    name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=12, max_length=72)

    @field_validator("name")
    @classmethod
    def trim_name(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Name must not be blank.")
        return normalized


class VerificationNotePayload(BaseModel):
    external_report: str = Field(min_length=10, max_length=5000)

    @field_validator("external_report")
    @classmethod
    def trim_external_report(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Enter the clinician's note.")
        return normalized


class VerificationReviewPayload(BaseModel):
    status: Literal["verified_confirmed", "verified_overridden"]
    reviewer_note: str = Field(min_length=10, max_length=5000)

    @field_validator("reviewer_note")
    @classmethod
    def trim_reviewer_note(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Enter the reviewer's note.")
        return normalized


def get_database_dependency(request: Request) -> Database:
    return request.app.state.database


def require_csrf(request: Request) -> None:
    expected = request.session.get("csrf_token")
    provided = request.headers.get("x-csrf-token")
    if (
        not isinstance(expected, str)
        or not isinstance(provided, str)
        or not secrets.compare_digest(expected, provided)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing or invalid CSRF token.",
        )


def current_user(
    request: Request,
    database: Annotated[Database, Depends(get_database_dependency)],
) -> dict[str, Any]:
    user_id = request.session.get("user_id")
    if not isinstance(user_id, str) or not ObjectId.is_valid(user_id):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required."
        )
    user = database["users"].find_one({"_id": ObjectId(user_id)})
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required."
        )
    return user


def _utc_iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _public_user(user: dict[str, Any]) -> dict[str, str]:
    return {
        "id": str(user["_id"]),
        "name": user["name"],
        "email": user["email"],
        "created_at": _utc_iso(user["created_at"]),
    }


def _start_session(request: Request, user_id: ObjectId) -> str:
    request.session.clear()
    csrf_token = secrets.token_urlsafe(32)
    request.session["user_id"] = str(user_id)
    request.session["csrf_token"] = csrf_token
    return csrf_token


def _user_scan_record(scan: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(scan["_id"]),
        "original_filename": scan["original_filename"],
        "prediction": scan["prediction"],
        "scores": scan["scores"],
        "findings": scan["findings"],
        "model_version": scan["model_version"],
        "verification_status": scan["verification_status"],
        "created_at": _utc_iso(scan["created_at"]),
        "warnings": scan.get("warnings", []),
        "image_url": f"/api/scans/{scan['_id']}/image",
    }


def _private_storage_path(scan: dict[str, Any]) -> Path:
    path = Path(scan["image_storage_path"]).resolve()
    if not path.is_relative_to(SCAN_STORAGE_DIR) or path == SCAN_STORAGE_DIR:
        raise RuntimeError("Stored image path is outside the private storage directory.")
    return path


@api_app.get("/api/auth/csrf")
def issue_csrf_token(request: Request) -> dict[str, str]:
    csrf_token = request.session.get("csrf_token")
    if not isinstance(csrf_token, str):
        csrf_token = secrets.token_urlsafe(32)
        request.session["csrf_token"] = csrf_token
    return {"csrf_token": csrf_token}


@api_app.post("/api/auth/register", status_code=status.HTTP_201_CREATED)
def register(
    payload: RegisterPayload,
    request: Request,
    database: Annotated[Database, Depends(get_database_dependency)],
    _: Annotated[None, Depends(require_csrf)],
) -> dict[str, Any]:
    user = {
        "name": payload.name,
        "email": payload.email,
        "password_hash": bcrypt.hashpw(
            payload.password.encode("utf-8"), bcrypt.gensalt(rounds=12)
        ).decode("ascii"),
        "created_at": datetime.now(timezone.utc),
    }
    try:
        inserted = database["users"].insert_one(user)
    except DuplicateKeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with that email already exists.",
        ) from exc

    user["_id"] = inserted.inserted_id
    csrf_token = _start_session(request, inserted.inserted_id)
    return {"user": _public_user(user), "csrf_token": csrf_token}


@api_app.post("/api/auth/login")
def login(
    payload: Credentials,
    request: Request,
    database: Annotated[Database, Depends(get_database_dependency)],
    _: Annotated[None, Depends(require_csrf)],
) -> dict[str, Any]:
    user = database["users"].find_one({"email": payload.email})
    password_matches = (
        user is not None
        and bcrypt.checkpw(
            payload.password.encode("utf-8"), user["password_hash"].encode("ascii")
        )
    )
    if not password_matches or user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    csrf_token = _start_session(request, user["_id"])
    return {"user": _public_user(user), "csrf_token": csrf_token}


@api_app.post(
    "/api/auth/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(current_user), Depends(require_csrf)],
)
def logout(request: Request) -> Response:
    request.session.clear()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@api_app.get("/api/auth/me")
def read_current_user(
    user: Annotated[dict[str, Any], Depends(current_user)],
) -> dict[str, str]:
    return _public_user(user)


def _storage_root() -> Path:
    SCAN_STORAGE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(SCAN_STORAGE_DIR, 0o700)
    return SCAN_STORAGE_DIR


def _safe_original_filename(filename: str | None) -> str:
    if not filename:
        return "uploaded-image"
    return Path(filename.replace("\\", "/")).name[:255]


async def _write_upload(file: UploadFile, destination: Path) -> int:
    total_bytes = 0
    with destination.open("xb") as output:
        while chunk := await file.read(1024 * 1024):
            total_bytes += len(chunk)
            if total_bytes > MAX_UPLOAD_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    detail="Upload exceeds the configured size limit.",
                )
            output.write(chunk)
    return total_bytes


@api_app.post("/api/scans", status_code=status.HTTP_201_CREATED)
async def create_scan(
    file: Annotated[UploadFile, File(...)],
    user: Annotated[dict[str, Any], Depends(current_user)],
    database: Annotated[Database, Depends(get_database_dependency)],
    _: Annotated[None, Depends(require_csrf)],
    user_city: Annotated[str, Form(max_length=100)] = "Bengaluru",
) -> dict[str, Any]:
    original_filename = _safe_original_filename(file.filename)
    suffix = Path(original_filename).suffix.lower()
    if suffix not in {".png", ".jpg", ".jpeg"}:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Only PNG and JPEG images are supported.",
        )

    storage_root = _storage_root()
    temporary_path = storage_root / f".upload-{uuid.uuid4().hex}{suffix}"
    stored_path: Path | None = None
    persisted = False
    try:
        await _write_upload(file, temporary_path)
        try:
            prediction = await run_in_threadpool(
                predict_uploaded_file, temporary_path
            )
        except UploadValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=str(exc)
            ) from exc

        model_score = prediction["scores_per_class"][prediction["label"]]
        findings = education_for_label(prediction["label"], model_score)
        findings["pneumonia_guidance"] = generate_pneumonia_guidance(
            prediction["label"],
            prediction["scores_per_class"],
            user_city=user_city,
        )
        stored_path = storage_root / f"{uuid.uuid4().hex}{suffix}"
        os.replace(temporary_path, stored_path)
        os.chmod(stored_path, 0o600)
        scan = {
            "user_id": user["_id"],
            "original_filename": original_filename,
            "image_storage_path": str(stored_path.resolve()),
            "prediction": prediction["label"],
            "scores": prediction["scores_per_class"],
            "findings": findings,
            "model_version": prediction["model_version"],
            "verification_status": "not_requested",
            "created_at": datetime.now(timezone.utc),
            "warnings": prediction["warnings"],
        }
        try:
            inserted = await run_in_threadpool(database["scans"].insert_one, scan)
        except PyMongoError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Could not save the scan record.",
            ) from exc
        scan["_id"] = inserted.inserted_id
        persisted = True
        return _user_scan_record(scan)
    finally:
        temporary_path.unlink(missing_ok=True)
        if stored_path is not None and not persisted:
            stored_path.unlink(missing_ok=True)
        await file.close()


@api_app.get("/api/scans")
def list_scans(
    user: Annotated[dict[str, Any], Depends(current_user)],
    database: Annotated[Database, Depends(get_database_dependency)],
) -> list[dict[str, Any]]:
    scans = database["scans"].find({"user_id": user["_id"]}).sort(
        "created_at", DESCENDING
    )
    return [_user_scan_record(scan) for scan in scans]


def _find_owned_scan(
    scan_id: str, user: dict[str, Any], database: Database
) -> dict[str, Any]:
    if not ObjectId.is_valid(scan_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Scan not found."
        )
    scan = database["scans"].find_one(
        {"_id": ObjectId(scan_id), "user_id": user["_id"]}
    )
    if scan is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Scan not found."
        )
    return scan


@api_app.get("/api/scans/{scan_id}")
def read_scan(
    scan_id: str,
    user: Annotated[dict[str, Any], Depends(current_user)],
    database: Annotated[Database, Depends(get_database_dependency)],
) -> dict[str, Any]:
    return _user_scan_record(_find_owned_scan(scan_id, user, database))


@api_app.get("/api/scans/{scan_id}/verification-requests")
def list_verification_requests(
    scan_id: str,
    user: Annotated[dict[str, Any], Depends(current_user)],
    database: Annotated[Database, Depends(get_database_dependency)],
) -> list[dict[str, Any]]:
    scan = _find_owned_scan(scan_id, user, database)
    requests = database["verification_requests"].find(
        {"scan_id": scan["_id"], "user_id": user["_id"]}
    ).sort("created_at", DESCENDING)
    return [
        {
            "id": str(item["_id"]),
            "status": item["request_status"],
            "external_report": item.get("external_report"),
            "created_at": _utc_iso(item["created_at"]),
        }
        for item in requests
    ]


@api_app.get("/api/scans/{scan_id}/image")
def read_scan_image(
    scan_id: str,
    user: Annotated[dict[str, Any], Depends(current_user)],
    database: Annotated[Database, Depends(get_database_dependency)],
) -> FileResponse:
    scan = _find_owned_scan(scan_id, user, database)
    image_path = _private_storage_path(scan)
    if not image_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Scan image not found."
        )
    media_type = "image/png" if image_path.suffix.lower() == ".png" else "image/jpeg"
    return FileResponse(
        image_path,
        media_type=media_type,
        filename=scan["original_filename"],
        headers={"Cache-Control": "private, no-store"},
    )


def _scan_pdf_response(
    scan_id: str,
    user: dict[str, Any],
    database: Database,
    *,
    packet: bool,
) -> Response:
    scan = _find_owned_scan(scan_id, user, database)
    image_path = _private_storage_path(scan)
    if not image_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Scan image not found."
        )
    if packet:
        verification = database["verification_requests"].find_one(
            {"scan_id": scan["_id"], "user_id": user["_id"]},
            sort=[("created_at", DESCENDING)],
        )
        if verification is not None:
            scan = {
                **scan,
                "external_report": verification.get("external_report"),
                "external_report_source": verification.get("external_report_source"),
            }
    pdf = create_scan_pdf(scan, image_path, packet=packet)
    filename = (
        f"lumina-verification-packet-{scan_id}.pdf"
        if packet
        else f"lumina-xray-report-{scan_id}.pdf"
    )
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


@api_app.get("/api/scans/{scan_id}/report.pdf")
def download_scan_report(
    scan_id: str,
    user: Annotated[dict[str, Any], Depends(current_user)],
    database: Annotated[Database, Depends(get_database_dependency)],
) -> Response:
    return _scan_pdf_response(scan_id, user, database, packet=False)


@api_app.get("/api/scans/{scan_id}/verification-packet.pdf")
def download_verification_packet(
    scan_id: str,
    user: Annotated[dict[str, Any], Depends(current_user)],
    database: Annotated[Database, Depends(get_database_dependency)],
) -> Response:
    return _scan_pdf_response(scan_id, user, database, packet=True)


@api_app.get("/api/doctors")
def read_doctors() -> list[dict[str, Any]]:
    return load_doctors()


@api_app.post(
    "/api/scans/{scan_id}/verification-requests",
    status_code=status.HTTP_201_CREATED,
)
def create_verification_request(
    scan_id: str,
    user: Annotated[dict[str, Any], Depends(current_user)],
    database: Annotated[Database, Depends(get_database_dependency)],
    _: Annotated[None, Depends(require_csrf)],
) -> dict[str, str]:
    scan = _find_owned_scan(scan_id, user, database)
    existing = database["verification_requests"].find_one(
        {
            "scan_id": scan["_id"],
            "user_id": user["_id"],
            "request_status": {"$in": ["pending", "in_review"]},
        },
        sort=[("created_at", DESCENDING)],
    )
    if existing is not None:
        return {
            "id": str(existing["_id"]),
            "status": existing["request_status"],
        }
    now = datetime.now(timezone.utc)
    request_record = {
        "scan_id": scan["_id"],
        "user_id": user["_id"],
        "request_status": "pending",
        "external_report": None,
        "created_at": now,
        "updated_at": now,
    }
    try:
        inserted = database["verification_requests"].insert_one(request_record)
        database["scans"].update_one(
            {"_id": scan["_id"], "user_id": user["_id"]},
            {"$set": {"verification_status": "pending"}},
        )
    except PyMongoError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not save the verification request.",
        ) from exc
    return {"id": str(inserted.inserted_id), "status": "pending"}


@api_app.post("/api/verification-requests/{request_id}/notes")
def submit_verification_note(
    request_id: str,
    payload: VerificationNotePayload,
    user: Annotated[dict[str, Any], Depends(current_user)],
    database: Annotated[Database, Depends(get_database_dependency)],
    _: Annotated[None, Depends(require_csrf)],
) -> dict[str, str]:
    if not ObjectId.is_valid(request_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Verification request not found.",
        )
    verification = database["verification_requests"].find_one(
        {"_id": ObjectId(request_id), "user_id": user["_id"]}
    )
    if verification is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Verification request not found.",
        )
    if verification["request_status"] in {
        "verified_confirmed",
        "verified_overridden",
    }:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This verification request has already been reviewed.",
        )
    now = datetime.now(timezone.utc)
    try:
        database["verification_requests"].update_one(
            {"_id": verification["_id"], "user_id": user["_id"]},
            {
                "$set": {
                    "external_report": payload.external_report,
                    "external_report_source": "user_submitted",
                    "external_report_submitted_at": now,
                    "request_status": "in_review",
                    "updated_at": now,
                }
            },
        )
        database["scans"].update_one(
            {"_id": verification["scan_id"], "user_id": user["_id"]},
            {"$set": {"verification_status": "in_review"}},
        )
    except PyMongoError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not save the submitted clinician note.",
        ) from exc
    return {"id": request_id, "status": "in_review"}


@api_app.patch("/api/verification-requests/{request_id}/review")
def review_verification_request(
    request_id: str,
    payload: VerificationReviewPayload,
    request: Request,
    database: Annotated[Database, Depends(get_database_dependency)],
) -> dict[str, str]:
    if request.url.scheme != "https":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Reviewer updates require HTTPS.",
        )
    reviewer_token = os.getenv("VERIFICATION_REVIEW_TOKEN", "")
    authorization = request.headers.get("authorization", "")
    supplied_token = (
        authorization.removeprefix("Bearer ").strip()
        if authorization.startswith("Bearer ")
        else ""
    )
    if len(reviewer_token) < 32 or reviewer_token.startswith("replace-"):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Clinical review workflow is not configured.",
        )
    if not secrets.compare_digest(supplied_token, reviewer_token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Reviewer authorization is required.",
        )
    if not ObjectId.is_valid(request_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Verification request not found.",
        )
    verification = database["verification_requests"].find_one(
        {"_id": ObjectId(request_id)}
    )
    if verification is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Verification request not found.",
        )

    now = datetime.now(timezone.utc)
    try:
        database["verification_requests"].update_one(
            {"_id": verification["_id"]},
            {
                "$set": {
                    "request_status": payload.status,
                    "external_report": payload.reviewer_note,
                    "external_report_source": "configured_reviewer",
                    "reviewed_at": now,
                    "updated_at": now,
                }
            },
        )
        database["scans"].update_one(
            {
                "_id": verification["scan_id"],
                "user_id": verification["user_id"],
            },
            {"$set": {"verification_status": payload.status}},
        )
    except PyMongoError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not save the clinician review status.",
        ) from exc
    return {"id": request_id, "status": payload.status}


@api_app.delete("/api/scans/{scan_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_scan(
    scan_id: str,
    user: Annotated[dict[str, Any], Depends(current_user)],
    database: Annotated[Database, Depends(get_database_dependency)],
    _: Annotated[None, Depends(require_csrf)],
) -> Response:
    scan = _find_owned_scan(scan_id, user, database)
    image_path = _private_storage_path(scan)
    try:
        image_path.unlink(missing_ok=True)
    except OSError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not remove the scan image; the database record was retained.",
        ) from exc
    try:
        database["scans"].delete_one(
            {"_id": scan["_id"], "user_id": user["_id"]}
        )
    except PyMongoError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The image was removed, but the scan record could not be deleted.",
        ) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@api_app.delete("/api/account", status_code=status.HTTP_204_NO_CONTENT)
def delete_account(
    request: Request,
    user: Annotated[dict[str, Any], Depends(current_user)],
    database: Annotated[Database, Depends(get_database_dependency)],
    _: Annotated[None, Depends(require_csrf)],
) -> Response:
    scans = list(database["scans"].find({"user_id": user["_id"]}))
    image_paths = [_private_storage_path(scan) for scan in scans]
    for image_path in image_paths:
        try:
            image_path.unlink(missing_ok=True)
        except OSError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Could not remove all scan images; account records were retained.",
            ) from exc

    try:
        database["verification_requests"].delete_many({"user_id": user["_id"]})
        database["scans"].delete_many({"user_id": user["_id"]})
        database["users"].delete_one({"_id": user["_id"]})
    except PyMongoError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Some account records could not be deleted from MongoDB.",
        ) from exc

    request.session.clear()
    return Response(status_code=status.HTTP_204_NO_CONTENT)

"""Store settings: details, connection, documents, policy values and the identity secret."""

from typing import Any

from fastapi import APIRouter, Depends, Response, UploadFile
from pydantic import BaseModel, Field, ValidationError

from app.api import serialize
from app.api.auth import clean_store_details, test_connection
from app.auth.sessions import Session, require_session
from app.db import documents as documents_db
from app.db import tenants as db
from app.db.log import log_activity
from app.documents import pdf
from app.documents.embeddings import embed_passages
from app.documents.policy_extraction import suggest_policy
from app.errors import ApiError
from app.policy.values import FIELD_KEYS, Policy, get_field
from app.tenants.secrets import decrypt, encrypt, new_identity_secret

router = APIRouter(prefix="/api/store")


def _store(tenant_id: int) -> dict:
    return serialize.store(db.get_tenant(tenant_id))


@router.get("")
def read_store(session: Session = Depends(require_session)):
    return _store(session.tenant_id)


class Details(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    website: str | None = Field(default=None, max_length=300)
    currency: str | None = Field(default=None, max_length=10)


@router.patch("")
def update_details(body: Details, session: Session = Depends(require_session)):
    tenant = db.get_tenant(session.tenant_id)
    name, origin, currency = clean_store_details(
        body.name if body.name is not None else tenant["name"],
        body.website if body.website is not None else tenant["allowed_origin"],
        body.currency if body.currency is not None else tenant["currency"],
    )
    db.update_tenant_details(session.tenant_id, name=name, currency=currency, allowed_origin=origin)
    return _store(session.tenant_id)


class Connection(BaseModel):
    apiBaseUrl: str = Field(max_length=500)
    apiKey: str = Field(max_length=500)


@router.put("/connection")
def update_connection(body: Connection, session: Session = Depends(require_session)):
    base = test_connection(body.apiBaseUrl, body.apiKey)
    db.update_tenant_connection(
        session.tenant_id, api_base_url=base, api_key_encrypted=encrypt(body.apiKey.strip())
    )
    return _store(session.tenant_id)


# ---- documents


def _document(row: dict) -> dict:
    return {
        "id": row["id"],
        "fileName": row["file_name"],
        "sizeBytes": row["size_bytes"],
        "pageCount": row["page_count"],
        "uploadedAt": row["uploaded_at"].isoformat(),
    }


@router.get("/documents")
def list_documents(session: Session = Depends(require_session)):
    return {
        "documents": [_document(d) for d in documents_db.list_documents(session.tenant_id)],
        "limits": {
            "maxDocuments": pdf.MAX_DOCUMENTS,
            "maxBytes": pdf.MAX_BYTES,
            "maxPages": pdf.MAX_PAGES,
        },
    }


@router.post("/documents", status_code=201)
def upload_document(file: UploadFile, session: Session = Depends(require_session)):
    too_many = ApiError(
        422, "too_many_documents", "A store can hold 10 documents. Delete one first."
    )
    if documents_db.count_documents(session.tenant_id) >= pdf.MAX_DOCUMENTS:
        raise too_many
    content = file.file.read(pdf.MAX_BYTES + 1)
    pages = pdf.extract_pages(content)
    name = (file.filename or "document.pdf").replace("\\", "/").split("/")[-1][
        :120
    ] or "document.pdf"
    passages = pdf.split_passages(pages)
    # None when the embedding service is unavailable. The upload still succeeds: the
    # passages are found by their words until scripts/embed_passages.py fills the gap.
    embeddings = embed_passages([text for _, _, text, _ in passages])
    document = documents_db.add_document(
        session.tenant_id,
        file_name=name,
        content=content,
        page_count=len(pages),
        passages=passages,
        embeddings=embeddings,
        max_documents=pdf.MAX_DOCUMENTS,
    )
    if document is None:
        raise too_many
    log_activity(
        session.tenant_id,
        tool="document_upload",
        inputs={"fileName": name, "pages": len(pages), "embedded": embeddings is not None},
        result="saved",
    )
    return _document(document)


@router.delete("/documents/{document_id}", status_code=204)
def delete_document(
    document_id: int, response: Response, session: Session = Depends(require_session)
):
    if not documents_db.delete_document(session.tenant_id, document_id):
        raise ApiError(404, "document_not_found", "That document was not found.")
    log_activity(
        session.tenant_id,
        tool="document_delete",
        inputs={"documentId": document_id},
        result="deleted",
    )
    response.status_code = 204


@router.get("/documents/{document_id}/file")
def download_document(document_id: int, session: Session = Depends(require_session)):
    found = documents_db.get_document_file(session.tenant_id, document_id)
    if not found:
        raise ApiError(404, "document_not_found", "That document was not found.")
    safe_name = "".join(c if c.isalnum() or c in "._- " else "_" for c in found["file_name"])
    return Response(
        bytes(found["content"]),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{safe_name}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


# ---- policy values


@router.post("/policy/suggest")
def suggest(session: Session = Depends(require_session)):
    """Reads the documents again. Stores suggestions only; the policy itself is not touched."""
    suggestions = suggest_policy(session.tenant_id)
    db.save_policy_suggestions(session.tenant_id, suggestions)
    return {"suggestions": suggestions}


def policy_sources(policy: dict, suggestions: dict | None) -> dict:
    """For each value: taken from a document unchanged, corrected by the operator, or typed by hand."""
    sources = {}
    for key in FIELD_KEYS:
        suggestion = ((suggestions or {}).get("fields") or {}).get(key) or {}
        if suggestion.get("status") == "found":
            origin = "document" if suggestion["value"] == get_field(policy, key) else "corrected"
            sources[key] = {
                "origin": origin,
                "documentName": suggestion["documentName"],
                "page": suggestion["page"],
                "quote": suggestion["quote"],
            }
        else:
            sources[key] = {"origin": "manual"}
    return sources


@router.put("/policy")
def confirm_policy(body: dict, session: Session = Depends(require_session)):
    """Confirm policy. This is the only place the policy values are written."""
    try:
        policy = Policy.model_validate(body).model_dump()
    except ValidationError as error:
        first = error.errors()[0]
        raise ApiError(
            422,
            "invalid_policy",
            f"Check this value: {first['msg']}",
            ".".join(str(part) for part in first["loc"][:2]),
        )
    tenant = db.get_tenant(session.tenant_id)
    was_setup = db.confirm_policy(
        session.tenant_id, policy, policy_sources(policy, tenant["policy_suggestions"])
    )
    log_activity(session.tenant_id, tool="policy_confirmed", inputs=policy, result="saved")
    result: dict[str, Any] = {"store": _store(session.tenant_id)}
    if was_setup:  # shown this once
        result["identitySecret"] = decrypt(tenant["identity_secret_encrypted"])
    return result


@router.post("/identity-secret")
def replace_identity_secret(session: Session = Depends(require_session)):
    secret = new_identity_secret()
    db.update_identity_secret(session.tenant_id, encrypt(secret))
    log_activity(session.tenant_id, tool="identity_secret_replaced", result="replaced")
    return {"identitySecret": secret}

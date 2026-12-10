"""Bridge the website's approval key to the private SupplyGuard Gmail workflow."""

import json
import os
from secrets import compare_digest
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
import httpx

from app.config import APPROVAL_API_KEY

router = APIRouter(prefix="/api/v1/approval-email")
ApprovalKey = Annotated[str | None, Header(alias="X-API-Key", max_length=512)]
HandoffKey = Annotated[str | None, Header(alias="X-Handoff-Key", max_length=512)]
Action = Literal["review", "prepare", "send", "approve-chat", "reconcile"]
ChatAction = Literal["start", "historical-clarification", "prepare", "claim", "receipt"]
PATHS = {"review": "/review", "prepare": "/delivery", "send": "/delivery/approve",
         "approve-chat": "/delivery/approve",
         "reconcile": "/delivery/reconcile"}
CHAT_PATHS = {"start": "", "historical-clarification": "/historical-clarification",
              "prepare": "/delivery", "claim": "/delivery/claim", "receipt": "/delivery/receipt"}
MAX_BODY_BYTES = 64 * 1024


def require_approval_key(supplied: str | None) -> str:
    if not APPROVAL_API_KEY or APPROVAL_API_KEY == "change-this-demo-key":
        raise HTTPException(503, "Set APPROVAL_API_KEY before enabling approvals.")
    if supplied is None or not compare_digest(supplied.encode("utf-8"), APPROVAL_API_KEY.encode("utf-8")):
        raise HTTPException(401, "Invalid approval API key.")
    return supplied


def require_handoff_key(supplied: str | None) -> None:
    configured = os.environ.get("SUPPLYGUARD_CHAT_HANDOFF_API_KEY")
    if not configured:
        raise HTTPException(503, "The ChatGPT Gmail handoff is not configured.")
    if supplied is None or not compare_digest(supplied.encode("utf-8"), configured.encode("utf-8")):
        raise HTTPException(401, "Invalid ChatGPT Gmail handoff key.")


def workflow_client(request: Request, website_key: str) -> httpx.AsyncClient:
    embedded = getattr(request.app.state, "email_workflow_api", None)
    configured = "http://email-workflow.internal" if embedded else os.environ.get("SUPPLYGUARD_EMAIL_WORKFLOW_API_URL")
    if not configured:
        raise HTTPException(503, "The private SupplyGuard email workflow has not been configured.")
    try:
        url = httpx.URL(configured)
    except httpx.InvalidURL as error:
        raise HTTPException(503, "The private email workflow URL is invalid.") from error
    if url.scheme not in ("http", "https") or not url.host or url.username or url.password:
        raise HTTPException(503, "The private email workflow URL is invalid.")
    key = os.environ.get("SUPPLYGUARD_EMAIL_WORKFLOW_API_KEY") or website_key
    transport = httpx.ASGITransport(app=embedded, raise_app_exceptions=False) if embedded else None
    return httpx.AsyncClient(base_url=url, headers={"X-API-Key": key}, timeout=60, trust_env=False,
                             transport=transport)


async def exchange(client: httpx.AsyncClient, method: str, path: str, **kwargs) -> httpx.Response:
    try:
        result = await client.request(method, path, **kwargs)
    except httpx.RequestError as error:
        raise HTTPException(502, "The private email workflow did not respond. Reload the saved approval before retrying.") from error
    if result.is_redirect:
        raise HTTPException(502, "The private email workflow returned an unexpected redirect.")
    return result


def relay(result: httpx.Response) -> Response:
    return Response(result.content, status_code=result.status_code, media_type="application/json",
                    headers={"Cache-Control": "no-store"})


@router.get("/saved-chatgpt")
async def saved_chatgpt_output(supplied: ApprovalKey = None) -> Response:
    require_approval_key(supplied)
    snapshot = os.environ.get("SUPPLYGUARD_SAVED_CHAT_APPROVAL")
    if not snapshot:
        raise HTTPException(404, "No saved ChatGPT output is available. Enter a workflow run ID.")
    return JSONResponse(
        {**json.loads(snapshot), "saved_chatgpt": True},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/queue")
async def pending_replies(request: Request, supplied: ApprovalKey = None) -> Response:
    async with workflow_client(request, require_approval_key(supplied)) as client:
        return relay(await exchange(client, "GET", "/api/v1/email-workflows/pending-replies"))


@router.get("/{run_id}")
async def preview(run_id: UUID, request: Request, supplied: ApprovalKey = None) -> Response:
    async with workflow_client(request, require_approval_key(supplied)) as client:
        result = await exchange(client, "GET", f"/api/v1/email-workflows/{run_id}/approval-preview")
    if not result.is_success:
        return relay(result)
    return JSONResponse(
        {**result.json(), "chat_handoff_ready": bool(os.environ.get("SUPPLYGUARD_CHAT_HANDOFF_API_KEY"))},
        headers={"Cache-Control": "no-store"},
    )


async def read_action(request: Request) -> dict:
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > MAX_BODY_BYTES:
            raise HTTPException(413, "The approval request is too large.")
        content.extend(chunk)
    try:
        payload = json.loads(content)
    except ValueError as error:
        raise HTTPException(422, "Provide a JSON approval request.") from error
    if not isinstance(payload, dict):
        raise HTTPException(422, "Provide a JSON approval object.")
    return payload


@router.post("/{run_id}/{action}")
async def apply_action(run_id: UUID, action: Action, request: Request, supplied: ApprovalKey = None) -> Response:
    website_key = require_approval_key(supplied)
    payload = await read_action(request)
    workflow = f"/api/v1/email-workflows/{run_id}"
    async with workflow_client(request, website_key) as client:
        if action == "prepare":
            payload = {name: payload[name] for name in ("checkpoint_id", "reply_body") if name in payload}
        if action in {"send", "approve-chat", "reconcile"}:
            current = await exchange(client, "GET", workflow + "/approval-preview")
            if not current.is_success:
                return relay(current)
            plan = current.json()["delivery"].get("plan") or {}
            if action == "approve-chat":
                if not os.environ.get("SUPPLYGUARD_CHAT_HANDOFF_API_KEY"):
                    raise HTTPException(503, "The ChatGPT Gmail handoff is not configured.")
                if plan.get("provider") != "chatgpt":
                    raise HTTPException(409, "Prepare a ChatGPT Gmail preview before approving the handoff.")
            elif plan.get("provider") != "gmail_api":
                raise HTTPException(409, "Prepare a direct Gmail preview before sending or checking delivery.")
        return relay(await exchange(client, "POST", workflow + PATHS[action], json=payload))


@router.post("/chat/{run_id}/{action}")
async def chat_handoff(run_id: UUID, action: ChatAction, request: Request, supplied: HandoffKey = None) -> Response:
    require_handoff_key(supplied)
    payload = await read_action(request)
    workflow = f"/api/v1/email-workflows/{run_id}"
    async with workflow_client(request, APPROVAL_API_KEY) as client:
        if action == "prepare" and not isinstance(payload.get("chat_parent"), dict):
            raise HTTPException(422, "Supply the original message details verified by ChatGPT Gmail.")
        if action in {"claim", "receipt"}:
            current = await exchange(client, "GET", workflow + "/approval-preview")
            if not current.is_success:
                return relay(current)
            delivery = current.json()["delivery"]
            plan = delivery.get("plan") or {}
            if plan.get("provider") != "chatgpt" or payload.pop("plan_hash", None) != delivery["plan_hash"]:
                raise HTTPException(409, "The handoff no longer matches the live approval preview.")
        return relay(await exchange(client, "POST", workflow + CHAT_PATHS[action], json=payload))

"""Expose the shared sourcing dashboard and its synthetic API through V3."""

import os
from html import escape
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
import httpx

router = APIRouter(prefix="/what-if-demo", include_in_schema=False)
MAX_SCENARIO_BYTES = 64 * 1024
INGEST = "/api/v1/incidents/ingest"


def backend_url() -> str:
    configured = os.environ.get("SUPPLYGUARD_DEMO_API_URL")
    if configured:
        return configured.rstrip("/")
    if os.environ.get("RAILWAY_ENVIRONMENT_ID"):
        raise HTTPException(503, "The SupplyGuard demo backend has not been configured.")
    return "http://127.0.0.1:8765"


async def fetch(client, method, path, **kwargs):
    try:
        result = await client.request(method, path, **kwargs)
    except (httpx.RequestError, httpx.InvalidURL) as error:
        raise HTTPException(503, "The SupplyGuard demo backend is unavailable.") from error
    if result.is_redirect or result.status_code >= 500:
        raise HTTPException(502, "The SupplyGuard demo backend could not complete the request.")
    return result


def backend_client(request: Request):
    embedded = getattr(request.app.state, "what_if_demo_api", None)
    if embedded:
        return httpx.AsyncClient(base_url="http://what-if.internal",
                                 transport=httpx.ASGITransport(app=embedded, raise_app_exceptions=False))
    try:
        url = httpx.URL(backend_url())
    except httpx.InvalidURL as error:
        raise HTTPException(503, "The SupplyGuard demo backend URL is invalid.") from error
    if url.scheme not in ("http", "https") or not url.host or url.username or url.password:
        raise HTTPException(503, "The SupplyGuard demo backend URL is invalid.")
    return httpx.AsyncClient(base_url=url, timeout=15.0, trust_env=False)


def relay(result):
    return Response(result.content, status_code=result.status_code,
                    media_type=result.headers.get("Content-Type"), headers={"Cache-Control": "no-store"})


@router.get("/")
async def demo_page(request: Request):
    try:
        async with backend_client(request) as client:
            result = await fetch(client, "GET", "/")
            if not result.is_success:
                raise HTTPException(502, "The SupplyGuard demo dashboard could not be loaded.")
            return relay(result)
    except HTTPException as error:
        return HTMLResponse(
            '<!doctype html><html lang="en"><meta charset="utf-8"><title>What-if unavailable</title>'
            f'<main><h1>What-if unavailable</h1><p>{escape(str(error.detail))}</p>'
            '<p><a href="./">Retry</a></p></main></html>',
            status_code=error.status_code,
            headers={"Cache-Control": "no-store"},
        )


@router.get("/{asset}")
async def demo_asset(asset: Literal["style.css", "dashboard.js"], request: Request):
    async with backend_client(request) as client:
        return relay(await fetch(client, "GET", f"/{asset}"))


@router.get("/demo/fixture")
async def demo_fixture(request: Request):
    async with backend_client(request) as client:
        return relay(await fetch(client, "GET", "/demo/fixture"))


@router.post(INGEST)
async def ingest_demo(request: Request):
    async with backend_client(request) as client:
        fixture = await fetch(client, "GET", "/demo/fixture")
        if not fixture.is_success:
            return relay(fixture)
        try:
            intake = fixture.json()["intake"]
        except (ValueError, KeyError, TypeError) as error:
            raise HTTPException(502, "The demo backend returned an invalid fixture.") from error
        return relay(await fetch(client, "POST", INGEST, json=intake,
                                 headers={"Idempotency-Key": "railway-sourcing-dashboard"}))


@router.post("/api/v1/incidents/{incident_id}/what-if")
async def compare_scenarios(incident_id: UUID, request: Request):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_SCENARIO_BYTES:
            raise HTTPException(413, "The what-if scenario is too large.")
        body.extend(chunk)
    async with backend_client(request) as client:
        return relay(await fetch(client, "POST", f"/api/v1/incidents/{incident_id}/what-if",
                                 content=bytes(body), headers={"Content-Type": "application/json"}))

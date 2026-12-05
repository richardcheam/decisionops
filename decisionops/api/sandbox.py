"""Bind existing staff and customer routes to a visitor's PostgreSQL schema."""

from contextvars import ContextVar
from ipaddress import ip_address
import os

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from psycopg import Error as PsycopgError
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from decisionops.store.customer_seed import SWEEP_NAMES
from decisionops.store.sandbox import SandboxLimit

STAFF_ACTOR = "demo-approver"
CUSTOMER = "camille"
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
_bound_engine = ContextVar("visitor_engine")


class VisitorEngine:
    """Use the real engine selected at the request boundary, with no default."""

    def __getattr__(self, name):
        return getattr(_bound_engine.get(), name)


def _limit_response(error):
    return JSONResponse(
        {"detail": str(error)}, status_code=429, headers={"Retry-After": str(error.retry_after)}
    )


def _network_key(request, header):
    host = request.client.host if request.client else None
    if header:
        host = request.headers.get(header)
    if host:
        try:
            address = ip_address(host)
            if address.version == 6 and address.ipv4_mapped is not None:
                address = address.ipv4_mapped
            if address.version == 6:
                # IPv6 privacy addresses may rotate within a single visitor network.
                return (int(address) >> 64).to_bytes(8, "big").hex()
            return str(address)
        except ValueError:
            pass
    return "unknown"


def install(app, registry, mutation):
    secure = os.environ.get("COMMERCE_SANDBOX_SECURE_COOKIE", "1") != "0"
    cookie = "__Host-decisionops-demo" if secure else "decisionops-demo"
    proxy_header = os.environ.get("COMMERCE_SANDBOX_CLIENT_HEADER")

    @app.middleware("http")
    async def visitor_boundary(request, call_next):
        if request.url.path.split("/", 2)[1] not in {"api", "customer-api"}:
            return await call_next(request)
        try:
            session = await run_in_threadpool(
                registry.session,
                request.cookies.get(cookie),
                request=True,
                mutation=request.method in UNSAFE,
            )
        except SandboxLimit as error:
            return _limit_response(error)
        except (SQLAlchemyError, PsycopgError):
            return JSONResponse({"detail": "The demo is temporarily unavailable."}, status_code=503)
        if not session:
            return JSONResponse({"detail": "Your demo session has ended."}, status_code=401)
        engine = registry.business_engine(session["schema_name"])
        binding = _bound_engine.set(engine)
        try:
            return await call_next(request)
        finally:
            _bound_engine.reset(binding)

    @app.get("/demo-api/session")
    def visitor_status(request: Request):
        visitor = registry.session(request.cookies.get(cookie))
        if not visitor:
            return {"active": False}
        return {
            "active": True,
            "expires_at": visitor["expires_at"],
            "customers": SWEEP_NAMES,
            "default_customer": CUSTOMER,
        }

    @app.post("/demo-api/session", dependencies=[Depends(mutation)])
    def start_visitor(request: Request):
        try:
            token, expires, created = registry.create(
                request.cookies.get(cookie), _network_key(request, proxy_header)
            )
            if token is None:
                raise SandboxLimit("The demo is full. Try again shortly.", 30)
        except SandboxLimit as error:
            return _limit_response(error)
        response = JSONResponse(
            {"active": True, "expires_at": expires.isoformat()}, status_code=201 if created else 200
        )
        response.set_cookie(
            cookie, token, expires=expires, secure=secure, httponly=True, samesite="strict"
        )
        return response

    @app.delete("/demo-api/session", dependencies=[Depends(mutation)])
    def end_visitor(request: Request):
        registry.end(request.cookies.get(cookie))
        response = Response(status_code=204)
        response.delete_cookie(cookie, secure=secure, httponly=True, samesite="strict")
        return response


def customer_principal(request: Request):
    identity = request.headers.get("X-DecisionOps-Customer", CUSTOMER)
    if identity not in SWEEP_NAMES:
        raise HTTPException(404, "Fictional customer not found")
    return identity

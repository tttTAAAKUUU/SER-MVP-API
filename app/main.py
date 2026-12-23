"""SER Backend - FastAPI Application"""
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from app.api.kyc import router as kyc_router

from app.core.config import settings
from app.db.database import Base, engine
from app.db.schema import add_missing_columns
from app.api.routes import auth, services_new, bookings, providers, bidding, notifications, job_status, ratings, service_providers
from app.api.routes import account, business, employees, payments, admin, chat, referrals, pricing
from app.api.routes import drivers, laundry, places


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if os.environ.get("SKIP_SCHEMA_SYNC") != "1":
        import app.models  # registers every model on Base

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(add_missing_columns)
    yield


# Initialize FastAPI app
app = FastAPI(
    title=settings.app_name,
    description="South African service-at-home marketplace",
    version=settings.api_version,
    debug=settings.debug,
    lifespan=lifespan,
)

# Expanded CORS origins for new frontends (includes common dev ports and Vercel)
cors_origins = [
    # Local development
    "http://localhost:3000",  # ser frontend
    "http://localhost:3001",  # ser_dashboard frontend
    "http://localhost:3002",  # store portal
    "http://localhost:3003",  # backup port
    "http://localhost:3004",  # backup port
    "http://localhost:3005",  # backup port
    "http://127.0.0.1:3000",
    "http://127.0.0.1:3001",
    "http://127.0.0.1:3002",
    "http://127.0.0.1:3003",
    "http://127.0.0.1:3004",
    "http://127.0.0.1:3005",
    # Vercel deployment
    "https://*.vercel.app",  # All Vercel preview deployments
    "https://store-portal.vercel.app",
    "https://ser-store-portal.vercel.app",
    "https://ser-dashboard.vercel.app",
    "https://ser-pi-eight.vercel.app",
    # Add your production domains here
    # "https://your-store-portal-domain.com",
    # "https://your-api-domain.com",
]

# Add CORS  middleware
for origin in (settings.frontend_url, settings.dashboard_url, settings.store_portal_url):
    cleaned = (origin or "").rstrip("/")
    if cleaned and cleaned not in cors_origins:
        cors_origins.append(cleaned)

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    # A literal "https://*.vercel.app" entry does not match real preview hosts.
    allow_origin_regex=r"https://([a-zA-Z0-9-]+\.)*vercel\.app",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)

# Include routers
app.include_router(auth.router)
app.include_router(services_new.router)
app.include_router(bookings.router)
app.include_router(bidding.router)
app.include_router(job_status.router)
app.include_router(notifications.router)
app.include_router(ratings.router)
app.include_router(providers.router)
app.include_router(service_providers.router)
app.include_router(kyc_router)
app.include_router(account.router)
app.include_router(business.router)
app.include_router(employees.router)
app.include_router(payments.router)
app.include_router(admin.router)
app.include_router(chat.router)
app.include_router(referrals.router)
app.include_router(pricing.router)
app.include_router(drivers.router)
app.include_router(laundry.router)
app.include_router(places.router)


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    detail = exc.detail if isinstance(exc.detail, str) else "Request failed"
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail, "message": detail})


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(status_code=422, content={"detail": exc.errors(), "message": "Check the form and try again"})
@app.get("/")
async def root():
    """Root endpoint"""
    return {
        "message": "Welcome to SER API",
        "docs": "/docs",
        "version": settings.api_version,
    }


@app.get("/health")
async def health():
    """Health check endpoint"""
    return {"status": "healthy"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8000,
        reload=settings.debug,
    )

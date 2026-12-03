import os
import subprocess
import sys
from typing import List

from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.utils.turnstile import _is_production

from app.routers.auth import router as auth_router
from app.routers.profile import router as profile_router
from app.routers.admin import router as admin_router
from app.routers.dashboard import router as dashboard_router
from app.routers.resumes import router as resumes_router
from app.routers.export import router as export_router
from app.routers.templates import router as templates_router
from app.routers.pricing import router as pricing_router
from app.routers.settings import router as settings_router
from app.routers.help_center import router as help_router
from app.routers.juno import router as juno_router
from app.routers.payments import router as payments_router
from app.routers.webhooks import router as webhooks_router
from app.routers.cover_letter import router as cover_letter_router
from app.routers.qa_answers import router as qa_answers_router
from app.routers.hr_email import router as hr_email_router
from app.routers.interviews import router as interviews_router, internal_router as interviews_internal_router
from app.routers.interview_credits import router as interview_credits_router
from app.routers.job_description import router as job_description_router
from app.middleware.session import UserSessionMiddleware
from app.middleware.resume_upload import ResumeUploadIngress
from app.core.swagger import setup_swagger


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Run DB migrations on startup (enables free-tier deploys where Shell/Release Command aren't available)
    if os.getenv("RUN_MIGRATIONS_ON_STARTUP", "true").lower() in ("1", "true", "yes"):
        subprocess.run(
            # Some projects end up with multiple Alembic "heads".
            # `upgrade heads` applies all terminal heads instead of failing on ambiguity.
            [sys.executable, "-m", "alembic", "upgrade", "heads"],
            check=True,
            capture_output=False,
        )
    yield


_prod = _is_production()

app = FastAPI(
    title="ResumeAI Backend",
    version="1.0.0",
    description="Backend APIs for the AI-powered resume builder.",
    lifespan=lifespan,
    # FastAPI registers /docs, /redoc, /openapi.json at construction time, so
    # these must be set here, not mutated on `app` afterward (setup_swagger
    # used to do that -- it left /openapi.json public and broke /docs/redoc
    # with 500s instead of removing them). None disables a route entirely.
    docs_url=None if _prod else "/docs",
    redoc_url=None if _prod else "/redoc",
    openapi_url=None if _prod else "/openapi.json",
)

setup_swagger(app)

_SIGNUP_PATHS = {"/auth/signup", "/auth/signup/send-otp", "/auth/signup/verify-otp"}


@app.exception_handler(RequestValidationError)
async def validate_request_without_signup_secrets(request: Request, exc: RequestValidationError):
    if request.url.path.rstrip("/") not in _SIGNUP_PATHS:
        return await request_validation_exception_handler(request, exc)
    detail = [{key: error[key] for key in ("loc", "msg", "type")} for error in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": detail})


_raw_cors_origins = os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")
cors_origins: List[str] = [o.strip() for o in _raw_cors_origins.split(",") if o.strip()]

app.add_middleware(ResumeUploadIngress)
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_middleware(
    UserSessionMiddleware,
    ignored_paths={
        "/auth/login/",
        "/auth/refresh/",
        "/auth/logout-all/",
    },
    idle_threshold_minutes=1,
)
app.include_router(auth_router)
app.include_router(profile_router)
app.include_router(admin_router)
app.include_router(dashboard_router)
app.include_router(resumes_router)
app.include_router(export_router)
app.include_router(templates_router)
app.include_router(pricing_router)
app.include_router(settings_router)
app.include_router(help_router)
app.include_router(juno_router)
app.include_router(payments_router)
app.include_router(webhooks_router)
app.include_router(cover_letter_router)
app.include_router(qa_answers_router)
app.include_router(hr_email_router)
app.include_router(interviews_router)
app.include_router(interviews_internal_router)
app.include_router(interview_credits_router)
app.include_router(job_description_router)

@app.get("/")
def root():
    return {"message": "ResumeAI backend is running 🚀"}

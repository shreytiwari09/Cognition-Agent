import asyncio
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from dotenv import load_dotenv

load_dotenv()

import mcp_server
import telemetry
from agent import runner
from agent.memory import close_memory, init_memory
from body_limit import DocumentBodyLimit
from rate_limit import client_ip


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await init_memory()   # checkpointer and store: Postgres when DATABASE_URL is set, else in memory
    runner.init_runner(asyncio.get_running_loop())
    await asyncio.to_thread(runner.sweep_stale_runs)   # runs the last server left half-done
    async with mcp_server.gateway.run():   # the /mcp session manager
        yield
    await runner.shutdown_runner()
    await close_memory()


app = FastAPI(
    title="Cognition MeetingOS",
    description="AI system that turns meetings into execution",
    version="2.0.0",
    lifespan=lifespan,
)

limiter = Limiter(key_func=client_ip)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

telemetry.setup_telemetry(app)   # tracing: OTLP/console exporter from OTEL_* env vars, plus the per-meeting trace in Firestore

# Auth uses bearer tokens (no cookies), so credentials stay off
ALLOWED_ORIGINS = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "http://localhost:5174,http://localhost:5173").split(",") if o.strip()]

app.add_middleware(DocumentBodyLimit)   # added before CORS, so CORS wraps it and a browser can read its 413

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_origin_regex=r"chrome-extension://.*",
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Import and register routes
from routes.meetings import router as meetings_router
from routes.tasks import router as tasks_router
from routes.companies import router as companies_router
from routes.analytics import router as analytics_router
from routes.extension import router as extension_router
from routes.notifications import router as notifications_router
from routes.runs import router as runs_router
from routes.knowledge import router as knowledge_router
from routes.demo import router as demo_router
from routes.followups import router as followups_router

app.include_router(meetings_router)
app.include_router(tasks_router)
app.include_router(companies_router)
app.include_router(analytics_router)
app.include_router(extension_router)
app.include_router(notifications_router)
app.include_router(runs_router)
app.include_router(knowledge_router)
app.include_router(demo_router)
app.include_router(followups_router)
mcp_server.mount(app)   # /mcp: the agent's tools for Claude Desktop / Claude Code (bearer extension token)

@app.get("/")
def root():
    return {
        "app": os.getenv("APP_NAME"),
        "status": "running",
        "message": "MeetingOS backend is alive"
    }

@app.get("/health")
def health():
    return {"status": "ok"}
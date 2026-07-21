"""
FastAPI backend for the RFP pricing multi-agent system.

Endpoints:
  GET  /auth/google/login       -> start Google OAuth (Gmail read-only) consent
  GET  /auth/google/callback    -> OAuth callback, creates session
  GET  /auth/me                 -> current signed-in user
  POST /auth/logout             -> clear session
  GET  /gmail/messages          -> list signed-in user's recent inbox messages
  POST /gmail/messages/{id}/process -> run one Gmail message through the agent pipeline
  POST /rfp-simulation           -> manually feed in an RFP email and run the full agent pipeline

Run:
    pip install fastapi uvicorn
    uvicorn main:app --reload

Requires rfp_pricing_agents.py in the same directory.
"""

import os
from typing import Optional

from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from agents import run_pricing_workflow, cfo_review
import auth
import gmail
from db import init_db

FRONTEND_URL = os.environ.get("FRONTEND_URL", "http://localhost:5173")

# Frontend and backend on different domains (Vercel + Railway) means the session
# cookie is genuinely cross-site, so it needs SameSite=None + Secure (HTTPS-only).
# In local dev, frontend/backend are same-site (same host, different ports), where
# SameSite=None is unnecessary and Secure would block the cookie over plain HTTP.
IS_CROSS_SITE_DEPLOYMENT = FRONTEND_URL.startswith("https://")

app = FastAPI(title="RFP Pricing Agent API", version="0.1.0")

init_db()

app.add_middleware(
    SessionMiddleware,
    secret_key=os.environ["SESSION_SECRET_KEY"],
    same_site="none" if IS_CROSS_SITE_DEPLOYMENT else "lax",
    https_only=IS_CROSS_SITE_DEPLOYMENT,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[FRONTEND_URL],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(gmail.router)


# ---------------------------------------------------------------------------
# Request/response models
# ---------------------------------------------------------------------------

class RFPSimulationRequest(BaseModel):
    email_text: str = Field(..., description="Raw RFP email content")
    # product_name: str = Field(..., description="Product being quoted")
    # customer_name: str = Field(..., description="Customer/company name")
    # order_value_estimate: float = Field(..., description="Rough estimated order value, used for cash flow/payment terms")
    # override_price: Optional[float] = Field(None, description="Optional CFO/sales rep price override")


class RFPSimulationResponse(BaseModel):
    status: str
    reason: Optional[str] = None
    agent_outputs: Optional[dict] = None
    final_report: Optional[str] = None
    human_override_price: Optional[float] = None
    approved: Optional[bool] = None

@app.get("/")
def root():
    return {"message": "RFP Pricing Agent API is running. Use /gmail/messages or /rfp-simulation endpoints."}


# ---------------------------------------------------------------------------
# /rfp-simulation — manually trigger the agent pipeline with a given email
# ---------------------------------------------------------------------------

@app.post("/rfp-simulation", response_model=RFPSimulationResponse)
def rfp_simulation(payload: RFPSimulationRequest):
    result = run_pricing_workflow(
        email_text=payload.email_text,
        # product_name=payload.product_name,
        # customer_name=payload.customer_name,
        # order_value_estimate=payload.order_value_estimate,
    )

    if result["status"] == "ignored":
        return RFPSimulationResponse(status="ignored", reason=result["reason"])

    final_result = cfo_review(result)

    return RFPSimulationResponse(
        status=final_result["status"],
        agent_outputs=final_result["agent_outputs"],
        final_report=final_result["final_report"],
        human_override_price=final_result.get("human_override_price"),
        approved=final_result.get("approved"),
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
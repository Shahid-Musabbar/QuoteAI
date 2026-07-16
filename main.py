"""
FastAPI backend for the RFP pricing multi-agent system.

Endpoints:
  POST /start            -> dummy mailbox check (placeholder for real IMAP/Graph API polling)
  POST /rfp-simulation    -> manually feed in an RFP email and run the full agent pipeline

Run:
    pip install fastapi uvicorn
    uvicorn main:app --reload

Requires rfp_pricing_agents.py in the same directory.
"""

from typing import Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from agents import run_pricing_workflow, cfo_review

app = FastAPI(title="RFP Pricing Agent API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)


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
    return {"message": "RFP Pricing Agent API is running. Use /start or /rfp-simulation endpoints."}


# ---------------------------------------------------------------------------
# /start — dummy mailbox check
# ---------------------------------------------------------------------------

@app.post("/start")
def start():
    """
    Placeholder for the real trigger: poll the mailbox (IMAP / Outlook Graph API / Gmail API)
    for new mail, and for each new message run classify_rfp() to decide whether to kick off
    the pricing workflow. Currently just returns a mocked "no new mail" response.
    """
    # TODO: replace with real mailbox polling logic
    return {
        "status": "checked",
        "new_mail_found": False,
        "message": "Mailbox check is currently mocked — no real inbox connected yet.",
    }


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
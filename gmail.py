"""Gmail-backed RFP ingestion: list a signed-in user's recent inbox messages and
run a selected message through the existing pricing agent pipeline."""

import json

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from agents import cfo_review, run_pricing_workflow
from auth import get_current_user
from db import OAuthToken, ProcessedEmail, User, get_db
from gmail_service import get_gmail_client, get_message_body, list_recent_messages

router = APIRouter(prefix="/gmail", tags=["gmail"])


def _get_token_or_400(user: User, db: Session) -> OAuthToken:
    token = db.query(OAuthToken).filter_by(user_id=user.id).first()
    if token is None:
        raise HTTPException(status_code=400, detail="Google account not connected")
    return token


@router.get("/messages")
def get_messages(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    token = _get_token_or_400(user, db)
    service = get_gmail_client(token, db)
    return {"messages": list_recent_messages(service)}


@router.post("/messages/{message_id}/process")
def process_message(
    message_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    existing = (
        db.query(ProcessedEmail)
        .filter_by(user_id=user.id, gmail_message_id=message_id)
        .first()
    )
    if existing is not None:
        return {
            "status": existing.status,
            "reason": existing.reason,
            "agent_outputs": json.loads(existing.agent_outputs) if existing.agent_outputs else None,
            "final_report": existing.final_report,
            "human_override_price": None,
            "approved": existing.status == "quoted",
            "cached": True,
        }

    token = _get_token_or_400(user, db)
    service = get_gmail_client(token, db)
    email_text = get_message_body(service, message_id)

    result = run_pricing_workflow(email_text=email_text)

    if result["status"] == "ignored":
        db.add(
            ProcessedEmail(
                user_id=user.id,
                gmail_message_id=message_id,
                status="ignored",
                reason=result["reason"],
            )
        )
        db.commit()
        return {"status": "ignored", "reason": result["reason"], "cached": False}

    final_result = cfo_review(result)
    db.add(
        ProcessedEmail(
            user_id=user.id,
            gmail_message_id=message_id,
            status=final_result["status"],
            final_report=final_result["final_report"],
            agent_outputs=json.dumps(final_result["agent_outputs"]),
        )
    )
    db.commit()

    return {
        "status": final_result["status"],
        "agent_outputs": final_result["agent_outputs"],
        "final_report": final_result["final_report"],
        "human_override_price": final_result.get("human_override_price"),
        "approved": final_result.get("approved"),
        "cached": False,
    }

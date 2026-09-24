"""RFQ conversations: create a conversation from a pasted email or a Gmail message,
list a user's conversations, and fetch one conversation's full step timeline."""

import json
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agents import run_pricing_workflow
from auth import get_current_user
from db import Conversation, OAuthToken, QuoteArtifact, Step, Turn, User, get_db
from gmail_service import get_gmail_client, get_message_body

router = APIRouter(prefix="/conversations", tags=["conversations"])


class CreateConversationRequest(BaseModel):
    source: Literal["manual_paste", "gmail"]
    email_text: Optional[str] = Field(None, description="Raw RFQ email text (source=manual_paste)")
    gmail_message_id: Optional[str] = Field(None, description="Gmail message id (source=gmail)")


class CreateTurnRequest(BaseModel):
    instruction_text: str


def _stub_turn_result(instruction_text: str) -> dict:
    """TEMPORARY: acknowledges the instruction without actually re-pricing or answering
    anything, so the chat composer is functional end-to-end while the real router/
    pricing-engine logic (agents.py, being built separately) isn't wired in yet.
    TODO: replace with a call to agents.run_turn_workflow(conversation_id, instruction_text)
    once that lands — see plan file §2c/§4/§7 Phase 2."""
    return {
        "status": "answered",
        "router_decision": "unsupported",
        "steps": [
            {
                "agent_name": "router",
                "step_type": "llm",
                "input": {"instruction_text": instruction_text},
                "output": (
                    f'Got it — noted: "{instruction_text}". The real router/re-pricing logic '
                    "isn't wired in yet, so nothing was changed on the quote."
                ),
            }
        ],
    }


def _derive_title(product_name: Optional[str], customer_name: Optional[str], email_text: str) -> str:
    if product_name and customer_name:
        return f"{customer_name} — {product_name}"
    first_line = email_text.strip().splitlines()[0] if email_text.strip() else "Untitled RFQ"
    return first_line[:80]


def _persist_run(
    db: Session,
    conversation: Conversation,
    turn_index: int,
    role: str,
    instruction_text: Optional[str],
    result: dict,
) -> Turn:
    turn = Turn(
        conversation_id=conversation.id,
        turn_index=turn_index,
        role=role,
        instruction_text=instruction_text,
        router_decision=result.get("router_decision"),
        status="failed" if result["status"] == "error" else "completed",
    )
    db.add(turn)
    db.flush()

    for i, step in enumerate(result.get("steps", [])):
        db.add(
            Step(
                turn_id=turn.id,
                step_index=i,
                agent_name=step["agent_name"],
                step_type=step["step_type"],
                input_json=json.dumps(step["input"]) if step["input"] is not None else None,
                output_json=json.dumps(step["output"]) if not isinstance(step["output"], str) else step["output"],
            )
        )

    if result["status"] == "quoted":
        conversation.product_name = result.get("product_name")
        conversation.customer_name = result.get("customer_name")
        conversation.latest_price = result.get("recommended_price")
        db.add(
            QuoteArtifact(
                conversation_id=conversation.id,
                turn_id=turn.id,
                kind="quote_draft",
                recommended_price=result.get("recommended_price"),
                rationale=result.get("rationale"),
                payment_terms=result.get("suggested_payment_terms"),
                risk_flags=result.get("risk_flags"),
                is_current=True,
            )
        )

    db.commit()
    db.refresh(turn)
    return turn


def _conversation_summary(c: Conversation) -> dict:
    return {
        "id": c.id,
        "title": c.title,
        "source": c.source,
        "status": c.status,
        "product_name": c.product_name,
        "customer_name": c.customer_name,
        "latest_price": c.latest_price,
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
    }


def _turn_detail(turn: Turn, steps: list[Step], artifacts: list[QuoteArtifact]) -> dict:
    return {
        "id": turn.id,
        "turn_index": turn.turn_index,
        "role": turn.role,
        "instruction_text": turn.instruction_text,
        "router_decision": turn.router_decision,
        "status": turn.status,
        "created_at": turn.created_at.isoformat() if turn.created_at else None,
        "steps": [
            {
                "id": s.id,
                "step_index": s.step_index,
                "agent_name": s.agent_name,
                "step_type": s.step_type,
                "input": json.loads(s.input_json) if s.input_json else None,
                "output": _maybe_json(s.output_json),
                "created_at": s.created_at.isoformat() if s.created_at else None,
            }
            for s in sorted(steps, key=lambda s: s.step_index)
        ],
        "artifacts": [
            {
                "id": a.id,
                "kind": a.kind,
                "file_path": a.file_path,
                "gmail_draft_id": a.gmail_draft_id,
                "recommended_price": a.recommended_price,
                "rationale": a.rationale,
                "payment_terms": a.payment_terms,
                "risk_flags": a.risk_flags,
                "is_current": a.is_current,
            }
            for a in artifacts
            if a.turn_id == turn.id
        ],
    }


def _maybe_json(raw: Optional[str]):
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return raw


@router.get("")
def list_conversations(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    conversations = (
        db.query(Conversation)
        .filter_by(user_id=user.id)
        .order_by(Conversation.updated_at.desc())
        .all()
    )
    return {"conversations": [_conversation_summary(c) for c in conversations]}


@router.get("/{conversation_id}")
def get_conversation(
    conversation_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conversation = db.query(Conversation).filter_by(id=conversation_id, user_id=user.id).first()
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    turns = db.query(Turn).filter_by(conversation_id=conversation.id).order_by(Turn.turn_index).all()
    turn_ids = [t.id for t in turns]
    steps = db.query(Step).filter(Step.turn_id.in_(turn_ids)).all() if turn_ids else []
    artifacts = (
        db.query(QuoteArtifact).filter_by(conversation_id=conversation.id).all() if turn_ids else []
    )

    steps_by_turn: dict[int, list[Step]] = {}
    for s in steps:
        steps_by_turn.setdefault(s.turn_id, []).append(s)

    return {
        **_conversation_summary(conversation),
        "turns": [_turn_detail(t, steps_by_turn.get(t.id, []), artifacts) for t in turns],
    }


@router.post("")
def create_conversation(
    payload: CreateConversationRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if payload.source == "manual_paste":
        if not payload.email_text:
            raise HTTPException(status_code=400, detail="email_text is required for source=manual_paste")
        email_text = payload.email_text
        gmail_message_id = None
    else:
        if not payload.gmail_message_id:
            raise HTTPException(status_code=400, detail="gmail_message_id is required for source=gmail")
        existing = (
            db.query(Conversation)
            .filter_by(user_id=user.id, gmail_message_id=payload.gmail_message_id)
            .first()
        )
        if existing is not None:
            return get_conversation(existing.id, user=user, db=db)

        token = db.query(OAuthToken).filter_by(user_id=user.id).first()
        if token is None:
            raise HTTPException(status_code=400, detail="Google account not connected")
        service = get_gmail_client(token, db)
        email_text = get_message_body(service, payload.gmail_message_id)
        gmail_message_id = payload.gmail_message_id

    result = run_pricing_workflow(email_text=email_text)

    conversation = Conversation(
        user_id=user.id,
        title=_derive_title(result.get("product_name"), result.get("customer_name"), email_text),
        source=payload.source,
        gmail_message_id=gmail_message_id,
        status="ignored" if result["status"] == "ignored" else "active",
    )
    db.add(conversation)
    db.flush()

    _persist_run(db, conversation, turn_index=0, role="user", instruction_text=email_text, result=result)

    return get_conversation(conversation.id, user=user, db=db)


@router.post("/{conversation_id}/turns")
def create_turn(
    conversation_id: int,
    payload: CreateTurnRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conversation = db.query(Conversation).filter_by(id=conversation_id, user_id=user.id).first()
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    next_index = db.query(Turn).filter_by(conversation_id=conversation.id).count()

    # TODO: swap for `agents.run_turn_workflow(conversation.id, payload.instruction_text)`
    # once the router/pricing-engine refactor lands (see _stub_turn_result docstring above).
    result = _stub_turn_result(payload.instruction_text)

    turn = _persist_run(
        db,
        conversation,
        turn_index=next_index,
        role="user",
        instruction_text=payload.instruction_text,
        result=result,
    )

    steps = db.query(Step).filter_by(turn_id=turn.id).order_by(Step.step_index).all()
    artifacts = db.query(QuoteArtifact).filter_by(conversation_id=conversation.id, turn_id=turn.id).all()
    return _turn_detail(turn, steps, artifacts)

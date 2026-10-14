"""Gmail-backed RFQ discovery: list a signed-in user's recent inbox messages.
Turning a message into a conversation happens via POST /conversations (source=gmail)."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from auth import get_current_user
from db import OAuthToken, User, get_db
from gmail_service import get_gmail_client, list_recent_messages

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

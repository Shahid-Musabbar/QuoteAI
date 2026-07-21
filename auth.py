"""Google OAuth2 login (Authorization Code flow) + cookie-session auth."""

import os

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2 import id_token as google_id_token
from google_auth_oauthlib.flow import Flow
from sqlalchemy.orm import Session

from db import OAuthToken, User, get_db

GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
GOOGLE_REDIRECT_URI = os.environ.get("GOOGLE_REDIRECT_URI", "http://localhost:8000/auth/google/callback")
FRONTEND_URL = os.environ.get("FRONTEND_URL", "http://localhost:5173")

SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    "https://www.googleapis.com/auth/gmail.readonly",
]

# Google's token response can include scopes in a different order/casing than requested;
# relax oauthlib's strict comparison so that doesn't raise a spurious error.
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")
if GOOGLE_REDIRECT_URI.startswith("http://"):
    # Local dev only: oauthlib refuses non-HTTPS redirect URIs by default.
    os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")

router = APIRouter(prefix="/auth", tags=["auth"])


def _build_flow(code_verifier: str | None = None) -> Flow:
    client_config = {
        "web": {
            "client_id": GOOGLE_CLIENT_ID,
            "client_secret": GOOGLE_CLIENT_SECRET,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [GOOGLE_REDIRECT_URI],
        }
    }
    return Flow.from_client_config(
        client_config,
        scopes=SCOPES,
        redirect_uri=GOOGLE_REDIRECT_URI,
        code_verifier=code_verifier,
    )


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


@router.get("/google/login")
def google_login(request: Request):
    flow = _build_flow()
    auth_url, state = flow.authorization_url(
        access_type="offline",
        prompt="consent",
        include_granted_scopes="true",
    )
    request.session["oauth_state"] = state
    request.session["oauth_code_verifier"] = flow.code_verifier
    return RedirectResponse(auth_url)


@router.get("/google/callback")
def google_callback(request: Request, code: str, state: str, db: Session = Depends(get_db)):
    saved_state = request.session.get("oauth_state")
    if not saved_state or saved_state != state:
        raise HTTPException(status_code=400, detail="Invalid OAuth state")

    code_verifier = request.session.get("oauth_code_verifier")
    flow = _build_flow(code_verifier=code_verifier)
    flow.fetch_token(code=code)
    creds = flow.credentials

    id_info = google_id_token.verify_oauth2_token(
        creds.id_token, GoogleAuthRequest(), GOOGLE_CLIENT_ID
    )
    sub = id_info["sub"]
    email = id_info["email"]
    name = id_info.get("name")
    picture = id_info.get("picture")

    user = db.query(User).filter_by(google_sub=sub).first()
    if user is None:
        user = User(google_sub=sub, email=email, name=name, picture=picture)
        db.add(user)
        db.flush()
    else:
        user.email = email
        user.name = name
        user.picture = picture

    token = db.query(OAuthToken).filter_by(user_id=user.id).first()
    if token is None:
        token = OAuthToken(user_id=user.id)
        db.add(token)
    token.access_token = creds.token
    if creds.refresh_token:
        token.refresh_token = creds.refresh_token
    token.token_expiry = creds.expiry
    token.scope = " ".join(creds.scopes or [])

    db.commit()

    request.session.clear()
    request.session["user_id"] = user.id

    return RedirectResponse(f"{FRONTEND_URL}/demo")


@router.get("/me")
def me(user: User = Depends(get_current_user)):
    return {"id": user.id, "email": user.email, "name": user.name, "picture": user.picture}


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return {"status": "logged_out"}

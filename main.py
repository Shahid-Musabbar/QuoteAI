"""
FastAPI backend for the RFP pricing multi-agent system.

Endpoints:
  GET  /auth/google/login       -> start Google OAuth (Gmail read-only) consent
  GET  /auth/google/callback    -> OAuth callback, creates session
  GET  /auth/me                 -> current signed-in user
  POST /auth/logout             -> clear session
  GET  /gmail/messages          -> list signed-in user's recent inbox messages
  GET  /conversations           -> list signed-in user's RFQ conversations
  GET  /conversations/{id}      -> one conversation's full turn/step timeline
  POST /conversations           -> create a conversation from a pasted email or a Gmail message
  POST /conversations/{id}/turns -> send a follow-up chat instruction to a conversation

Run:
    pip install fastapi uvicorn
    uvicorn main:app --reload

Requires agents.py in the same directory.
"""

import os

from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware

import auth
import conversations
import gmail
from db import init_db

FRONTEND_URL = os.environ.get("FRONTEND_URL", "http://localhost:5173")

# Frontend (Vercel) and backend (Railway) live on different domains in production,
# so the session cookie must be SameSite=None; Secure to survive cross-site fetches.
# Locally frontend/backend are both http://localhost, where SameSite=None; Secure
# cookies get dropped by the browser, so Lax + non-secure is required there instead.
IS_PRODUCTION = FRONTEND_URL.startswith("https://")

app = FastAPI(title="RFP Pricing Agent API", version="0.1.0")

init_db()

app.add_middleware(
    SessionMiddleware,
    secret_key=os.environ["SESSION_SECRET_KEY"],
    same_site="none" if IS_PRODUCTION else "lax",
    https_only=IS_PRODUCTION,
)

app.add_middleware(
    CORSMiddleware,
    # allow_origins=[FRONTEND_URL],
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(gmail.router)
app.include_router(conversations.router)


@app.get("/")
def root():
    return {"message": "RFP Pricing Agent API is running. Use /gmail/messages or /conversations endpoints."}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)

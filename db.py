"""SQLite persistence: users, their Google OAuth tokens, and RFQ conversations
(each an agent-pipeline run that can accumulate follow-up turns and quote artifacts)."""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
)
from sqlalchemy.orm import declarative_base, sessionmaker

engine = create_engine("sqlite:///./app.db", connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    google_sub = Column(String, unique=True, index=True, nullable=False)
    email = Column(String, unique=True, nullable=False)
    name = Column(String)
    picture = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)


class OAuthToken(Base):
    __tablename__ = "oauth_tokens"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), unique=True, nullable=False)
    access_token = Column(String, nullable=False)
    refresh_token = Column(String, nullable=True)
    token_expiry = Column(DateTime, nullable=True)
    scope = Column(String)


class Conversation(Base):
    """One row per RFQ thread — what the sidebar lists. Accumulates many Turns."""

    __tablename__ = "conversations"
    __table_args__ = (UniqueConstraint("user_id", "gmail_message_id"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True, nullable=False)
    title = Column(String, nullable=False)
    source = Column(String, nullable=False)  # "manual_paste" | "gmail"
    gmail_message_id = Column(String, nullable=True, index=True)
    status = Column(String, nullable=False, default="active")  # active | ignored | archived
    product_name = Column(String, nullable=True)
    customer_name = Column(String, nullable=True)
    latest_price = Column(Float, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Turn(Base):
    """One row per human unit of interaction (initial RFQ submission, or a
    follow-up chat instruction). Groups the Steps it triggered."""

    __tablename__ = "turns"
    __table_args__ = (UniqueConstraint("conversation_id", "turn_index"),)

    id = Column(Integer, primary_key=True)
    conversation_id = Column(Integer, ForeignKey("conversations.id"), index=True, nullable=False)
    turn_index = Column(Integer, nullable=False)  # 0 = initial RFQ, 1,2,3... = follow-ups
    role = Column(String, nullable=False)  # "user" | "system"
    instruction_text = Column(Text, nullable=True)
    router_decision = Column(String, nullable=True)  # reprice | rationale_only | answer_question | ignored
    status = Column(String, nullable=False, default="running")  # running | completed | failed
    created_at = Column(DateTime, default=datetime.utcnow)


class Step(Base):
    """One row per pipeline step within a turn — renders the step timeline,
    colored by step_type (llm / deterministic / human)."""

    __tablename__ = "steps"

    id = Column(Integer, primary_key=True)
    turn_id = Column(Integer, ForeignKey("turns.id"), index=True, nullable=False)
    step_index = Column(Integer, nullable=False)
    agent_name = Column(String, nullable=False)
    step_type = Column(String, nullable=False)  # "llm" | "deterministic" | "human"
    input_json = Column(Text, nullable=True)
    output_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class QuoteArtifact(Base):
    """One row per generated deliverable (PDF / Gmail draft), attached to the
    turn that produced it."""

    __tablename__ = "quote_artifacts"

    id = Column(Integer, primary_key=True)
    conversation_id = Column(Integer, ForeignKey("conversations.id"), index=True, nullable=False)
    turn_id = Column(Integer, ForeignKey("turns.id"), index=True, nullable=False)
    kind = Column(String, nullable=False)  # "pdf" | "gmail_draft"
    file_path = Column(String, nullable=True)
    gmail_draft_id = Column(String, nullable=True)
    recommended_price = Column(Float, nullable=True)
    rationale = Column(Text, nullable=True)
    payment_terms = Column(Text, nullable=True)
    risk_flags = Column(Text, nullable=True)
    is_current = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)


def init_db():
    Base.metadata.create_all(engine)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

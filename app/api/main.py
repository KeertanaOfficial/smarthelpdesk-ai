from fastapi import FastAPI, HTTPException, Depends
from pydantic import BaseModel
from typing import Optional
import traceback
import uuid

from app.graph.workflow import build_graph

from app.models.state import (
    AgentState,
    TicketDraft,
)

from app.services.session_service import (
    get_session,
    save_session,
    clear_session,
)

from app.agents.ticket_create_agent import (
    ticket_create_agent,
)

from app.db.db import SessionLocal, init_db
from app.db.models import (
    Ticket,
    Conversation,
    DecisionLog,
    User,
)
from app.services.kb_ingest import ensure_kb_ingested
from app.core.security import (
    hash_password,
    verify_password,
    create_token_for_user,
    get_current_user,
    require_admin,
)

# ============================================================
# FastAPI App
# ============================================================

app = FastAPI(
    title="SmartHelpDesk AI",
    version="1.0.0",
)

# ============================================================
# Startup: make sure the SQLite tables exist before anything
# tries to write to them (tickets, conversations, decision_logs).
# Without this, a fresh container/DB file fails on first request
# with "no such table: decision_logs" (previously a manual step).
# ============================================================


@app.on_event("startup")
def on_startup():
    init_db()
    ensure_kb_ingested()


# ============================================================
# Build LangGraph Workflow
# ============================================================

workflow = build_graph(use_checkpointer=True)

# ============================================================
# Request Model
# ============================================================


class ChatRequest(BaseModel):
    message: str
    session_id: Optional[str] = None
    confirm: bool = False


class RegisterRequest(BaseModel):
    username: str
    email: str
    password: str


class LoginRequest(BaseModel):
    username: str
    password: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


# ============================================================
# Helper Functions
# ============================================================


def _to_dict(obj):

    if isinstance(obj, dict):
        return obj

    if hasattr(obj, "model_dump"):
        return obj.model_dump()

    return {}


def _build_graph_config(session_id: str):

    return {
        "configurable": {
            "thread_id": session_id,
            "checkpoint_ns": "",
        }
    }


# ============================================================
# Health Endpoint
# ============================================================


@app.get("/health")
def health():

    return {
        "status": "ok",
        "service": "smarthelpdesk-ai",
    }


# ============================================================
# Auth Endpoints
# ============================================================


@app.post("/auth/register")
def register(req: RegisterRequest):
    username = req.username.strip()
    email = req.email.strip().lower()

    if len(username) < 3:
        raise HTTPException(status_code=400, detail="Username must be at least 3 characters")
    if "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(status_code=400, detail="Please enter a valid email address")
    if len(req.password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters")

    db = SessionLocal()
    try:
        existing = (
            db.query(User)
            .filter((User.username == username) | (User.email == email))
            .first()
        )
        if existing:
            if existing.username == username:
                raise HTTPException(status_code=400, detail="Username already taken")
            raise HTTPException(status_code=400, detail="An account with that email already exists")

        user = User(username=username, email=email, hashed_password=hash_password(req.password))
        db.add(user)
        db.commit()
        db.refresh(user)

        token = create_token_for_user(db, user.id)
        return {"access_token": token, "username": user.username, "email": user.email}
    finally:
        db.close()


@app.post("/auth/login")
def login(req: LoginRequest):
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == req.username.strip()).first()

        if not user or not verify_password(req.password, user.hashed_password):
            raise HTTPException(status_code=401, detail="Invalid username or password")

        token = create_token_for_user(db, user.id)
        return {"access_token": token, "username": user.username, "email": user.email}
    finally:
        db.close()


@app.post("/auth/change-password")
def change_password(req: ChangePasswordRequest, current_user: User = Depends(get_current_user)):
    if len(req.new_password) < 6:
        raise HTTPException(status_code=400, detail="New password must be at least 6 characters")

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.id == current_user.id).first()

        if not user or not verify_password(req.current_password, user.hashed_password):
            raise HTTPException(status_code=401, detail="Current password is incorrect")

        user.hashed_password = hash_password(req.new_password)
        db.commit()

        return {"status": "ok"}
    finally:
        db.close()


@app.get("/auth/me")
def read_current_user(current_user: User = Depends(get_current_user)):
    """
    Lets the UI silently restore a session from a saved bearer token
    (e.g. a browser cookie) without re-prompting for username/password,
    as long as that token is still valid/unexpired.
    """
    return {"username": current_user.username, "email": current_user.email}


# ============================================================
# Reset Session
# ============================================================


@app.delete("/session/{session_id}")
def reset_session(session_id: str, current_user: User = Depends(get_current_user)):

    clear_session(session_id)

    return {
        "status": "cleared",
        "session_id": session_id,
    }


# ============================================================
# Main Chat Endpoint
# ============================================================


@app.post("/chat")
def chat(req: ChatRequest, current_user: User = Depends(get_current_user)):

    try:

        # ====================================================
        # Session Setup
        # ====================================================

        session_id = req.session_id or str(uuid.uuid4())

        session_data = get_session(session_id)

        # The account's own email (captured at registration) is always
        # the source of truth for ticket creation/status lookup, so
        # ticket_create_agent and ticket_status_agent never need to ask
        # for it conversationally.
        session_data["email"] = current_user.email

        awaiting = session_data.get("awaiting")

        config = _build_graph_config(session_id)

        print("\n================================================")
        print("Incoming Request")
        print(req.dict())
        print("Loaded Session")
        print(session_data)
        print("================================================\n")

        result = None

        # ====================================================
        # FLOW 1: Waiting For Email
        # ====================================================

        if awaiting == "email":

            draft = session_data.get("ticket_draft", {})

            ticket = TicketDraft(
                email=req.message.strip(),
                summary=draft.get("summary"),
                description=draft.get("description"),
                category=draft.get("category", "IT"),
                priority=draft.get("priority", "Medium"),
                confirmed=False,
            )

            state = AgentState(
                user_message=req.message,
                session_id=session_id,
                session=session_data,
                intent="create_ticket",
                domain="it",
                ticket=ticket,
            )

            result = ticket_create_agent(state)

        # ====================================================
        # FLOW 1b: Waiting For Ticket Description
        # ====================================================

        elif awaiting == "ticket_description":

            draft = session_data.get("ticket_draft", {})

            ticket = TicketDraft(
                email=draft.get("email"),
                summary=None,
                description=None,
                category=draft.get("category", "IT"),
                priority=draft.get("priority", "Medium"),
                confirmed=False,
            )

            state = AgentState(
                user_message=req.message,
                session_id=session_id,
                session=session_data,
                intent="create_ticket",
                domain="it",
                ticket=ticket,
            )

            # This message IS the answer to "what's the issue?" -- never
            # screen it as a generic trigger phrase.
            state.session["_description_provided"] = True

            result = ticket_create_agent(state)

        # ====================================================
        # FLOW 2: Waiting For Confirmation
        # ====================================================

        elif awaiting == "confirmation":

            draft = session_data.get("ticket_draft", {})

            ticket = TicketDraft(
                email=draft.get("email"),
                summary=draft.get("summary"),
                description=draft.get("description"),
                category=draft.get("category", "IT"),
                priority=draft.get("priority", "Medium"),
                confirmed=(
                    req.confirm
                    or req.message.lower().strip()
                    in ["confirm", "yes", "y"]
                ),
            )

            state = AgentState(
                user_message=req.message,
                session_id=session_id,
                session=session_data,
                intent="create_ticket",
                domain="it",
                ticket=ticket,
            )

            result = ticket_create_agent(state)

        # ====================================================
        # FLOW 3: Standard Workflow
        # ====================================================

        else:

            state = AgentState(
                user_message=req.message,
                session_id=session_id,
                session=session_data,
            )

            result = workflow.invoke(
                state,
                config=config,
            )

        # ====================================================
        # Convert Result
        # ====================================================

        result_dict = _to_dict(result)

        print("\n================================================")
        print("WORKFLOW RESULT")
        print(result_dict)
        print("================================================\n")

        # ====================================================
        # Save Session
        # ====================================================

        session_payload = result_dict.get("session", {})

        save_session(
            session_id=session_id,
            email=session_payload.get("email"),
            history=session_payload.get("history", []),
            ticket_draft=session_payload.get(
                "ticket_draft",
                {},
            ),
            awaiting=session_payload.get("awaiting"),
        )

        # ====================================================
        # Return API Response
        # ====================================================

        return {
            "answer": result_dict.get("answer", ""),
            "intent": result_dict.get("intent"),
            "domain": result_dict.get("domain"),
            "session_id": session_id,
            "related_questions": result_dict.get(
                "related_questions",
                [],
            ),
        }

    except Exception as e:

        traceback.print_exc()

        return {
            "answer": "",
            "error": str(e),
            "session_id": req.session_id,
        }

# ============================================================
# ADMIN APIs
# ============================================================
# ============================================================
# ADMIN APIs
# ============================================================

from app.db.db import SessionLocal
from app.db.models import Ticket, Conversation, DecisionLog


@app.get("/admin/summary")
def admin_summary(current_user: User = Depends(require_admin)):
    db = SessionLocal()

    try:
        return {
            "tickets": db.query(Ticket).count(),
            "conversations": db.query(Conversation).count(),
            "decisions": db.query(DecisionLog).count(),
        }

    finally:
        db.close()


@app.get("/admin/tickets")
def admin_tickets(current_user: User = Depends(require_admin)):
    db = SessionLocal()

    try:
        tickets = db.query(Ticket).all()

        results = []

        for t in tickets:
            results.append({
                "id": getattr(t, "id", None),
                "ticket_id": getattr(t, "ticket_id", None),
                "email": getattr(t, "email", None),
                "summary": getattr(t, "summary", None),
                "description": getattr(t, "description", None),
                "category": getattr(t, "category", None),
                "priority": getattr(t, "priority", None),
                "status": getattr(t, "status", None),
                "created_at": str(getattr(t, "created_at", "")),
            })

        return results

    finally:
        db.close()


@app.get("/admin/conversations")
def admin_conversations(current_user: User = Depends(require_admin)):
    db = SessionLocal()

    try:
        conversations = db.query(Conversation).all()

        results = []

        for c in conversations:
            results.append({
                "id": getattr(c, "id", None),
                "session_id": getattr(c, "session_id", None),
                "user_message": getattr(c, "user_message", None),
                "assistant_response": getattr(c, "assistant_response", None),
                "intent": getattr(c, "intent", None),
                "domain": getattr(c, "domain", None),
                "created_at": str(getattr(c, "created_at", "")),
            })

        return results

    finally:
        db.close()


@app.get("/admin/decisions")
def admin_decisions(current_user: User = Depends(require_admin)):
    db = SessionLocal()

    try:
        decisions = db.query(DecisionLog).all()

        results = []

        for d in decisions:
            results.append({
                "id": getattr(d, "id", None),
                "session_id": getattr(d, "session_id", None),
                "step": getattr(d, "step", None),
                "input": getattr(d, "input", None),
                "output": getattr(d, "output", None),
                "extra_data": getattr(d, "extra_data", None),
                "created_at": str(getattr(d, "created_at", "")),
            })

        return results

    finally:
        db.close()

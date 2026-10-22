import re

from app.models.state import AgentState
from app.services.ticket_service import get_ticket_service


# Generic, content-free phrases that just ask to open a ticket without
# describing the actual problem (e.g. the old "Create Ticket" quick
# action, or a user just saying "I need to create a support ticket").
# These should never be used verbatim as the ticket summary/description.
_GENERIC_TICKET_PHRASES = [
    r"^i('d| would)? (need|want) (to )?(create|open|file|raise|submit|log) (an?|the)? ?(it |support )?ticket\.?$",
    r"^(please )?(create|open|file|raise|submit|log) (an?|the)? ?(it |support )?ticket\.?$",
    r"^i('ve| have) (got )?an? (issue|problem)\.?$",
    r"^i need (it )?(help|support)\.?$",
    r"^(can|could) you help me\.?$",
    r"^something('s| is) (wrong|broken|not working)\.?$",
    r"^i need (to )?(report|log) (an?|the)? (issue|problem)\.?$",
]


def _is_generic_ticket_request(text: str) -> bool:
    normalized = text.strip().lower()
    return any(re.match(pattern, normalized) for pattern in _GENERIC_TICKET_PHRASES)


def ticket_create_agent(state: AgentState) -> AgentState:
    ticket = state.ticket

    # Set by the /chat endpoint's "ticket_description" follow-up flow:
    # the user has just answered "what's the issue?", so this message
    # IS the real description and should not be screened as generic.
    description_provided = state.session.pop("_description_provided", False)

    # Extract email if present
    email_match = re.search(r'[\w\.-]+@[\w\.-]+\.\w+', state.user_message)

    raw_message = state.user_message

   # Remove ticket creation filler words
    clean_message = re.sub(
            r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",
            "",
            raw_message,
        ).strip()

    # Cleanup spaces
    clean_message = " ".join(clean_message.split())

    # If all we have is a generic "create a ticket" style phrase (or
    # nothing at all, once any email is stripped out) and we don't
    # already have a real description on file, ask the user what the
    # actual issue is instead of using the trigger phrase as the summary.
    if (
        not description_provided
        and not ticket.description
        and (not clean_message or _is_generic_ticket_request(clean_message))
    ):
        state.answer = (
            "Sure — could you briefly describe the issue you'd like to report? "
            "That way I can include the right details in your ticket."
        )

        state.session["awaiting"] = "ticket_description"

        state.session["ticket_draft"] = {
            "email": ticket.email,
            "summary": ticket.summary,
            "description": ticket.description,
            "category": ticket.category,
            "priority": ticket.priority,
        }

        return state

    # Fallback (shouldn't normally hit this now that the generic/empty
    # case is handled above, but keep as a last-resort safety net)
    if not clean_message:
        clean_message = "General IT Issue"

    # Title / Summary
    if not ticket.summary:
        ticket.summary = clean_message

    # Description
    if not ticket.description:
        ticket.description = f"User reported issue: {clean_message}"
        
    if not ticket.category:
        ticket.category = "IT"

    if not ticket.priority:
        ticket.priority = "Medium"

    # Reuse remembered email
    if not ticket.email:
        remembered_email = state.session.get("email")

        if remembered_email:
            ticket.email = remembered_email
        else:
            state.answer = (
                "Please provide your work email address "
                "to create the ticket."
            )

            state.session["awaiting"] = "email"

            state.session["ticket_draft"] = {
                "summary": ticket.summary,
                "description": ticket.description,
                "category": ticket.category,
                "priority": ticket.priority,
            }

            return state

    # Confirmation step
    if not ticket.confirmed:
        state.answer = f"""
Please confirm your ticket details:

• Email: {ticket.email}\n
• Summary: {ticket.summary}\n
• Description: {ticket.description}\n
• Category: {ticket.category}\n
• Priority: {ticket.priority}\n

Reply with 'confirm' to create the ticket.
"""

        state.session["awaiting"] = "confirmation"

        state.session["ticket_draft"] = {
            "email": ticket.email,
            "summary": ticket.summary,
            "description": ticket.description,
            "category": ticket.category,
            "priority": ticket.priority,
        }

        return state

    # Prevent duplicate creation
    if state.session.get("ticket_created"):
        state.answer = (
            f"Ticket already created.\n\n"
            f"Ticket ID: {state.session.get('last_ticket_id')}"
        )
        return state

    # Create ticket
    try:
        svc = get_ticket_service()

        created = svc.create_ticket({
            "email": ticket.email,
            "summary": ticket.summary,
            "description": ticket.description,
            "category": ticket.category,
            "priority": ticket.priority,
        })

        ticket.ticket_id = created["ticket_id"]

        # Persist memory
        state.session["email"] = ticket.email
        state.session["ticket_created"] = True
        state.session["last_ticket_id"] = ticket.ticket_id
        state.session["awaiting"] = None

        state.answer = f"""
✅ Ticket created successfully!

• Ticket ID: {ticket.ticket_id}

• Status: {created.get("status", "Open")}

You can ask 'what is the status of my tickets?' anytime.
"""

    except Exception as e:
        state.answer = f"Failed to create ticket: {str(e)}"

    return state
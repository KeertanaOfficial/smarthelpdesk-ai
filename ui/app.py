"""
SmartHelpDesk Copilot - Streamlit Chat UI

Run:
python -m streamlit run ui/app.py
"""

import os
import uuid
from datetime import datetime, timedelta

import requests
import streamlit as st
import extra_streamlit_components as stx

# ============================================================
# CONFIG
# ============================================================

# Backend base URL is configurable via env var so this works both
# locally (127.0.0.1) and in Docker (e.g. http://smarthelpdesk:8000)
# without editing code. Falls back to localhost for local dev.
API_BASE_URL = os.getenv("API_URL", "http://127.0.0.1:8000")
API_URL = f"{API_BASE_URL}/chat"
RESET_BASE_URL = f"{API_BASE_URL}/session"
LOGIN_URL = f"{API_BASE_URL}/auth/login"
REGISTER_URL = f"{API_BASE_URL}/auth/register"
CHANGE_PASSWORD_URL = f"{API_BASE_URL}/auth/change-password"

st.set_page_config(
    page_title="SmartHelpDesk Copilot",
    page_icon="💬",
    layout="wide",
)

# Optional styling so the page feels cleaner
st.markdown(
    """
    <style>
        .block-container {
            padding-top: 2rem;
            padding-bottom: 6rem;
        }

        section[data-testid="stSidebar"] {
            min-width: 360px !important;
            max-width: 420px !important;
        }

        .suggestion-header {
            font-size: 1.05rem;
            font-weight: 600;
            margin-top: 0.5rem;
            margin-bottom: 0.5rem;
        }

        .quick-actions-header {
            font-size: 1rem;
            font-weight: 600;
            margin-top: 1rem;
            margin-bottom: 0.5rem;
        }
    </style>
    """,
    unsafe_allow_html=True,
)

# ============================================================
# SESSION STATE
# ============================================================

if "session_id" not in st.session_state:
    st.session_state.session_id = str(uuid.uuid4())

if "messages" not in st.session_state:
    st.session_state.messages = []

if "auth_email" not in st.session_state:
    st.session_state.auth_email = None

if "pending_query" not in st.session_state:
    st.session_state.pending_query = None

if "access_token" not in st.session_state:
    st.session_state.access_token = None

if "auth_username" not in st.session_state:
    st.session_state.auth_username = None

# ============================================================
# PERSISTENT LOGIN ("Remember me")
# ============================================================
# A browser cookie holding the bearer token, so a user who already
# created an account doesn't have to log in again every time they
# come back -- as long as the (server-side, 7-day) token is still
# valid. The cookie itself is set/cleared on login/register/logout
# below.

COOKIE_NAME = "smarthelpdesk_token"
cookie_manager = stx.CookieManager(key="cookie_manager")

if not st.session_state.access_token:
    saved_token = cookie_manager.get(cookie=COOKIE_NAME)
    if saved_token:
        try:
            resp = requests.get(
                f"{API_BASE_URL}/auth/me",
                headers={"Authorization": f"Bearer {saved_token}"},
                timeout=15,
            )
            if resp.status_code == 200:
                data = resp.json()
                st.session_state.access_token = saved_token
                st.session_state.auth_username = data["username"]
                st.session_state.auth_email = data.get("email")
                st.rerun()
            else:
                # Expired/invalid -- stop carrying around a dead cookie.
                cookie_manager.delete(COOKIE_NAME, key="delete_stale_cookie")
        except Exception:
            # Backend unreachable -- fall through to the normal login screen.
            pass

# ============================================================
# LOGIN / REGISTER GATE
# ============================================================
# Nothing below this runs until the user is authenticated. Every
# backend call this app makes requires a valid bearer token, so there
# is no point rendering the chat UI before login succeeds.

def _auth_headers():
    return {"Authorization": f"Bearer {st.session_state.access_token}"}


if not st.session_state.access_token:
    st.title("\U0001F510 SmartHelpDesk Copilot")
    st.caption("Sign in or create an account to continue.")

    _, center_col, _ = st.columns([1, 2.4, 1])
    with center_col:
        login_col, register_col = st.columns(2, gap="large")

        with login_col:
            st.subheader("Log in")
            with st.form("login_form"):
                login_username = st.text_input("Username", key="login_username")
                login_password = st.text_input("Password", type="password", key="login_password")
                submitted = st.form_submit_button("Log in", use_container_width=True)

            if submitted:
                try:
                    resp = requests.post(
                        LOGIN_URL,
                        json={"username": login_username, "password": login_password},
                        timeout=30,
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        st.session_state.access_token = data["access_token"]
                        st.session_state.auth_username = data["username"]
                        st.session_state.auth_email = data.get("email")
                        cookie_manager.set(
                            COOKIE_NAME,
                            data["access_token"],
                            expires_at=datetime.now() + timedelta(days=7),
                            key="set_cookie_login",
                        )
                        st.rerun()
                    else:
                        detail = resp.json().get("detail", "Login failed")
                        st.error(detail)
                except Exception as e:
                    st.error(f"Could not reach the server: {e}")

        with register_col:
            st.subheader("Create account")
            with st.form("register_form"):
                reg_username = st.text_input("Choose a username", key="reg_username")
                reg_email = st.text_input("Email", key="reg_email", placeholder="you@company.com")
                reg_password = st.text_input("Choose a password", type="password", key="reg_password")
                reg_submitted = st.form_submit_button("Create account", use_container_width=True)

            if reg_submitted:
                try:
                    resp = requests.post(
                        REGISTER_URL,
                        json={"username": reg_username, "email": reg_email, "password": reg_password},
                        timeout=30,
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        st.session_state.access_token = data["access_token"]
                        st.session_state.auth_username = data["username"]
                        st.session_state.auth_email = data.get("email")
                        cookie_manager.set(
                            COOKIE_NAME,
                            data["access_token"],
                            expires_at=datetime.now() + timedelta(days=7),
                            key="set_cookie_register",
                        )
                        st.rerun()
                    else:
                        detail = resp.json().get("detail", "Registration failed")
                        st.error(detail)
                except Exception as e:
                    st.error(f"Could not reach the server: {e}")

    st.stop()

# ============================================================
# SUGGESTED QUESTIONS
# ============================================================

SUGGESTIONS = {
    "🍃 Leave": [
        "How many paid leave days do employees get per year?",
        "How do I apply for sick leave?",
    ],
    "💰 Payroll": [
        "When is salary credited each month?",
        "How do I submit tax declarations?",
        "How do I download my payslip?",
        "How do I update bank account information?",
    ],
    "🧾 Reimbursement": [
        "What expenses are eligible for reimbursement?",
    ],
    "🏥 Benefits": [
        "What health insurance benefits are provided?",
        "What is the 401(k) matching policy?",
    ],
    "🙋 Onboarding": [
        "What should I do on my first day?",
        "When will I receive my laptop?",
        "How do I activate my employee ID badge?",
    ],
    "📈 Performance": [
        "How does the annual performance review work?",
        "How are bonuses calculated?",
    ],
    "🔐 IT Support": [
        "How do I reset my password?",
        "What should I do if my account gets locked?",
        "How do I set up VPN access?",
        "My VPN is not working",
        "How do I set up MFA?",
        "How do I configure company email on my mobile device?",
        "Which software applications are pre-approved?",
        "How do I request a new laptop?",
        "How do I connect to corporate Wi-Fi?",
        "How do I raise an IT support ticket?",
    ],
}

# ============================================================
# HELPERS
# ============================================================

def append_message(role: str, content: str):
    st.session_state.messages.append(
        {
            "role": role,
            "content": content,
        }
    )


def call_api(message: str):
    payload = {
        "message": message,
        "session_id": st.session_state.session_id,
    }

    resp = requests.post(API_URL, json=payload, headers=_auth_headers(), timeout=120)
    resp.raise_for_status()
    return resp.json()


def render_messages():
    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])


def reset_conversation():
    try:
        requests.delete(
            f"{RESET_BASE_URL}/{st.session_state.session_id}",
            headers=_auth_headers(),
            timeout=10,
        )
    except Exception:
        # Ignore backend reset failures and still clear frontend state
        pass

    st.session_state.session_id = str(uuid.uuid4())
    st.session_state.messages = []
    st.session_state.pending_query = None


def trigger_prompt(prompt_text: str):
    st.session_state.pending_query = prompt_text
    st.rerun()


# ============================================================
# SIDEBAR
# ============================================================

with st.sidebar:
    with st.expander(f"👤 {st.session_state.auth_username} — Account Settings", expanded=False):
        if st.session_state.auth_email:
            st.caption(f"Signed in as **{st.session_state.auth_username}** ({st.session_state.auth_email})")
        else:
            st.caption(f"Signed in as **{st.session_state.auth_username}**")

        st.markdown("**Change Password**")
        with st.form("change_password_form"):
            cp_current = st.text_input("Current password", type="password", key="cp_current")
            cp_new = st.text_input("New password", type="password", key="cp_new")
            cp_confirm = st.text_input("Confirm new password", type="password", key="cp_confirm")
            cp_submitted = st.form_submit_button("Update Password", use_container_width=True)

        if cp_submitted:
            if not cp_current or not cp_new or not cp_confirm:
                st.warning("Please fill in all three fields.")
            elif cp_new != cp_confirm:
                st.warning("New password and confirmation don't match.")
            elif len(cp_new) < 6:
                st.warning("New password must be at least 6 characters.")
            else:
                try:
                    resp = requests.post(
                        CHANGE_PASSWORD_URL,
                        json={"current_password": cp_current, "new_password": cp_new},
                        headers=_auth_headers(),
                        timeout=30,
                    )
                    if resp.status_code == 200:
                        st.success("Password updated.")
                    else:
                        detail = resp.json().get("detail", "Could not update password")
                        st.error(detail)
                except Exception as e:
                    st.error(f"Could not reach the server: {e}")

    st.divider()

    st.subheader("Try asking:")
    st.markdown('<div class="suggestion-header">💡 Suggested Questions</div>', unsafe_allow_html=True)

    for category, questions in SUGGESTIONS.items():
        with st.expander(category, expanded=False):
            for q in questions:
                if st.button(q, key=f"btn_{category}_{q}", use_container_width=True):
                    trigger_prompt(q)



# ============================================================
# MAIN CHAT UI
# ============================================================

header_title_col, header_whatcan_col, header_newconv_col, header_logout_col = st.columns([4.6, 1.8, 1.4, 1.4])
with header_title_col:
    st.title("💬 SmartHelpDesk Copilot")
with header_whatcan_col:
    st.write("")
    if st.button("❓ What can I ask?", use_container_width=True):
        trigger_prompt("What can you help me with?")
with header_newconv_col:
    st.write("")
    if st.button("New Conversation", use_container_width=True):
        reset_conversation()
        st.rerun()
with header_logout_col:
    st.write("")
    if st.button("Log out", use_container_width=True):
        st.session_state.access_token = None
        st.session_state.auth_username = None
        st.session_state.auth_email = None
        st.session_state.messages = []
        try:
            cookie_manager.delete(COOKIE_NAME, key="delete_cookie_logout")
        except KeyError:
            pass
        st.rerun()
st.caption(
    "Ask questions about HR policies, IT support, password resets, VPN issues, or ticket status."
)
st.caption(
    "I can also open a support ticket when something needs a human to follow up, and check the "
    "status of a ticket you've already filed. Not sure where to start? Tap \u201cWhat can I ask?\u201d above, "
    "or browse topics and quick actions in the sidebar."
)

render_messages()

# ============================================================
# CHAT INPUT
# ============================================================

# Keep chat input ALWAYS visible.
manual_prompt = st.chat_input("Type your message...")

# If a sidebar prompt was clicked, use that first.
selected_prompt = st.session_state.pending_query

prompt = selected_prompt if selected_prompt else manual_prompt

# Once consumed, clear pending query so the user can keep typing manually.
if selected_prompt:
    st.session_state.pending_query = None

if prompt:
    append_message("user", prompt)

    with st.chat_message("user"):
        st.markdown(prompt)

    try:
        response = call_api(prompt)
        answer = response.get("answer", "").strip()

        if not answer:
            answer = "I couldn't generate a response."

        append_message("assistant", answer)

        with st.chat_message("assistant"):
            st.markdown(answer)

    except Exception as e:
        error_msg = f"Backend error: {str(e)}"
        append_message("assistant", error_msg)

        with st.chat_message("assistant"):
            st.error(error_msg)

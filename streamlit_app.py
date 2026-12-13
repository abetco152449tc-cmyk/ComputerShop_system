
import extra_streamlit_components as stx
import streamlit as st

import ui
from database import MIN_PASSWORD_LENGTH
from streamlit_db import get_db

st.set_page_config(
    page_title="ComShop",
    page_icon=str(ui.IMAGES_DIR / "icon.png"),
    layout="wide",
)

COOKIE_NAME = "comshop_session"

db = get_db()
cookies = stx.CookieManager(key="cookie_manager")
st.session_state.setdefault("comshop_user", None)


# ------------------------------------------------------------ cookie helpers

def saved_token():
    """The login token stored in the browser, if any."""
    token = cookies.get(COOKIE_NAME) or st.context.cookies.get(COOKIE_NAME)
    return token if isinstance(token, str) else None


def remove_cookie(key):
    """Delete the login cookie from the browser if it is there."""
    if COOKIE_NAME in cookies.cookies:
        cookies.delete(COOKIE_NAME, key=key)


def sign_in(user):
    """Remember the user in this session and (on the next run) in a cookie."""
    token, expires_at = db.create_login_session(user["id"])
    st.session_state["comshop_user"] = {
        "id": user["id"], "username": user["username"], "role": user["role"],
        "must_change_password": user["must_change_password"],
    }
    st.session_state["auth_token"] = token
    st.session_state["pending_cookie"] = (token, expires_at)
    st.rerun()


@st.dialog("Log out?")
def confirm_logout():
    st.write("You'll need to sign in again to use ComShop.")
    cancel, confirm = st.columns(2)
    if cancel.button("Cancel", width="stretch"):
        st.rerun()
    if confirm.button("Log out", type="primary", width="stretch"):
        db.revoke_login_session(st.session_state.get("auth_token") or saved_token())
        for key in list(st.session_state):
            if key != "comshop_db":
                del st.session_state[key]
        st.session_state["comshop_user"] = None
        st.session_state["remove_cookie"] = True
        st.rerun()


# ----------------------------------------------------- restore a saved login

if st.session_state["comshop_user"] is None:
    token = saved_token()
    restored = db.get_user_for_login_session(token)
    if restored:
        st.session_state["comshop_user"] = dict(restored)
        st.session_state["auth_token"] = token
    elif token or st.session_state.pop("remove_cookie", False):
        remove_cookie(key="remove_stale_cookie")


# --------------------------------------------------------------- login screen

def card_screen_style():
    """Background image, no sidebar, and a centered card (login-style screens)."""
    background = ui.image_data_uri("Computer Shop Management System Assets (1).png")
    st.html(f"""
    <style>
    .stApp {{
        background: linear-gradient(rgba(8,10,15,.25), rgba(8,10,15,.25)),
                    url("{background}") center / cover fixed;
    }}
    header[data-testid="stHeader"] {{ background: transparent; }}
    section[data-testid="stSidebar"],
    [data-testid="stSidebarCollapsedControl"] {{ display: none; }}
    [data-testid="stMainBlockContainer"] {{ max-width: 460px; padding: 12vh 1rem 2rem; }}
    .st-key-login_card {{
        background: rgba(18, 21, 29, .86);
        backdrop-filter: blur(14px);
        border: 1px solid rgba(255, 201, 40, .35);
        border-radius: 18px;
        padding: 2rem 2rem 1.75rem;
        box-shadow: 0 24px 60px rgba(0, 0, 0, .45);
    }}
    .st-key-login_card [data-testid="stForm"] {{ border: 0; padding: 0; }}
    /* Hide the "Press Enter to submit form" hint and Edge's extra password eye */
    [data-testid="InputInstructions"] {{ display: none; }}
    input[type="password"]::-ms-reveal,
    input[type="password"]::-ms-clear {{ display: none; }}
    .st-key-login_card [data-testid="stCaptionContainer"] {{ text-align: center; }}
    .st-key-login_features p {{ color: #C9CDD4; font-size: .875rem; }}
    </style>
    """)


def login_screen():
    card_screen_style()
    with st.container(key="login_card"):
        with st.container(horizontal_alignment="center"):
            st.image(str(ui.IMAGES_DIR / "icon.png"), width=64)
        st.markdown("### Computer Shop", text_alignment="center", anchors=False)
        st.caption("Management System")
        with st.form("login_form", border=False):
            username = st.text_input(
                "Username", placeholder="Enter your username", icon=":material/person:",
            )
            password = st.text_input(
                "Password", type="password", placeholder="Enter your password",
                icon=":material/lock:",
            )
            submitted = st.form_submit_button(
                "Sign in", type="primary", width="stretch", icon=":material/login:",
            )
        if submitted:
            user = db.authenticate(username.strip(), password)
            if user:
                sign_in(user)
            st.error("Incorrect username or password.", icon=":material/error:")

    st.container(key="login_features").markdown(
        ":material/computer: Manage units &nbsp;·&nbsp; :material/timer: Track rentals "
        "&nbsp;·&nbsp; :material/analytics: View reports",
        text_alignment="center",
    )


if st.session_state["comshop_user"] is None:
    # Register the login screen as the only page so the sidebar menu from a
    # previous sign-in is cleared (Streamlit keeps the last menu otherwise).
    st.navigation([st.Page(login_screen, title="Sign in", icon=":material/login:")],
                  position="hidden").run()
    st.stop()


# --------------------------------------------------------- signed-in layout

if pending := st.session_state.pop("pending_cookie", None):
    token, expires_at = pending
    cookies.set(
        COOKIE_NAME, token, key="save_login_cookie", path="/", expires_at=expires_at,
        secure=str(st.context.url or "").startswith("https://"), same_site="strict",
    )

user = st.session_state["comshop_user"]
ui.apply_theme()


def password_change_screen():
    """Shown instead of the app until a flagged user picks their own password."""
    card_screen_style()
    with st.container(key="login_card"):
        with st.container(horizontal_alignment="center"):
            st.image(str(ui.IMAGES_DIR / "icon.png"), width=64)
        st.markdown("### Choose a new password", text_alignment="center", anchors=False)
        st.caption(f"Hi {user['username']}! For security, replace the password you were "
                   "given with one only you know.")
        with st.form("first_password", border=False):
            current = st.text_input("Current password", type="password")
            new = st.text_input("New password", type="password",
                                help=f"At least {MIN_PASSWORD_LENGTH} characters.")
            repeat = st.text_input("Repeat new password", type="password")
            submitted = st.form_submit_button("Save and continue", type="primary",
                                              width="stretch", icon=":material/lock_reset:")
        if submitted:
            if new != repeat:
                st.error("The new passwords don't match.")
            else:
                try:
                    db.change_own_password(user["id"], current, new)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    # Changing a password signs out every device; sign this one back in.
                    token, expires_at = db.create_login_session(user["id"])
                    st.session_state["auth_token"] = token
                    st.session_state["pending_cookie"] = (token, expires_at)
                    user["must_change_password"] = 0
                    ui.flash("Password changed. Welcome to ComShop!")
                    st.rerun()
    if st.button("Log out", icon=":material/logout:", type="tertiary", width="stretch"):
        confirm_logout()


if user.get("must_change_password"):
    st.navigation([st.Page(password_change_screen, title="Choose a new password",
                           icon=":material/lock_reset:")], position="hidden").run()
    st.stop()

st.logo(str(ui.IMAGES_DIR / "logo_wide.png"), size="large",
        icon_image=str(ui.IMAGES_DIR / "icon.png"))

account_page = st.Page("app_pages/account.py", title="My account", icon=":material/manage_accounts:")
rentals_page = st.Page("app_pages/rentals.py", title="Rentals", icon=":material/timer:")
services_page = st.Page("app_pages/services.py", title="Printing and scanning", icon=":material/print:")

if user["role"] == "admin":
    pages = {
        "Overview": [
            st.Page("app_pages/home.py", title="Dashboard", icon=":material/dashboard:", default=True),
        ],
        "Front desk": [rentals_page, services_page],
        "Manage": [
            st.Page("app_pages/customers.py", title="Customers", icon=":material/group:"),
            st.Page("app_pages/units.py", title="Computer units", icon=":material/computer:"),
            st.Page("app_pages/users.py", title="Staff accounts", icon=":material/badge:"),
        ],
        "Records": [
            st.Page("app_pages/transactions.py", title="Transactions", icon=":material/receipt_long:"),
            st.Page("app_pages/reports.py", title="Reports", icon=":material/analytics:"),
        ],
        "Account": [account_page],
    }
else:
    pages = {
        "Overview": [
            st.Page("app_pages/staff_dashboard.py", title="Dashboard", icon=":material/dashboard:", default=True),
        ],
        "Front desk": [rentals_page, services_page],
        "Account": [account_page],
    }

page = st.navigation(pages)

with st.sidebar:
    st.caption(f"Signed in as **{user['username']}** · {user['role'].title()}")
    if st.button("Log out", icon=":material/logout:", width="stretch", key="logout"):
        confirm_logout()

page.run()

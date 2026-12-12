"""My account: see who you're signed in as and change your password."""

import streamlit as st

import ui
from database import MIN_PASSWORD_LENGTH
from streamlit_db import get_db

db = get_db()
me = ui.current_user()

ui.page_header("My account", "Your sign-in details.")

info_column, password_column = st.columns(2, gap="medium")

with info_column, ui.panel("Profile", ":material/account_circle:"):
    st.markdown(f"**Username:** {me.get('username')}")
    st.markdown(f"**Role:** {str(me.get('role')).title()}")
    st.caption("Ask an admin if you need a different username or role.")

with password_column, ui.panel("Change password", ":material/lock_reset:"):
    with st.form("change_password", border=False, clear_on_submit=True):
        current = st.text_input("Current password", type="password")
        new = st.text_input("New password", type="password",
                            help=f"At least {MIN_PASSWORD_LENGTH} characters.")
        repeat = st.text_input("Repeat new password", type="password")
        submitted = st.form_submit_button("Change password", type="primary", width="stretch")
    if submitted:
        if new != repeat:
            st.error("The new passwords don't match.")
        else:
            try:
                db.change_own_password(me["id"], current, new)
            except ValueError as exc:
                st.error(str(exc))
            else:
                # Changing the password signs out every device, so sign this one back in.
                token, expires_at = db.create_login_session(me["id"])
                st.session_state["auth_token"] = token
                st.session_state["pending_cookie"] = (token, expires_at)
                ui.flash("Password changed. Other devices have been signed out.")
                st.rerun()

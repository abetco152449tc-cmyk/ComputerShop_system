"""Create and reuse the database connection for a Streamlit session."""

import streamlit as st

from database import Database


def get_db():
    """Return this session's database connection, creating it when needed.

    If database.py was edited while the app was running, the stored connection
    belongs to the old code, so a fresh one is opened with the current code.
    """
    db = st.session_state.get("comshop_db")
    if not isinstance(db, Database):
        if db is not None:
            db.close()
        db = st.session_state["comshop_db"] = Database()  # same file as the desktop app
    return db

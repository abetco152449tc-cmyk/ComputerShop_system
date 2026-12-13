import sqlite3

import streamlit as st

from streamlit_db import get_db

st.set_page_config(page_title="Customer", page_icon="",  layout="wide")

db = get_db()
st.title("Customers")
st.caption("Manager your customer records.")


query = st.text_input("Search customers", type="search", placeholder="Enter customer name:")
customers = db.list_customers(query)

st.metric("Total Customers Found", len(customers))

if st.button("refresh Records"):
    st.rerun()

st.dataframe(
    [
        {
            "ID": row["id"],
            "Name": row["name"],
            "Contact": row["contact"] or "",
            "Address": row["address"] or "",
        }
        for row in customers
    ],
    hide_index=True,
    alt="Customer records",
)

left, right = st.columns(2)

with left:
    with st.form("add_customer_form", clear_on_submit=True):
        st.subheader("Add customer")
        name = st.text_input("Name", key="new_customer_name")
        contact = st.text_input("Contact number", key="new_customer_contact")
        address = st.text_input("Address", key="new_customer_address")
        add_submitted = st.form_submit_button("Add customer", type="primary")
    if add_submitted:
        if not name.strip():
            st.warning("Customer name is required.")
        try:
            db.save_customer(name, contact, address)
            st.success(f"Added {name.strip()}.")
            st.rerun()
        except ValueError as exc:
            st.error(str(exc))
        except sqlite3.IntegrityError as exc:
            st.error(f"Could not add customer: {exc}")

with right:
    st.subheader("Edit or delete")

    if customers:
        selected_id = st.selectbox(
            "Customer",
            [row["id"] for row in customers],
            format_func=lambda customer_id: next(
                row["name"] for row in customers if row["id"] == customer_id
            ),
            key="selected_customer_id",
        )
        selected = next(row for row in customers if row["id"] == selected_id)
        with st.form("edit_customer_form"):
            edit_name = st.text_input("Name", value=selected["name"])
            edit_contact = st.text_input("Contact number", value=selected["contact"] or "")
            edit_address = st.text_input("Address", value=selected["address"] or "")
            edit_submitted = st.form_submit_button("Save changes")
        if edit_submitted:
            if not edit_name.strip():
                st.warning("Customer is required.")
            else:
                try:
                    db.save_customer(edit_name, edit_contact, edit_address, selected_id)
                    st.success("Customer updated.")
                    st.rerun()
    
                except ValueError as exc:
                    st.error(str(exc))
                except sqlite3.IntegrityError as exc:

                    st.error(f"Could not update customer: {exc}")
                    confirm_delete = st.checkbox("Confirm deletion")
                    



        if st.button("Delete customer", key="delete_customer"):
            try:
                db.delete_customer(selected_id)
                st.success("Customer deleted.")
                st.rerun()
            except sqlite3.IntegrityError as exc:
                st.error(f"Customer has existing transactions and cannot be deleted: {exc}")
    else:
        st.info("Add a customer to enable editing and deletion.")

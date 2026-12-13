# ComShop Management System

A management system for a computer shop: computer rentals billed by the minute,
printing and scanning sales, customers, staff accounts, and sales reports.
Built with Python, Streamlit, and SQLite.

## Run it

```powershell
python -m pip install -r requirements.txt
python -m streamlit run streamlit_app.py
```

Open the address Streamlit prints (usually `http://localhost:8501`).

Default login: **admin** / **admin123**. On first sign-in you must choose a
new password before the app opens. The same applies to every new staff account
and to any account whose password an admin resets.

## What each role can do

| Page | Admin | Staff |
|---|:---:|:---:|
| Dashboard | ✓ | ✓ (their own sales) |
| Rentals: start a session, end it and take payment | ✓ | ✓ |
| Printing and scanning | ✓ | ✓ |
| Customers | ✓ | |
| Computer units: add, edit, set to maintenance, delete | ✓ | |
| Staff accounts: create logins, reset passwords | ✓ | |
| Transactions and receipts, void a payment (with a reason) | ✓ | |
| Reports with CSV download | ✓ | |
| My account: change your password | ✓ | ✓ |

Shop rules the app enforces:

- Rentals are charged per minute at the computer's hourly rate (minimum 1 minute).
- The bill is locked when the checkout window opens, so the customer pays exactly
  the amount shown. A checkout left open over 10 minutes must be reopened.
- A voided payment stays in the history (marked Voided, with who and why) but
  no longer counts in sales, reports, or the CSV.
- A computer that is in use can't be deleted or put into maintenance.
- Customers and computers with history can't be deleted, so reports stay correct.
  Put an old computer into Maintenance instead.
- You can't delete your own account or the last admin account.

## Where the code lives

| File | What it does |
|---|---|
| `streamlit_app.py` | Sign-in screen, "remember me" cookie, sidebar navigation |
| `app_pages/` | One file per page (`home.py` is the admin dashboard) |
| `ui.py` | Shared look: page header, KPI cards, panels, badges, charts, money/date formatting |
| `.streamlit/config.toml` | Theme colors, font, and sizes |
| `database.py` | All SQLite tables and shop rules. Errors are raised as `ValueError` with a message the pages show as-is |
| `streamlit_db.py` | Opens the database once per browser session |
| `main.py`, `app.py` | Older Tkinter desktop version that uses the same database |

To add a page: create a file in `app_pages/`, start it with
`ui.page_header(...)`, and register it in the `pages` dictionary in
`streamlit_app.py`.

## Data

Everything is stored in `comshop.db` next to the code. Back up that file to
back up the shop. To use a different file, set `COMSHOP_DB_PATH`.

## Tests

```powershell
python -m unittest -v
```

## Desktop version

`python main.py` starts the Tkinter app. It always opens the same `comshop.db`
as the web app, no matter which folder you start it from. Admins see every tab.
Staff see only Rentals and Printing / Scanning. Staff accounts and password
changes are managed in the web app.

This app is meant for use inside the shop. Don't expose it to the internet as-is.

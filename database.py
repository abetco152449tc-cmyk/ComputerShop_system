"""SQLite storage and business rules shared by both ComShop interfaces.

Every method that changes data checks the shop's rules first and raises
``ValueError`` with a message that can be shown to the user as-is.
"""

import csv
import hashlib
import io
import os
import secrets
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

ROLES = ("admin", "staff")
SERVICE_TYPES = ("Printing", "Scanning")
MIN_PASSWORD_LENGTH = 6
CHECKOUT_TIME_LIMIT = timedelta(minutes=10)  # how long a locked rental bill stays valid


def default_db_path():
    """The database both interfaces use: $COMSHOP_DB_PATH, else comshop.db next to this file."""
    return os.environ.get("COMSHOP_DB_PATH") or str(Path(__file__).with_name("comshop.db"))


def _day_range(start_date, end_date):
    """Turn two ISO dates into the first and last timestamp of that range."""
    return f"{start_date}T00:00:00", f"{end_date}T23:59:59.999999"


def _token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class Database:
    """Read and update customers, computers, rentals, users, and payments."""

    def __init__(self, db_path=None):
        """Open the database, create any missing tables, and add starter data."""
        self.db_path = str(Path(db_path or default_db_path()).resolve())
        self.connection = sqlite3.connect(self.db_path, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.create_tables()
        self.seed_data()

    # ------------------------------------------------------------------ setup

    def create_tables(self):
        """Create the tables used by the app and update older database files."""
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                password_salt TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'admin'
            );

            CREATE TABLE IF NOT EXISTS auth_sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS customers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                contact TEXT,
                address TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS computer_units (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                unit_number TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL DEFAULT 'Available',
                hourly_rate REAL NOT NULL DEFAULT 20.0
            );

            CREATE TABLE IF NOT EXISTS rental_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                customer_id INTEGER,
                unit_id INTEGER NOT NULL,
                start_time TEXT NOT NULL,
                end_time TEXT,
                status TEXT NOT NULL DEFAULT 'Active',
                hourly_rate REAL NOT NULL,
                rental_fee REAL NOT NULL DEFAULT 0,
                transaction_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
                FOREIGN KEY (customer_id) REFERENCES customers(id),
                FOREIGN KEY (unit_id) REFERENCES computer_units(id)
            );

            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                customer_id INTEGER,
                transaction_type TEXT NOT NULL,
                description TEXT NOT NULL,
                amount REAL NOT NULL,
                amount_paid REAL NOT NULL DEFAULT 0,
                change_due REAL NOT NULL DEFAULT 0,
                handled_by_user_id INTEGER,
                created_at TEXT NOT NULL,
                FOREIGN KEY (customer_id) REFERENCES customers(id),
                FOREIGN KEY (handled_by_user_id) REFERENCES users(id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS transaction_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                transaction_id INTEGER NOT NULL,
                item_type TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                unit_price REAL NOT NULL,
                line_total REAL NOT NULL,
                FOREIGN KEY (transaction_id) REFERENCES transactions(id) ON DELETE CASCADE
            );
            """
        )
        self._ensure_column(
            "transactions", "handled_by_user_id",
            "INTEGER REFERENCES users(id) ON DELETE SET NULL",
        )
        self._ensure_column(
            "rental_sessions", "transaction_id",
            "INTEGER REFERENCES transactions(id) ON DELETE SET NULL",
        )
        # 1 = the user must choose a new password at their next sign-in.
        self._ensure_column("users", "must_change_password", "INTEGER NOT NULL DEFAULT 0")
        # A voided transaction stays on record but no longer counts in totals.
        self._ensure_column("transactions", "voided_at", "TEXT")
        self._ensure_column(
            "transactions", "voided_by_user_id",
            "INTEGER REFERENCES users(id) ON DELETE SET NULL",
        )
        self._ensure_column("transactions", "void_reason", "TEXT")
        self.connection.commit()
        # Older databases: if the default admin still uses admin123, require a change.
        if self.authenticate("admin", "admin123"):
            self.connection.execute(
                "UPDATE users SET must_change_password=1 WHERE username='admin'"
            )
            self.connection.commit()

    def _ensure_column(self, table_name, column_name, definition):
        """Add a database column only when it is missing (for older files)."""
        columns = self.connection.execute(f"PRAGMA table_info({table_name})").fetchall()
        if not any(column["name"] == column_name for column in columns):
            self.connection.execute(
                f"ALTER TABLE {table_name} ADD COLUMN {column_name} {definition}"
            )

    def seed_data(self):
        """Add the default administrator and sample computers to an empty database."""
        if not self.connection.execute("SELECT 1 FROM users").fetchone():
            self.create_user("admin", "admin123", "admin")
        if not self.connection.execute("SELECT 1 FROM computer_units").fetchone():
            self.connection.executemany(
                "INSERT INTO computer_units (unit_number, status, hourly_rate) "
                "VALUES (?, 'Available', 20)",
                [(f"PC-{number:02d}",) for number in range(1, 11)],
            )
            self.connection.commit()

    def close(self):
        """Close the SQLite connection when the app exits."""
        self.connection.close()

    # ------------------------------------------------------------ users/login

    @staticmethod
    def hash_password(password, salt=None):
        """Return a secure password hash and its salt."""
        salt = salt or secrets.token_hex(16)
        password_hash = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt.encode("utf-8"), 120000
        ).hex()
        return password_hash, salt

    @staticmethod
    def _check_new_password(password):
        if len(password or "") < MIN_PASSWORD_LENGTH:
            raise ValueError(
                f"Password must be at least {MIN_PASSWORD_LENGTH} characters long."
            )

    def create_user(self, username, password, role="staff"):
        """Save a new user. They must choose their own password at first sign-in."""
        username = (username or "").strip()
        if not username:
            raise ValueError("Username is required.")
        if " " in username:
            raise ValueError("Username cannot contain spaces.")
        if role not in ROLES:
            raise ValueError("Role must be admin or staff.")
        self._check_new_password(password)
        password_hash, salt = self.hash_password(password)
        try:
            self.connection.execute(
                "INSERT INTO users (username, password_hash, password_salt, role, "
                "must_change_password) VALUES (?, ?, ?, ?, 1)",
                (username, password_hash, salt, role),
            )
        except sqlite3.IntegrityError:
            raise ValueError(f"The username '{username}' is already taken.") from None
        self.connection.commit()

    def list_users(self):
        """List every user account (without password data)."""
        return self.connection.execute(
            "SELECT id, username, role FROM users ORDER BY role, username"
        ).fetchall()

    def set_password(self, user_id, new_password, must_change=True):
        """Replace a user's password and sign them out everywhere.

        When an admin resets someone's password, ``must_change`` stays True so
        that person picks their own password at their next sign-in.
        """
        self._check_new_password(new_password)
        password_hash, salt = self.hash_password(new_password)
        self.connection.execute(
            "UPDATE users SET password_hash=?, password_salt=?, must_change_password=? "
            "WHERE id=?",
            (password_hash, salt, int(must_change), user_id),
        )
        self.connection.execute("DELETE FROM auth_sessions WHERE user_id=?", (user_id,))
        self.connection.commit()

    def change_own_password(self, user_id, current_password, new_password):
        """Change a password after confirming the current one."""
        row = self.connection.execute(
            "SELECT username FROM users WHERE id=?", (user_id,)
        ).fetchone()
        if not row or not self.authenticate(row["username"], current_password):
            raise ValueError("Your current password is incorrect.")
        if new_password == current_password:
            raise ValueError("Choose a password that is different from the current one.")
        self.set_password(user_id, new_password, must_change=False)

    def delete_user(self, user_id, acting_user_id):
        """Delete an account, but never your own or the last administrator."""
        if user_id == acting_user_id:
            raise ValueError("You cannot delete the account you are signed in with.")
        user = self.connection.execute(
            "SELECT role FROM users WHERE id=?", (user_id,)
        ).fetchone()
        if not user:
            raise ValueError("User not found.")
        if user["role"] == "admin":
            admins = self.connection.execute(
                "SELECT COUNT(*) FROM users WHERE role='admin'"
            ).fetchone()[0]
            if admins <= 1:
                raise ValueError("The last administrator account cannot be deleted.")
        self.connection.execute("DELETE FROM users WHERE id=?", (user_id,))
        self.connection.commit()

    def authenticate(self, username, password):
        """Return the matching user row when the supplied password is correct."""
        row = self.connection.execute(
            "SELECT * FROM users WHERE username = ?", (username,)
        ).fetchone()
        if not row:
            return None
        password_hash, _ = self.hash_password(password, row["password_salt"])
        return row if secrets.compare_digest(password_hash, row["password_hash"]) else None

    def create_login_session(self, user_id, lifetime_days=14):
        """Create a "remember me" token and return it with its expiry time."""
        token = secrets.token_urlsafe(32)
        now = datetime.now()
        expires_at = now + timedelta(days=lifetime_days)
        self.connection.execute(
            "DELETE FROM auth_sessions WHERE expires_at <= ?", (now.isoformat(),)
        )
        self.connection.execute(
            "INSERT INTO auth_sessions (token_hash, user_id, created_at, expires_at) "
            "VALUES (?, ?, ?, ?)",
            (_token_hash(token), user_id, now.isoformat(), expires_at.isoformat()),
        )
        self.connection.commit()
        return token, expires_at

    def get_user_for_login_session(self, token):
        """Find the user for a valid, unexpired login token."""
        if not token:
            return None
        return self.connection.execute(
            """SELECT u.id, u.username, u.role, u.must_change_password
               FROM auth_sessions s JOIN users u ON u.id = s.user_id
               WHERE s.token_hash = ? AND s.expires_at > ?""",
            (_token_hash(token), datetime.now().isoformat()),
        ).fetchone()

    def revoke_login_session(self, token):
        """Delete a login token so it can no longer be used."""
        if not token:
            return
        self.connection.execute(
            "DELETE FROM auth_sessions WHERE token_hash = ?", (_token_hash(token),)
        )
        self.connection.commit()

    def get_user_identity(self, username):
        """Look up a user's ID, username, and role."""
        return self.connection.execute(
            "SELECT id, username, role FROM users WHERE username = ?", (username,)
        ).fetchone()

    def list_transaction_handlers(self):
        """List users who can be shown as staff on transaction records."""
        return self.connection.execute(
            "SELECT id, username, role FROM users ORDER BY username"
        ).fetchall()

    # -------------------------------------------------------------- customers

    def list_customers(self, search=""):
        """List customers, optionally matching a name, contact, or address."""
        if search:
            pattern = f"%{search}%"
            return self.connection.execute(
                """SELECT * FROM customers
                   WHERE name LIKE ? OR contact LIKE ? OR address LIKE ?
                   ORDER BY name""",
                (pattern, pattern, pattern),
            ).fetchall()
        return self.connection.execute("SELECT * FROM customers ORDER BY name").fetchall()

    def customer_stats(self, day=None):
        """Count new customers on a day and customers with an active rental."""
        day = (day or date.today()).isoformat()
        new_today = self.connection.execute(
            "SELECT COUNT(*) FROM customers WHERE date(created_at) = ?", (day,)
        ).fetchone()[0]
        renting_now = self.connection.execute(
            """SELECT COUNT(DISTINCT customer_id) FROM rental_sessions
               WHERE customer_id IS NOT NULL AND status = 'Active'"""
        ).fetchone()[0]
        return {"new_today": new_today, "renting_now": renting_now}

    def save_customer(self, name, contact, address, customer_id=None):
        """Add a customer or update an existing customer's details."""
        name = (name or "").strip()
        contact = (contact or "").strip()
        address = (address or "").strip()
        if not name:
            raise ValueError("Customer name is required.")
        if customer_id:
            self.connection.execute(
                "UPDATE customers SET name=?, contact=?, address=? WHERE id=?",
                (name, contact, address, customer_id),
            )
        else:
            self.connection.execute(
                "INSERT INTO customers (name, contact, address, created_at) VALUES (?, ?, ?, ?)",
                (name, contact, address, datetime.now().isoformat()),
            )
        self.connection.commit()

    def delete_customer(self, customer_id):
        """Remove a customer who has no rentals or payments on record."""
        try:
            self.connection.execute("DELETE FROM customers WHERE id=?", (customer_id,))
        except sqlite3.IntegrityError:
            self.connection.rollback()
            raise ValueError(
                "This customer has rentals or payments on record, so they can't be "
                "deleted. Their history must stay for your reports."
            ) from None
        self.connection.commit()

    # ------------------------------------------------------------------ units

    def list_units(self):
        """List all computer units in unit-number order."""
        return self.connection.execute(
            "SELECT * FROM computer_units ORDER BY unit_number"
        ).fetchall()

    def save_unit(self, unit_number, hourly_rate, unit_id=None, status=None):
        """Add a computer or update its number, rate, and allowed status."""
        unit_number = (unit_number or "").strip().upper()
        if not unit_number:
            raise ValueError("Computer number is required.")
        rate = float(hourly_rate)
        if rate <= 0:
            raise ValueError("Hourly rate must be greater than zero.")
        if status is not None and status not in {"Available", "Maintenance"}:
            raise ValueError("Status must be Available or Maintenance.")
        try:
            if unit_id:
                if status is not None and self._unit_is_rented(unit_id):
                    raise ValueError("A computer that is in use cannot change status.")
                self.connection.execute(
                    "UPDATE computer_units SET unit_number=?, hourly_rate=?, "
                    "status=COALESCE(?, status) WHERE id=?",
                    (unit_number, rate, status, unit_id),
                )
            else:
                self.connection.execute(
                    "INSERT INTO computer_units (unit_number, status, hourly_rate) "
                    "VALUES (?, 'Available', ?)",
                    (unit_number, rate),
                )
        except sqlite3.IntegrityError:
            self.connection.rollback()
            raise ValueError(f"A computer named {unit_number} already exists.") from None
        self.connection.commit()

    def _unit_is_rented(self, unit_id):
        return self.connection.execute(
            "SELECT 1 FROM rental_sessions WHERE unit_id=? AND status='Active'", (unit_id,)
        ).fetchone() is not None

    def delete_unit(self, unit_id):
        """Remove a computer that has never been rented."""
        if self._unit_is_rented(unit_id):
            raise ValueError("End the active rental before deleting this computer.")
        try:
            self.connection.execute("DELETE FROM computer_units WHERE id=?", (unit_id,))
        except sqlite3.IntegrityError:
            self.connection.rollback()
            raise ValueError(
                "This computer has rental history, so it can't be deleted. "
                "Set its status to Maintenance to take it out of service instead."
            ) from None
        self.connection.commit()

    # ---------------------------------------------------------------- rentals

    def active_sessions(self):
        """List active rentals with their customer and computer details."""
        return self.connection.execute(
            """SELECT r.*, c.name AS customer_name, u.unit_number
               FROM rental_sessions r
               LEFT JOIN customers c ON c.id=r.customer_id
               JOIN computer_units u ON u.id=r.unit_id
               WHERE r.status='Active'
               ORDER BY r.start_time"""
        ).fetchall()

    def recent_rentals(self, limit=6):
        """List the most recently started rentals, active or completed."""
        return self.connection.execute(
            """SELECT r.id, r.start_time, r.end_time, r.status, r.rental_fee,
                      u.unit_number, c.name AS customer_name
               FROM rental_sessions r
               JOIN computer_units u ON u.id = r.unit_id
               LEFT JOIN customers c ON c.id = r.customer_id
               ORDER BY r.start_time DESC, r.id DESC LIMIT ?""",
            (limit,),
        ).fetchall()

    def rentals_per_day(self, start_date, end_date):
        """Return {iso_date: rental count} for rentals started in the range."""
        start, end = _day_range(start_date, end_date)
        rows = self.connection.execute(
            """SELECT date(start_time) AS day, COUNT(*) AS total
               FROM rental_sessions WHERE start_time >= ? AND start_time <= ?
               GROUP BY date(start_time)""",
            (start, end),
        ).fetchall()
        return {row["day"]: row["total"] for row in rows}

    def rental_quote(self, rental_id, at=None):
        """Calculate elapsed minutes (at least 1) and the fee for an active rental."""
        rental = self.connection.execute(
            "SELECT start_time, hourly_rate FROM rental_sessions WHERE id=? AND status='Active'",
            (rental_id,),
        ).fetchone()
        if not rental:
            raise ValueError("Active rental session not found.")
        end_time = at or datetime.now()
        start = datetime.fromisoformat(rental["start_time"])
        minutes = max(1, int((end_time - start).total_seconds() // 60))
        fee = round(minutes / 60 * rental["hourly_rate"], 2)
        return {"minutes": minutes, "fee": fee}

    def start_rental(self, unit_id, customer_id=None):
        """Start a rental and mark its computer as occupied."""
        unit = self.connection.execute(
            "SELECT * FROM computer_units WHERE id=?", (unit_id,)
        ).fetchone()
        if not unit:
            raise ValueError("Computer unit not found.")
        if unit["status"] != "Available":
            raise ValueError(
                f"{unit['unit_number']} is {unit['status'].lower()} and cannot be rented."
            )
        self.connection.execute(
            "INSERT INTO rental_sessions (customer_id, unit_id, start_time, status, hourly_rate) "
            "VALUES (?, ?, ?, 'Active', ?)",
            (customer_id or None, unit_id, datetime.now().isoformat(), unit["hourly_rate"]),
        )
        self.connection.execute(
            "UPDATE computer_units SET status='Occupied' WHERE id=?", (unit_id,)
        )
        self.connection.commit()

    def end_rental(self, rental_id, amount_paid, handled_by_user_id=None, billed_at=None):
        """Charge for a rental, record payment, and make its computer available.

        ``billed_at`` is when the checkout screen showed the bill. The session is
        ended and charged at that moment, so the amount the customer was shown
        is exactly what they pay, even if a minute passes before confirming.
        """
        rental = self.connection.execute(
            """SELECT r.*, u.unit_number FROM rental_sessions r
               JOIN computer_units u ON u.id=r.unit_id
               WHERE r.id=? AND r.status='Active'""",
            (rental_id,),
        ).fetchone()
        if not rental:
            raise ValueError("Active rental session not found.")
        now = datetime.now()
        end = min(billed_at or now, now)
        if now - end > CHECKOUT_TIME_LIMIT:
            raise ValueError(
                "This bill is more than 10 minutes old. Close the checkout window and "
                "click End & pay again for an up-to-date total."
            )
        quote = self.rental_quote(rental_id, end)
        minutes, fee = quote["minutes"], quote["fee"]
        amount_paid = float(amount_paid)
        if amount_paid < fee:
            raise ValueError(f"Payment is not enough. Total due is ₱{fee:,.2f}.")
        change = round(amount_paid - fee, 2)
        plural = "" if minutes == 1 else "s"
        description = f"Computer rental - {rental['unit_number']} ({minutes} minute{plural})"
        transaction_id = self._record_transaction(
            rental["customer_id"], handled_by_user_id, "Rental", description,
            "Rental", 1, fee, amount_paid, change, now,
        )
        self.connection.execute(
            "UPDATE rental_sessions SET end_time=?, status='Completed', rental_fee=?, "
            "transaction_id=? WHERE id=?",
            (end.isoformat(), fee, transaction_id, rental_id),
        )
        self.connection.execute(
            "UPDATE computer_units SET status='Available' WHERE id=?", (rental["unit_id"],)
        )
        self.connection.commit()
        return {
            "transaction_id": transaction_id,
            "fee": fee,
            "amount_paid": amount_paid,
            "change": change,
            "minutes": minutes,
            "unit_number": rental["unit_number"],
        }

    # --------------------------------------------------------------- services

    def create_service_transaction(
        self, customer_id, service_type, quantity, unit_price, amount_paid,
        handled_by_user_id=None,
    ):
        """Record a paid printing/scanning sale and return its receipt totals."""
        quantity = int(quantity)
        unit_price = float(unit_price)
        amount_paid = float(amount_paid)
        if quantity <= 0 or unit_price < 0:
            raise ValueError("Quantity and price per unit must be valid.")
        total = round(quantity * unit_price, 2)
        if amount_paid < total:
            raise ValueError(f"Payment is not enough. Total due is ₱{total:,.2f}.")
        change = round(amount_paid - total, 2)
        description = f"{service_type} service - {quantity} unit(s)"
        transaction_id = self._record_transaction(
            customer_id or None, handled_by_user_id, "Service", description,
            service_type, quantity, unit_price, amount_paid, change, datetime.now(),
        )
        self.connection.commit()
        return {
            "transaction_id": transaction_id,
            "total": total,
            "amount_paid": amount_paid,
            "change": change,
        }

    def service_counts(self, day=None):
        """Return {service type: number of transactions} for one day."""
        day = (day or date.today()).isoformat()
        rows = self.connection.execute(
            """SELECT i.item_type, COUNT(DISTINCT t.id) AS total
               FROM transactions t JOIN transaction_items i ON i.transaction_id = t.id
               WHERE t.transaction_type = 'Service' AND date(t.created_at) = ?
                 AND t.voided_at IS NULL
               GROUP BY i.item_type""",
            (day,),
        ).fetchall()
        return {row["item_type"]: row["total"] for row in rows}

    # ----------------------------------------------------------- transactions

    def _record_transaction(
        self, customer_id, handled_by_user_id, transaction_type, description,
        item_type, quantity, unit_price, amount_paid, change, when,
    ):
        """Insert a transaction with a single line item (caller commits)."""
        total = round(quantity * unit_price, 2)
        cursor = self.connection.execute(
            """INSERT INTO transactions
               (customer_id, handled_by_user_id, transaction_type, description,
                amount, amount_paid, change_due, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (customer_id, handled_by_user_id, transaction_type, description,
             total, amount_paid, change, when.isoformat()),
        )
        self.connection.execute(
            "INSERT INTO transaction_items (transaction_id, item_type, quantity, unit_price, "
            "line_total) VALUES (?, ?, ?, ?, ?)",
            (cursor.lastrowid, item_type, quantity, unit_price, total),
        )
        return cursor.lastrowid

    def get_transaction(self, transaction_id):
        """Get one transaction with its customer and staff names."""
        return self.connection.execute(
            """SELECT t.*, c.name AS customer_name, u.username AS handled_by_username,
                      v.username AS voided_by_username
               FROM transactions t
               LEFT JOIN customers c ON c.id=t.customer_id
               LEFT JOIN users u ON u.id=t.handled_by_user_id
               LEFT JOIN users v ON v.id=t.voided_by_user_id
               WHERE t.id=?""",
            (transaction_id,),
        ).fetchone()

    def void_transaction(self, transaction_id, reason, voided_by_user_id):
        """Cancel a payment: it stays on record but no longer counts in any total."""
        reason = (reason or "").strip()
        if not reason:
            raise ValueError("Enter a reason for voiding this transaction.")
        row = self.connection.execute(
            "SELECT voided_at FROM transactions WHERE id=?", (transaction_id,)
        ).fetchone()
        if not row:
            raise ValueError("Transaction not found.")
        if row["voided_at"]:
            raise ValueError("This transaction has already been voided.")
        self.connection.execute(
            "UPDATE transactions SET voided_at=?, voided_by_user_id=?, void_reason=? WHERE id=?",
            (datetime.now().isoformat(), voided_by_user_id, reason, transaction_id),
        )
        self.connection.commit()

    def transaction_items(self, transaction_id):
        """List the line items of one transaction."""
        return self.connection.execute(
            "SELECT item_type, quantity, unit_price, line_total FROM transaction_items "
            "WHERE transaction_id=? ORDER BY id",
            (transaction_id,),
        ).fetchall()

    def list_transactions(
        self, limit=200, start_date=None, end_date=None,
        transaction_type=None, handled_by_user_id=None,
    ):
        """List recent transactions, with optional date, type, and staff filters."""
        conditions, params = [], []
        if start_date:
            conditions.append("t.created_at >= ?")
            params.append(f"{start_date}T00:00:00")
        if end_date:
            conditions.append("t.created_at <= ?")
            params.append(f"{end_date}T23:59:59.999999")
        if transaction_type:
            conditions.append("t.transaction_type = ?")
            params.append(transaction_type)
        if handled_by_user_id is not None:
            conditions.append("t.handled_by_user_id = ?")
            params.append(handled_by_user_id)
        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        params.append(limit)
        return self.connection.execute(
            f"""SELECT t.*, c.name AS customer_name, u.username AS handled_by_username
                FROM transactions t
                LEFT JOIN customers c ON c.id=t.customer_id
                LEFT JOIN users u ON u.id=t.handled_by_user_id
                {where_clause}
                ORDER BY t.created_at DESC LIMIT ?""",
            params,
        ).fetchall()

    # ---------------------------------------------------------------- reports

    def sales_report(self, start_date, end_date, transaction_type=None, handled_by_user_id=None):
        """Summarize transaction counts and sales by type for a date range."""
        conditions = ["voided_at IS NULL", "created_at >= ?", "created_at <= ?"]
        params = list(_day_range(start_date, end_date))
        if transaction_type:
            conditions.append("transaction_type = ?")
            params.append(transaction_type)
        if handled_by_user_id is not None:
            conditions.append("handled_by_user_id = ?")
            params.append(handled_by_user_id)
        return self.connection.execute(
            f"""SELECT transaction_type, COUNT(*) AS transaction_count,
                       ROUND(SUM(amount), 2) AS total_sales
                FROM transactions
                WHERE {' AND '.join(conditions)}
                GROUP BY transaction_type
                ORDER BY transaction_type""",
            params,
        ).fetchall()

    def sales_per_day(self, start_date, end_date, transaction_type=None, handled_by_user_id=None):
        """Return {iso_date: sales total} for the range and filters."""
        conditions = ["voided_at IS NULL", "created_at >= ?", "created_at <= ?"]
        params = list(_day_range(start_date, end_date))
        if transaction_type:
            conditions.append("transaction_type = ?")
            params.append(transaction_type)
        if handled_by_user_id is not None:
            conditions.append("handled_by_user_id = ?")
            params.append(handled_by_user_id)
        rows = self.connection.execute(
            f"""SELECT date(created_at) AS day, ROUND(SUM(amount), 2) AS total
                FROM transactions WHERE {' AND '.join(conditions)}
                GROUP BY date(created_at)""",
            params,
        ).fetchall()
        return {row["day"]: row["total"] for row in rows}

    def usage_report(self, start_date, end_date, handled_by_user_id=None):
        """Summarize completed rental sessions and income by computer."""
        start, end = _day_range(start_date, end_date)
        return self.connection.execute(
            """SELECT u.unit_number, COUNT(r.id) AS session_count,
                      ROUND(COALESCE(SUM(r.rental_fee), 0), 2) AS rental_income
               FROM computer_units u
               LEFT JOIN rental_sessions r
                 ON r.unit_id=u.id AND r.status='Completed'
                 AND r.end_time >= ? AND r.end_time <= ?
                 AND NOT EXISTS (
                     SELECT 1 FROM transactions v
                     WHERE v.id=r.transaction_id AND v.voided_at IS NOT NULL
                 )
                 AND (? IS NULL OR EXISTS (
                     SELECT 1 FROM transactions t
                     WHERE t.id=r.transaction_id AND t.handled_by_user_id=?
                 ))
               GROUP BY u.id, u.unit_number
               ORDER BY u.unit_number""",
            (start, end, handled_by_user_id, handled_by_user_id),
        ).fetchall()

    def report_csv(self, start_date, end_date, transaction_type=None,
                   handled_by_user_id=None, handled_by_label="All staff"):
        """Build the sales and computer-usage report as CSV text (used by both interfaces)."""
        sales = self.sales_report(start_date, end_date, transaction_type, handled_by_user_id)
        usage = (self.usage_report(start_date, end_date, handled_by_user_id)
                 if transaction_type in (None, "Rental") else [])
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerows([
            ["ComShop report", str(start_date), str(end_date)],
            ["Transaction type", transaction_type or "All types"],
            ["Handled by", handled_by_label],
            ["Total sales (PHP)", f"{sum(r['total_sales'] or 0 for r in sales):.2f}"],
            ["Total transactions", sum(r["transaction_count"] for r in sales)],
            [],
            ["Type", "Transactions", "Sales (PHP)"],
            *[[r["transaction_type"], r["transaction_count"], f"{r['total_sales'] or 0:.2f}"]
              for r in sales],
            [],
            ["Computer", "Sessions", "Rental income (PHP)"],
            *[[r["unit_number"], r["session_count"], f"{r['rental_income']:.2f}"] for r in usage],
        ])
        return output.getvalue()

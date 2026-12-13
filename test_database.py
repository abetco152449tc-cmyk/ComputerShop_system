"""Check that database actions follow the shop's core rules."""

import csv
import io
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

import database
from database import Database


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        handle, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        os.unlink(self.db_path)
        self.db = Database(self.db_path)

    def tearDown(self):
        self.db.close()
        if os.path.exists(self.db_path):
            os.unlink(self.db_path)

    def test_default_admin_login(self):
        user = self.db.authenticate("admin", "admin123")
        self.assertIsNotNone(user)
        self.assertIsNone(self.db.authenticate("admin", "wrong"))

    def test_customer_create_search_and_delete(self):
        self.db.save_customer("Ana Santos", "09123456789", "Tagum City")
        rows = self.db.list_customers("Ana")
        self.assertEqual(len(rows), 1)
        self.db.delete_customer(rows[0]["id"])
        self.assertEqual(len(self.db.list_customers("Ana")), 0)

    def test_rental_starts_occupies_and_ends(self):
        unit = self.db.list_units()[0]
        self.db.start_rental(unit["id"])
        occupied = self.db.list_units()[0]
        self.assertEqual(occupied["status"], "Occupied")
        sessions = self.db.active_sessions()
        self.assertEqual(len(sessions), 1)
        result = self.db.end_rental(sessions[0]["id"], 100)
        self.assertGreaterEqual(result["fee"], 0)
        self.assertEqual(result["change"], 100 - result["fee"])
        with self.assertRaises(ValueError):
            self.db.end_rental(sessions[0]["id"], 100)

    def test_rental_quote_uses_active_session_rate(self):
        unit = self.db.list_units()[0]
        self.db.start_rental(unit["id"])
        session = self.db.active_sessions()[0]
        quote = self.db.rental_quote(session["id"])
        self.assertEqual(quote["minutes"], 1)
        self.assertGreater(quote["fee"], 0)

    def test_service_payment_rejects_insufficient_amount(self):
        with self.assertRaises(ValueError):
            self.db.create_service_transaction(None, "Printing", 10, 5, 20)

    def test_service_payment_records_change(self):
        receipt = self.db.create_service_transaction(None, "Printing", 10, 5, 100)
        self.assertEqual(receipt["total"], 50)
        self.assertEqual(receipt["change"], 50)
        self.assertEqual(self.db.service_counts(), {"Printing": 1})

    def test_customer_with_history_cannot_be_deleted(self):
        self.db.save_customer("Ana Santos", "", "")
        customer = self.db.list_customers()[0]
        self.db.create_service_transaction(customer["id"], "Scanning", 1, 5, 5)
        with self.assertRaises(ValueError):
            self.db.delete_customer(customer["id"])

    def test_duplicate_unit_number_is_rejected(self):
        with self.assertRaises(ValueError):
            self.db.save_unit("pc-01", 20)

    def test_rented_unit_cannot_be_deleted_or_changed(self):
        unit = self.db.list_units()[0]
        self.db.start_rental(unit["id"])
        with self.assertRaises(ValueError):
            self.db.delete_unit(unit["id"])
        with self.assertRaises(ValueError):
            self.db.save_unit(unit["unit_number"], 20, unit["id"], "Maintenance")

    def test_user_management_rules(self):
        admin = self.db.get_user_identity("admin")
        with self.assertRaises(ValueError):
            self.db.create_user("admin", "another1", "staff")
        with self.assertRaises(ValueError):
            self.db.create_user("maria", "short", "staff")
        self.db.create_user("maria", "secret1", "staff")
        maria = self.db.get_user_identity("maria")
        with self.assertRaises(ValueError):
            self.db.delete_user(admin["id"], admin["id"])
        with self.assertRaises(ValueError):
            self.db.delete_user(admin["id"], maria["id"])  # last admin
        with self.assertRaises(ValueError):
            self.db.change_own_password(maria["id"], "wrong", "newsecret")
        self.db.change_own_password(maria["id"], "secret1", "newsecret")
        self.assertIsNotNone(self.db.authenticate("maria", "newsecret"))
        self.db.delete_user(maria["id"], admin["id"])
        self.assertIsNone(self.db.get_user_identity("maria"))

    def test_login_session_round_trip(self):
        admin = self.db.get_user_identity("admin")
        token, _ = self.db.create_login_session(admin["id"])
        self.assertEqual(self.db.get_user_for_login_session(token)["username"], "admin")
        self.db.revoke_login_session(token)
        self.assertIsNone(self.db.get_user_for_login_session(token))

    def test_report_csv_opens_with_saved_records(self):
        unit = self.db.list_units()[0]
        self.db.start_rental(unit["id"])
        self.db.end_rental(self.db.active_sessions()[0]["id"], 100)
        self.db.create_service_transaction(None, "Printing", 4, 5, 20)
        today = date.today().isoformat()
        rows = list(csv.reader(io.StringIO(self.db.report_csv(today, today))))
        self.assertEqual(rows[0], ["ComShop report", today, today])
        types = [row[0] for row in rows if row and row[0] in ("Rental", "Service")]
        self.assertEqual(types, ["Rental", "Service"])
        self.assertIn([unit["unit_number"], "1", f"{self.db.list_transactions()[-1]['amount']:.2f}"],
                      rows)

    def test_both_interfaces_default_to_the_same_database_file(self):
        previous = os.environ.pop("COMSHOP_DB_PATH", None)
        try:
            expected = Path(database.__file__).with_name("comshop.db")
            self.assertEqual(Path(database.default_db_path()), expected)
        finally:
            if previous is not None:
                os.environ["COMSHOP_DB_PATH"] = previous

    def test_rate_change_during_rental_keeps_saved_rate(self):
        unit = self.db.list_units()[0]  # PC-01 at PHP 20/hour
        self.db.start_rental(unit["id"])
        self.db.save_unit(unit["unit_number"], 600, unit["id"])  # raise rate mid-session
        rental = self.db.active_sessions()[0]
        self.assertEqual(rental["hourly_rate"], 20)
        self.assertEqual(self.db.rental_quote(rental["id"])["fee"], round(1 / 60 * 20, 2))

    def _start_rental_minutes_ago(self, minutes):
        unit = self.db.list_units()[0]
        self.db.start_rental(unit["id"])
        rental_id = self.db.active_sessions()[0]["id"]
        started = (datetime.now() - timedelta(minutes=minutes)).isoformat()
        self.db.connection.execute(
            "UPDATE rental_sessions SET start_time=? WHERE id=?", (started, rental_id))
        return rental_id

    def test_rental_is_billed_at_the_locked_checkout_time(self):
        rental_id = self._start_rental_minutes_ago(30)
        locked = datetime.now() - timedelta(minutes=5)   # checkout opened 5 min ago
        shown = self.db.rental_quote(rental_id, locked)
        receipt = self.db.end_rental(rental_id, shown["fee"], billed_at=locked)
        self.assertEqual(receipt["minutes"], 25)
        self.assertEqual(receipt["fee"], shown["fee"])     # exact amount shown is accepted

    def test_stale_checkout_must_be_reopened(self):
        rental_id = self._start_rental_minutes_ago(30)
        with self.assertRaises(ValueError):
            self.db.end_rental(rental_id, 100, billed_at=datetime.now() - timedelta(minutes=11))

    def test_voided_transactions_leave_every_total(self):
        today = date.today().isoformat()
        service = self.db.create_service_transaction(None, "Printing", 2, 5, 10)
        rental_id = self._start_rental_minutes_ago(60)
        rental = self.db.end_rental(rental_id, 100)
        admin = self.db.get_user_identity("admin")["id"]
        with self.assertRaises(ValueError):
            self.db.void_transaction(service["transaction_id"], "  ", admin)  # reason required
        self.db.void_transaction(service["transaction_id"], "Wrong price", admin)
        self.db.void_transaction(rental["transaction_id"], "Test entry", admin)
        with self.assertRaises(ValueError):
            self.db.void_transaction(service["transaction_id"], "Again", admin)
        self.assertEqual(self.db.sales_report(today, today), [])
        self.assertEqual(self.db.sales_per_day(today, today), {})
        self.assertEqual(self.db.service_counts(), {})
        self.assertEqual(sum(r["session_count"] for r in self.db.usage_report(today, today)), 0)
        voided = self.db.get_transaction(service["transaction_id"])
        self.assertEqual((voided["void_reason"], voided["voided_by_username"]),
                         ("Wrong price", "admin"))
        self.assertEqual(len(self.db.list_transactions()), 2)  # still on record

    def test_password_change_is_required_for_new_and_reset_accounts(self):
        self.assertTrue(self.db.authenticate("admin", "admin123")["must_change_password"])
        self.db.create_user("maria", "secret1", "staff")
        maria = self.db.get_user_identity("maria")["id"]
        self.assertTrue(self.db.authenticate("maria", "secret1")["must_change_password"])
        with self.assertRaises(ValueError):
            self.db.change_own_password(maria, "secret1", "secret1")  # must differ
        self.db.change_own_password(maria, "secret1", "mine123")
        self.assertFalse(self.db.authenticate("maria", "mine123")["must_change_password"])
        self.db.set_password(maria, "temp999")  # admin reset
        self.assertTrue(self.db.authenticate("maria", "temp999")["must_change_password"])


if __name__ == "__main__":
    unittest.main()

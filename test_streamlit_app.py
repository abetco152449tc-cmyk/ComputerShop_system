"""Check that users can sign in and that every Streamlit page renders."""

import gc
import os
import tempfile
import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest

from database import Database

ADMIN_PASSWORD = "adminpass1"
APP_PATH = str(Path(__file__).with_name("streamlit_app.py").resolve())

ADMIN_PAGES = {
    "app_pages/rentals.py": "Rentals",
    "app_pages/services.py": "Printing and scanning",
    "app_pages/customers.py": "Customers",
    "app_pages/units.py": "Computer units",
    "app_pages/users.py": "Staff accounts",
    "app_pages/transactions.py": "Transactions",
    "app_pages/reports.py": "Reports",
    "app_pages/account.py": "My account",
}


class StreamlitAppTests(unittest.TestCase):
    def setUp(self):
        self.previous_db_path = os.environ.get("COMSHOP_DB_PATH")
        handle, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        os.unlink(self.db_path)
        os.environ["COMSHOP_DB_PATH"] = self.db_path
        self.apps = []
        # Most tests use an admin who already replaced the default password.
        db = Database(self.db_path)
        db.set_password(db.get_user_identity("admin")["id"], ADMIN_PASSWORD, must_change=False)
        db.close()

    def tearDown(self):
        for app in self.apps:
            if "comshop_db" in app.session_state:
                app.session_state["comshop_db"].close()
        self.apps.clear()
        gc.collect()
        if self.previous_db_path is None:
            os.environ.pop("COMSHOP_DB_PATH", None)
        else:
            os.environ["COMSHOP_DB_PATH"] = self.previous_db_path
        if os.path.exists(self.db_path):
            os.unlink(self.db_path)

    def sign_in(self, username, password):
        app = AppTest.from_file(APP_PATH, default_timeout=30).run()
        self.apps.append(app)
        self.assertFalse(app.exception)
        app.text_input[0].set_value(username)
        app.text_input[1].set_value(password)
        app.button[0].click().run()
        self.assertFalse(app.exception)
        return app

    def titles(self, app):
        return [title.value for title in app.title]

    def test_wrong_password_shows_error(self):
        app = self.sign_in("admin", "wrong")
        self.assertEqual(self.titles(app), [])
        self.assertIn("Incorrect", app.error[0].value)

    def test_first_sign_in_requires_new_password(self):
        db = Database(self.db_path)
        db.set_password(db.get_user_identity("admin")["id"], "admin123", must_change=True)
        db.close()
        app = self.sign_in("admin", "admin123")
        self.assertEqual(self.titles(app), [])  # the app is not shown yet
        self.assertTrue(any("Choose a new password" in m.value for m in app.markdown))
        app.text_input[0].set_value("admin123")
        app.text_input[1].set_value("BetterPass1")
        app.text_input[2].set_value("BetterPass1")
        next(b for b in app.button if b.label == "Save and continue").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(self.titles(app), ["Dashboard"])

    def test_admin_sees_every_page(self):
        app = self.sign_in("admin", ADMIN_PASSWORD)
        self.assertEqual(self.titles(app), ["Dashboard"])
        for path, expected_title in ADMIN_PAGES.items():
            app.switch_page(path).run()
            self.assertFalse(app.exception, path)
            self.assertEqual(self.titles(app), [expected_title], path)

    def test_staff_sees_staff_pages(self):
        db = Database(self.db_path)
        db.create_user("maria", "secret1", "staff")
        db.set_password(db.get_user_identity("maria")["id"], "secret1", must_change=False)
        db.close()
        app = self.sign_in("maria", "secret1")
        self.assertEqual(self.titles(app), ["Dashboard"])
        self.assertIn("My sales today", [metric.label for metric in app.metric])
        for path in ("app_pages/rentals.py", "app_pages/services.py", "app_pages/account.py"):
            app.switch_page(path).run()
            self.assertFalse(app.exception, path)

    def test_start_rental_from_rentals_page(self):
        app = self.sign_in("admin", ADMIN_PASSWORD)
        app.switch_page("app_pages/rentals.py").run()
        start_button = next(b for b in app.button if b.label == "Start rental")
        start_button.click().run()
        self.assertFalse(app.exception)
        end_buttons = [b for b in app.button if b.label == "End & pay"]
        self.assertEqual(len(end_buttons), 1)

        # Opens the checkout dialog. (AppTest can't click inside a dialog, so the
        # payment itself is covered by DatabaseTests.test_rental_starts_occupies_and_ends.)
        end_buttons[0].click().run()
        self.assertFalse(app.exception)
        self.assertIn("Confirm payment", [b.label for b in app.button])


if __name__ == "__main__":
    unittest.main()

"""Check that the Tkinter desktop app shows each role the right tabs."""

import os
import tempfile
import tkinter as tk
import unittest

from app import ComShopApp
from database import Database


class DesktopAppTests(unittest.TestCase):
    def setUp(self):
        handle, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        os.unlink(self.db_path)
        self.db = Database(self.db_path)
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest("No display available for Tkinter.")
        self.root.withdraw()
        self.app = ComShopApp(self.root, self.db)

    def tearDown(self):
        self.root.destroy()
        self.db.close()
        os.unlink(self.db_path)

    def tab_names(self, username):
        self.app.show_main(self.db.authenticate(*username))
        notebook = next(w for w in self.root.winfo_children() if isinstance(w, tk.ttk.Notebook))
        return [notebook.tab(tab, "text") for tab in notebook.tabs()]

    def test_flagged_user_gets_password_screen_first(self):
        user = self.db.authenticate("admin", "admin123")
        self.assertTrue(user["must_change_password"])
        self.app.show_password_change(user, "admin123")
        labels = [w.cget("text") for f in self.root.winfo_children()
                  for w in f.winfo_children() if isinstance(w, tk.ttk.Label)]
        self.assertIn("Choose a new password", labels)

    def test_admin_sees_all_tabs(self):
        self.assertEqual(
            self.tab_names(("admin", "admin123")),
            ["Customers", "Computer Units", "Rentals", "Printing / Scanning",
             "Transaction History", "Reports"],
        )

    def test_staff_sees_front_desk_tabs_only(self):
        self.db.create_user("maria", "secret1", "staff")
        self.db.start_rental(self.db.list_units()[0]["id"])  # exercises the estimate columns
        self.assertEqual(self.tab_names(("maria", "secret1")), ["Rentals", "Printing / Scanning"])


if __name__ == "__main__":
    unittest.main()

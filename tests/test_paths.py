import os
import tempfile
import unittest
from unittest import mock

from gnulligan import paths
from gnulligan.server import App


class InstallsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.libs = [os.path.join(folder.name, n) for n in ("a", "b", "old", "new")]
        for lib, card_db, log in zip(self.libs, (1, 1, 0, 1), (1, 1, 0, 0)):
            raw = os.path.join(lib, paths.INSTALL_SUBDIR, "MTGA_Data/Downloads/Raw")
            os.makedirs(raw)
            if card_db:
                open(os.path.join(raw, "Raw_CardDatabase_1.mtga"), "w").close()
            if log:
                os.makedirs(os.path.join(lib, paths.LOG_SUBDIR))
        patch = mock.patch.object(paths, "steam_libraries", return_value=self.libs)
        patch.start()
        self.addCleanup(patch.stop)

    def test_leftovers_and_never_started_installs_cannot_be_used(self):
        self.assertEqual([(i["installed"], i["usable"]) for i in paths.installs()],
                         [(True, True), (True, True), (False, False), (True, False)])

    def test_each_install_has_its_own_log_and_card_data(self):
        b = self.libs[1]
        self.assertTrue(paths.find_log_dir(b).startswith(b + os.sep))
        self.assertTrue(paths.find_card_db(b).startswith(b + os.sep))
        self.assertTrue(paths.find_log_dir().startswith(self.libs[0] + os.sep))

    def test_leftover_log_is_not_taken_for_a_new_install(self):
        os.makedirs(os.path.join(self.libs[2], paths.LOG_SUBDIR))
        self.assertFalse(paths.installs()[3]["usable"])

    def test_only_a_usable_install_is_saved(self):
        app = App("", ":memory:", None, None)
        self.addCleanup(app.store.con.close)
        app.set_install(self.libs[1])
        for bad in (self.libs[2], self.libs[3], "/etc"):
            with self.assertRaises(ValueError):
                app.set_install(bad)
        self.assertEqual(app.settings()["saved"], self.libs[1])
        app.fetching["set"] = "working"
        with self.assertRaises(ValueError):
            app.set_install(None)
        app.fetching["set"] = "done"
        app.set_install(None)
        self.assertIsNone(app.settings()["saved"])


if __name__ == "__main__":
    unittest.main()

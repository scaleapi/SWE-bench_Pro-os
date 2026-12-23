"""Exercise the Open Library test double without adding scored task checks."""

import runpy
import subprocess
import tempfile
import unittest
from pathlib import Path


def load_store():
    tasks = Path(__file__).resolve().parents[1] / "tasks"
    (patch,) = tasks.glob("instance_internetarchive__openlibrary-7cbfb812*/tests/test_patch.patch")
    fixture = "openlibrary/tests/core/test_observations_persistence.py"
    with tempfile.TemporaryDirectory() as work:
        subprocess.run(["git", "apply", f"--include={fixture}", patch], cwd=work, check=True)
        return runpy.run_path(str(Path(work) / fixture))["_FakeStore"]


class OpenLibraryStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.Store = load_store()

    def setUp(self):
        self.store = self.Store()

    def test_commit_keeps_inserts(self):
        with self.store.transaction():
            self.store.insert("observations", username="alice")
        self.assertEqual(self.store.rows, [{"username": "alice"}])

    def test_rollback_restores_rows_and_propagates_the_exception(self):
        self.store.insert("observations", username="alice")
        failure = ValueError("abort")
        with self.assertRaises(ValueError) as raised:
            with self.store.transaction():
                self.store.delete(
                    "observations", where="username = $username", vars={"username": "alice"}
                )
                self.store.insert("observations", username="bob")
                raise failure
        self.assertIs(raised.exception, failure)
        self.assertEqual(self.store.rows, [{"username": "alice"}])

    def test_bulk_insert_without_sequence(self):
        rows = [{"username": "alice"}, {"username": "bob"}]
        self.store.multiple_insert("observations", rows, seqname=False)
        self.assertEqual(self.store.rows, rows)

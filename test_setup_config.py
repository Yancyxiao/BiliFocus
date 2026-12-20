import json
import tempfile
import unittest
from pathlib import Path
from setup_config import save_config


class SetupTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "config.json"

    def test_first_setup(self):
        save_config(self.path, " 123 ", " demo ", "")
        self.assertEqual(json.loads(self.path.read_bytes()), {"uid": "123", "sessdata": "demo"})

    def test_keep_existing(self):
        self.path.write_text('{"uid":"1","sessdata":"demo","buvid3":"keep"}')
        save_config(self.path, "", "", "example")
        self.assertEqual(json.loads(self.path.read_bytes()), {
            "uid":"1", "sessdata":"demo", "buvid3":"keep", "serverchan_sendkey":"example"})

    def test_invalid_input(self):
        for uid, token in [("123", ""), ("abc", "demo"), ("1", "SESSDATA=demo;")]:
            with self.assertRaises(ValueError):
                save_config(self.path, uid, token, "")
            self.assertFalse(self.path.exists())

    def test_corrupt_file(self):
        self.path.write_text("{")
        with self.assertRaises(ValueError):
            save_config(self.path, "1", "demo", "")
        self.assertEqual(self.path.read_text(), "{")

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import configure


class AccountTests(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path=root/"providers.json"
        self.path.write_text("{}")
        self.enterContext(patch("configure.CONFIG", self.path))
        self.enterContext(patch("configure.write",side_effect=lambda p,c:p.write_text(c)))
        self.printed=self.enterContext(patch("builtins.print"))
        self.key=self.enterContext(patch("configure.getpass.getpass",return_value="test-credential"))

    def run_setup(self,inputs):
        with patch("builtins.input",side_effect=inputs):
            configure.configure()
        self.assertNotIn("test-credential",str(self.printed.call_args_list))
        return json.loads(self.path.read_text())["client"]

    def test_two_sources_and_replace(self):
        first=self.run_setup(["client","1","","model","1"])
        self.assertEqual(first["source"],"customer")
        second=self.run_setup(["client","1","1","","model","2"])
        self.assertEqual(second["source"],"viper")
        self.assertNotEqual(first["uid"],second["uid"])

    def test_rotation_only_replaces_key_and_revision(self):
        first=self.run_setup(["client","3","","model","1"])
        self.key.return_value="new-test-credential"
        self.assertEqual(self.run_setup(["client","3","no"]),first)
        second=self.run_setup(["client","3","YES"])
        self.assertEqual(second.pop("key"),"new-test-credential")
        self.assertTrue(second.pop("revision"))
        first.pop("key")
        self.assertEqual(second,first)

    def test_failed_rotation_keeps_working_config(self):
        first=self.run_setup(["client","2","","model","2"])
        self.key.return_value=""
        with self.assertRaises(SystemExit):
            self.run_setup(["client","3","YES"])
        self.assertEqual(json.loads(self.path.read_text())["client"],first)

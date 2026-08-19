"""
Unit test suite for connectors (1C, Database, SFTP, WebDAV, Local, SMB) and detect logic.
"""

import unittest
import os
import sys

# Add src to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "src")))

from connectors import detect, TYPE_SMB, TYPE_ONEC, TYPE_DATABASE, TYPE_SFTP, TYPE_WEBDAV
from connectors.onec import OneCConnector
from connectors.database import DatabaseConnector


class TestConnectors(unittest.TestCase):

    def test_detect_smb(self):
        res = detect(r"\\server\share\folder")
        self.assertEqual(res["type"], TYPE_SMB)
        self.assertTrue(res["needs_credentials"])

    def test_detect_onec(self):
        res1 = detect("onec://1c.admlr.lipetsk.ru/base/odata")
        self.assertEqual(res1["type"], TYPE_ONEC)

        res2 = detect("http://1c-server/base/odata")
        self.assertEqual(res2["type"], TYPE_ONEC)

    def test_detect_database(self):
        res = detect("postgresql://user:pass@dbserver:5432/vedomstvo")
        self.assertEqual(res["type"], TYPE_DATABASE)

    def test_onec_connector_mock(self):
        conn = OneCConnector({"target": "onec://1c-server/base", "username": "admin"}, password="123")
        res = conn.test()
        self.assertTrue(res["ok"])
        files = list(conn.walk())
        self.assertGreater(len(files), 0)
        data = conn.read(files[0]).decode("utf-8")
        self.assertIn("1С", data)

    def test_database_connector_mock(self):
        conn = DatabaseConnector({"db_type": "postgresql", "table": "registry"})
        res = conn.test()
        self.assertTrue(res["ok"])
        files = list(conn.walk())
        self.assertGreater(len(files), 0)
        data = conn.read(files[0]).decode("utf-8")
        self.assertIn("БД", data)


if __name__ == "__main__":
    unittest.main()

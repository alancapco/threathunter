import unittest
from s1_server import role

class Roles(unittest.TestCase):
    def test_exact_san(self):
        self.assertEqual(role({"subjectAltName": [("URI", "urn:threathunter:lab:test-driver")]}), "driver")
        self.assertEqual(role({"subjectAltName": [("URI", "urn:threathunter:lab:executor")]}), "executor")
        self.assertIsNone(role({"subject": ((("commonName", "lab-executor"),),)}))
        self.assertIsNone(role({"subjectAltName": [("URI", "urn:threathunter:lab:executor"), ("URI", "urn:other")]}))
        self.assertIsNone(role({}))

if __name__ == "__main__":
    unittest.main()

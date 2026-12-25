import json
import unittest

from notes.api import Api
from notes.service import NoteService


class ApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.api = Api(NoteService())

    def test_add_and_list(self) -> None:
        self.assertEqual(self.api.handle("POST", "/notes", '{"text": "milk"}')[0], 201)
        status, body = self.api.handle("GET", "/notes")

        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["items"], [{"id": 1, "text": "milk"}])

    def test_empty_note_is_refused(self) -> None:
        self.assertEqual(self.api.handle("POST", "/notes", '{"text": " "}')[0], 400)

    def test_unknown_path(self) -> None:
        self.assertEqual(self.api.handle("GET", "/other")[0], 404)


if __name__ == "__main__":
    unittest.main()

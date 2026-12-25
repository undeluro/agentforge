import json
from urllib.parse import parse_qs, urlsplit

from notes.service import NoteService


class Api:
    """Maps a request to the service. Returns the status and the JSON body."""

    def __init__(self, service: NoteService) -> None:
        self._service = service

    def handle(self, method: str, url: str, body: str = "") -> tuple[int, str]:
        parts = urlsplit(url)
        query = parse_qs(parts.query)

        if parts.path != "/notes":
            return self._error(404, "not found")

        if method == "GET":
            return self._list(query)

        if method == "POST":
            return self._add(body)

        return self._error(405, "method not allowed")

    def _list(self, query: dict[str, list[str]]) -> tuple[int, str]:
        return 200, json.dumps({"items": self._service.all()})

    def _add(self, body: str) -> tuple[int, str]:
        try:
            return 201, json.dumps(self._service.add(json.loads(body)["text"]))
        except (ValueError, KeyError, TypeError) as error:
            return self._error(400, str(error))

    def _error(self, status: int, message: str) -> tuple[int, str]:
        return status, json.dumps({"error": message})

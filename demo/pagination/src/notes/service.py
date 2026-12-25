class NoteService:
    def __init__(self) -> None:
        self._notes: list[dict[str, object]] = []

    def add(self, text: str) -> dict[str, object]:
        if not text.strip():
            raise ValueError("a note needs a text")

        note: dict[str, object] = {"id": len(self._notes) + 1, "text": text}
        self._notes.append(note)
        return note

    def all(self) -> list[dict[str, object]]:
        return list(self._notes)

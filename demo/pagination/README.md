# Notes API

A tiny HTTP API without dependencies.

- `src/notes/service.py` holds the notes and the rules.
- `src/notes/api.py` maps a request to the service and returns status and JSON.
- Run the tests with `PYTHONPATH=src python -m unittest discover -s tests`.

`GET /notes` returns all notes at once. There is no pagination yet.

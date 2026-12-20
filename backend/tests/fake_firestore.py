"""The in-memory Firestore fake. Its one copy lives in `evals/_fake_firestore.py` (the evals use it too); tests import it from here."""
from evals._fake_firestore import Batch, Col, Doc, FakeDb, Query, Snap, _apply  # noqa: F401

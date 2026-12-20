"""Agent quality evals: run the real meeting graph on hand-labelled cases and score it. See evals/README.md.

Importing this package replaces `firebase_config` with an in-memory fake when the real one has not been
imported yet, so an eval run can never initialise (or write to) a real Firestore project. The model is the only
real service a live run talks to.
"""
import sys
import types

if "firebase_config" not in sys.modules:
    from evals._fake_firestore import FakeDb

    _stub = types.ModuleType("firebase_config")
    _stub.db = FakeDb()
    sys.modules["firebase_config"] = _stub

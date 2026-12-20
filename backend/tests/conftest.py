"""Stub Firebase so tests run without credentials or network."""
import os
import sys
import types
from unittest.mock import MagicMock

# Never export spans to a collector or the console during tests (set before the app imports telemetry).
os.environ.setdefault("OTEL_EXPORTER_OTLP_ENDPOINT", "")
os.environ.setdefault("OTEL_CONSOLE_EXPORTER", "")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

fake_firebase_config = types.ModuleType("firebase_config")
fake_firebase_config.db = MagicMock()
sys.modules["firebase_config"] = fake_firebase_config

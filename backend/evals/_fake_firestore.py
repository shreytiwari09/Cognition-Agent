"""A tiny in-memory stand-in for Firestore, just enough for the routes under test and for the evals.

The one copy lives here (the evals must not depend on the tests package); `tests/fake_firestore.py` re-exports it."""
import copy
from firebase_admin import firestore as admin_firestore


class Snap:
    def __init__(self, path, data):
        self.id, self._data = path.rsplit('/', 1)[-1], data

    @property
    def exists(self):
        return self._data is not None

    def to_dict(self):
        return copy.deepcopy(self._data)


def _apply(doc, updates):
    for key, value in updates.items():
        if value is admin_firestore.DELETE_FIELD:
            doc.pop(key, None)
        elif isinstance(value, admin_firestore.Increment):
            doc[key] = doc.get(key, 0) + value.value
        elif isinstance(value, admin_firestore.ArrayUnion):
            doc[key] = sorted(set(doc.get(key, [])) | set(value.values))
        else:
            doc[key] = value


class Query:
    def __init__(self, db, prefix, filters=(), order=None, max_results=None, descending=False, fields=None):
        self.db, self.prefix, self.filters, self.order, self.max_results = db, prefix, list(filters), order, max_results
        self.descending, self.fields = descending, fields

    def _copy(self, **changes):
        state = dict(filters=self.filters, order=self.order, max_results=self.max_results, descending=self.descending,
                     fields=self.fields)
        return Query(self.db, self.prefix, **{**state, **changes})

    def where(self, field, op, value):
        return self._copy(filters=self.filters + [(field, op, value)])

    def select(self, fields):
        """A read of only these fields (the document id always comes back)."""
        return self._copy(fields=tuple(fields))

    def limit(self, n):
        return self._copy(max_results=n)

    def order_by(self, field, direction="ASCENDING"):
        return self._copy(order=field, descending=direction == "DESCENDING")

    def _match(self, data):
        for field, op, value in self.filters:
            have = data.get(field)
            if op == '==' and have != value:
                return False
            if op == 'array_contains' and value not in (have or []):
                return False
            if op == 'in' and have not in value:
                return False
        return True

    def stream(self):
        rows = []
        for path, data in self.db.data.items():
            rest = path[len(self.prefix) + 1:] if path.startswith(self.prefix + '/') else None
            if rest and '/' not in rest and self._match(data):
                rows.append((path, data))
        if self.order:
            rows.sort(key=lambda r: r[1].get(self.order), reverse=self.descending)
        if self.max_results:
            rows = rows[:self.max_results]
        if self.fields is not None:
            rows = [(p, {k: v for k, v in d.items() if k in self.fields}) for p, d in rows]
        return iter([Snap(p, d) for p, d in rows])


class Col(Query):
    def document(self, doc_id):
        return Doc(self.db, f"{self.prefix}/{doc_id}")


class Doc:
    def __init__(self, db, path):
        self.db, self.path = db, path
        self.id = path.rsplit('/', 1)[-1]

    def collection(self, name):
        return Col(self.db, f"{self.path}/{name}")

    def get(self):
        return Snap(self.path, self.db.data.get(self.path))

    def set(self, data):
        self.db.data[self.path] = copy.deepcopy(data)

    def update(self, updates):
        if self.path not in self.db.data:
            raise KeyError(f"No document to update: {self.path}")
        _apply(self.db.data[self.path], updates)

    def delete(self):
        self.db.data.pop(self.path, None)


class Batch:
    """Collects writes and applies them on commit, like a Firestore write batch (at most 500 operations)."""
    def __init__(self):
        self.ops = []

    def delete(self, ref):
        self.ops.append(('delete', ref, None))

    def update(self, ref, updates):
        self.ops.append(('update', ref, updates))

    def set(self, ref, data):
        self.ops.append(('set', ref, data))

    def commit(self):
        assert len(self.ops) <= 500, "A Firestore batch holds at most 500 operations"
        for kind, ref, payload in self.ops:
            getattr(ref, kind)(*([] if payload is None else [payload]))
        self.ops = []


class FakeDb:
    def __init__(self, data=None):
        self.data = copy.deepcopy(data or {})

    def collection(self, name):
        return Col(self, name)

    def batch(self):
        return Batch()

    def doc(self, path):
        return Doc(self, path)

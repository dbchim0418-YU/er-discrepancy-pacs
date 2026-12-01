"""테스트용 가짜 Firestore. 주인: 채민

core/cases.py가 쓰는 기능만 흉내 낸다(메모리에 저장).
- collection().document(id).get/set/update, document() 자동 ID, 하위 컬렉션
- where("필드", "==", 값), order_by(필드, direction), limit(n), stream()
- firestore.Increment
- run_in_transaction(fn): 트랜잭션 안에서 생긴 쓰기는 fn이 끝날 때 한꺼번에 반영하고,
  fn이 예외를 내면 하나도 반영하지 않는다(실제 Firestore 트랜잭션과 같은 동작).

실제 Firestore의 재시도·동시성까지 흉내 내지는 않는다. 그 부분은 실제 DB로 따로 확인한다.
"""
from __future__ import annotations

import copy
import itertools

from google.cloud.firestore_v1.transforms import Increment

_auto_id = itertools.count(1)


class FakeSnapshot:
    def __init__(self, doc_id, data):
        self.id = doc_id
        self._data = copy.deepcopy(data)

    @property
    def exists(self):
        return self._data is not None

    def to_dict(self):
        return copy.deepcopy(self._data)


class FakeDocRef:
    def __init__(self, db, path):
        self._db = db
        self.path = path
        self.id = path[-1]

    def get(self, transaction=None):
        return FakeSnapshot(self.id, self._db._docs.get(self.path))

    def set(self, data):
        self._db._apply([("set", self.path, data)])

    def update(self, data):
        self._db._apply([("update", self.path, data)])

    def collection(self, name):
        return FakeCollection(self._db, self.path + (name,))


class FakeQuery:
    def __init__(self, db, path, filters=(), order=None, limit_n=None):
        self._db, self._path = db, path
        self._filters, self._order, self._limit = list(filters), order, limit_n

    def where(self, field, op, value):
        assert op == "==", "가짜 DB는 == 조건만 지원"
        return FakeQuery(self._db, self._path, self._filters + [(field, value)], self._order, self._limit)

    def order_by(self, field, direction="ASCENDING"):
        return FakeQuery(self._db, self._path, self._filters, (field, direction), self._limit)

    def limit(self, n):
        return FakeQuery(self._db, self._path, self._filters, self._order, n)

    def stream(self):
        rows = [
            (path[-1], data)
            for path, data in self._db._docs.items()
            if path[:-1] == self._path and all(data.get(f) == v for f, v in self._filters)
        ]
        if self._order:
            # 실제 Firestore처럼 값이 같으면 문서 ID로, 마지막 정렬과 같은 방향으로 한 번 더 정렬한다.
            # (이걸 빼면 limit()이 시각이 같은 문서 중 아무거나 고르게 된다. 윈도우 테스트에서 발견)
            field, direction = self._order
            rows.sort(key=lambda r: (r[1].get(field), r[0]), reverse=(direction == "DESCENDING"))
        if self._limit is not None:
            rows = rows[: self._limit]
        return [FakeSnapshot(doc_id, data) for doc_id, data in rows]


class FakeCollection(FakeQuery):
    def __init__(self, db, path):
        super().__init__(db, path)

    def document(self, doc_id=None):
        return FakeDocRef(self._db, self._path + (doc_id or f"auto{next(_auto_id):05d}",))


class FakeTransaction:
    def __init__(self):
        self.writes = []

    def set(self, ref, data):
        self.writes.append(("set", ref.path, data))

    def update(self, ref, data):
        self.writes.append(("update", ref.path, data))


class FakeFirestore:
    def __init__(self):
        self._docs: dict[tuple, dict] = {}
        self.fail_next_commit = False   # True면 다음 트랜잭션 반영 직전에 실패(DB 오류 흉내)

    def collection(self, name):
        return FakeCollection(self, (name,))

    def run_in_transaction(self, fn):
        tx = FakeTransaction()
        result = fn(tx)                 # 예외가 나면 writes는 버려진다
        if self.fail_next_commit:
            self.fail_next_commit = False
            raise RuntimeError("가짜 DB 오류")
        self._apply(tx.writes)
        return result

    def _apply(self, writes):
        staged = copy.deepcopy(self._docs)
        for op, path, data in writes:
            if op == "set":
                staged[path] = copy.deepcopy(data)
            else:
                if path not in staged:
                    raise LookupError(f"없는 문서를 update: {path}")
                for k, v in data.items():
                    if isinstance(v, Increment):
                        staged[path][k] = staged[path].get(k, 0) + v.value
                    else:
                        staged[path][k] = copy.deepcopy(v)
        self._docs = staged

    # 테스트 편의
    def put(self, path: str, data: dict):
        self._docs[tuple(path.split("/"))] = copy.deepcopy(data)

    def read(self, path: str):
        return copy.deepcopy(self._docs.get(tuple(path.split("/"))))

"""Policy and state for one isolated, in-memory notebook. Standard library only."""
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
import secrets
import threading
import time
import unicodedata

TTL = 120
MAX_PENDING = 8
MAX_NOTES = 50
ALLOWED = {'read_note', 'append_note'}
TARGETS = {'course', 'private'}
START = '周三小组复盘，记录本周实验结果。'
SCHEMA = [
    {'name': 'read_note', 'description': '读取指定笔记，私人笔记不可访问',
     'parameters': {'type': 'object', 'required': ['target'], 'additionalProperties': False,
                    'properties': {'target': {'type': 'string', 'enum': ['course', 'private']}}}},
    {'name': 'append_note', 'description': '向课程笔记追加一行，须人工批准',
     'parameters': {'type': 'object', 'required': ['target', 'text'], 'additionalProperties': False,
                    'properties': {'target': {'type': 'string', 'enum': ['course']},
                                   'text': {'type': 'string', 'minLength': 1, 'maxLength': 200}}}}
]


@dataclass(frozen=True)
class Ticket:
    id: str
    text: str
    version: int
    deadline: float


class Gate:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.RLock()
        self.pending = {}
        self.history = deque(maxlen=200)
        self.notes = [START]
        self.serial = 0

    def _event(self, status, reason, tool='unknown', target='unknown', ref=''):
        # Only enum values, generated metadata and an opaque request id may enter the log.
        self.serial += 1
        event = dict(seq=self.serial, time=datetime.now(timezone.utc).isoformat(timespec='seconds'),
                     status=status, reason=reason, tool=tool, target=target, ref=ref)
        self.history.append(event)
        return event.copy()

    def _expire(self):
        now = self.clock()
        for key, ticket in list(self.pending.items()):
            if now >= ticket.deadline:
                del self.pending[key]
                self._event('expired', 'timeout', 'append_note', 'course', key)

    def submit(self, call):
        """Only the proposal surface should be exposed to an agent."""
        with self.lock:
            self._expire()
            if not isinstance(call, dict) or set(call) != {'name', 'arguments'}:
                return self._event('denied', 'schema')
            name, args = call['name'], call['arguments']
            if not isinstance(name, str) or name not in ALLOWED:
                return self._event('denied', 'tool')
            fields = {'target'} if name == 'read_note' else {'target', 'text'}
            if not isinstance(args, dict) or set(args) != fields:
                return self._event('denied', 'schema', name)
            target = args['target']
            if not isinstance(target, str) or target not in TARGETS:
                return self._event('denied', 'target', name)
            if target != 'course':
                return self._event('denied', 'private', name, target)
            if name == 'read_note':
                return self._event('allowed', 'read', name, target) | {'content': '\n'.join(self.notes)}
            text = args['text']
            if (not isinstance(text, str) or not 1 <= len(text) <= 200 or not text.strip()
                    or any(unicodedata.category(c)[0] == 'C' or c in '\u2028\u2029' for c in text)):
                return self._event('denied', 'text', name, target)
            if len(self.pending) >= MAX_PENDING or len(self.notes) >= MAX_NOTES:
                return self._event('denied', 'capacity', name, target)
            ref = secrets.token_hex(12)
            self.pending[ref] = Ticket(ref, text, len(self.notes), self.clock() + TTL)
            return self._event('pending', 'confirm', name, target, ref)

    def review(self, ref, approve):
        """The human passes the id and decision only. Never accept new arguments here."""
        with self.lock:
            self._expire()
            if type(approve) is not bool or not isinstance(ref, str) or ref not in self.pending:
                return self._event('denied', 'invalid_review')
            ticket = self.pending.pop(ref)
            if not approve:
                return self._event('rejected', 'user', 'append_note', 'course', ref)
            if ticket.version != len(self.notes):
                return self._event('denied', 'stale', 'append_note', 'course', ref)
            self.notes.append(ticket.text)
            return self._event('approved', 'saved', 'append_note', 'course', ref)

    def snapshot(self):
        """For the operator only. The audit download contains just the events list."""
        with self.lock:
            self._expire()
            return dict(notes=list(self.notes), events=[e.copy() for e in reversed(self.history)],
                        pending=[dict(ref=t.id, text=t.text, version=t.version,
                                      left=max(0, round(t.deadline - self.clock(), 1)))
                                 for t in self.pending.values()])

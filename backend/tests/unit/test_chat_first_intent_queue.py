import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from database.chat_first_intent_queue import drain_intent_batch, sort_ready_intents
from database.durable_queue import OutcomeKind, ProcessOutcome


class DummyIntent:
    def __init__(self, intent_id: str, created_at: datetime, priority_val: int = 1):
        self.intent_id = intent_id
        self.created_at = created_at
        self.priority_val = priority_val


class TestChatFirstIntentQueue(unittest.TestCase):
    def test_sort_ready_intents_none_input_raises(self):
        # Replaces test_sort_ready_intents_empty: a None input must fail loudly
        # now that the `if not intents: return []` early return is gone.
        # Fails on main (early return silently swallows it).
        with self.assertRaises(TypeError):
            sort_ready_intents(None, priority_of=lambda x: 0)

    def test_sort_ready_intents_ordering(self):
        t1 = datetime(2026, 9, 30, 10, 0, 0, tzinfo=timezone.utc)
        t2 = datetime(2026, 9, 30, 10, 5, 0, tzinfo=timezone.utc)
        t3 = datetime(2026, 9, 30, 10, 10, 0, tzinfo=timezone.utc)

        # Higher priority (lower int in ready_sort_key) should come first
        i1 = DummyIntent(intent_id="id1", created_at=t2, priority_val=2)
        i2 = DummyIntent(intent_id="id2", created_at=t1, priority_val=1)
        i3 = DummyIntent(intent_id="id3", created_at=t3, priority_val=1)

        intents = [i1, i2, i3]
        sorted_intents = sort_ready_intents(intents, priority_of=lambda x: x.priority_val)

        # i2 (priority 1, created earlier t1) -> i3 (priority 1, created later t3) -> i1 (priority 2)
        self.assertEqual([i.intent_id for i in sorted_intents], ["id2", "id3", "id1"])

    def test_sort_ready_intents_missing_created_at_raises(self):
        # Missing attribute must fail loudly now that the getattr fallback is gone.
        # Fails on main (getattr silently substitutes None).
        intent = SimpleNamespace(intent_id="id1")
        with self.assertRaises(AttributeError):
            sort_ready_intents([intent], priority_of=lambda x: 0)

    def test_sort_ready_intents_none_created_at_orders_by_item_id(self):
        # All-None created_at: ordering falls back to item_id.
        i1 = DummyIntent(intent_id="b", created_at=None, priority_val=1)
        i2 = DummyIntent(intent_id="a", created_at=None, priority_val=1)
        ordered = sort_ready_intents([i1, i2], priority_of=lambda x: x.priority_val)
        self.assertEqual([i.intent_id for i in ordered], ["a", "b"])

    def test_drain_intent_batch(self):
        # One ack outcome per item in the returned list.
        # Fails on main (drain_intent_batch returns None there).
        items = ["item1", "item2", "item3"]
        process_fn = MagicMock(return_value=ProcessOutcome.ack())

        results = drain_intent_batch(items, process_fn)

        self.assertEqual(len(results), len(items))
        self.assertEqual([r.item for r in results], items)
        self.assertTrue(all(r.outcome.kind == OutcomeKind.ACK for r in results))


if __name__ == "__main__":
    unittest.main()

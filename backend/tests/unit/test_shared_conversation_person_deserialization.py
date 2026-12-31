"""Conversation processing skips malformed person documents."""

from models.other import Person


def test_process_conversation_people_records_skip_malformed():
    """Verify Person.deserialize_many_safe handles various malformed document shapes for prompt builders."""
    records = [
        {"id": "p1", "name": "Bob"},
        {"id": "p2"},  # Missing name
        {"id": "p3", "name": 123},  # Invalid type for name
        {"random_key": "junk"},  # Completely invalid
    ]

    safe_people = Person.deserialize_many_safe(records)
    assert len(safe_people) == 1
    assert safe_people[0].id == "p1"
    assert safe_people[0].name == "Bob"

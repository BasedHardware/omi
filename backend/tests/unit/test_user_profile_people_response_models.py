from models.other import Person


def test_person_response_model_keeps_people_timestamps_optional():
    person = Person.model_validate({'id': 'person-123', 'name': 'Alice'})

    assert person.id == 'person-123'
    assert person.name == 'Alice'
    assert person.created_at is None
    assert person.updated_at is None
    assert person.speech_samples == []
    assert person.speech_sample_transcripts is None
    assert person.speech_samples_version == 3

from models.chat_first import MaterializePromptsRequest


def test_v1_materialization_request_still_validates_without_rejections():
    request = MaterializePromptsRequest.model_validate(
        {
            'source_surface': 'main_chat',
            'control_generation': 7,
            'owner_fence': 'user-1',
        }
    )

    assert request.rejections == []
    assert request.receipts == []

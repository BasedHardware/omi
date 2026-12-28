"""Wire format for a list with a partial visibility check."""

from pydantic import BaseModel, model_serializer


class VisibilityResponse(BaseModel):
    incomplete: bool = False

    @model_serializer(mode='wrap')
    def serialize_visibility(self, handler):
        result = handler(self)
        if not self.incomplete:
            result.pop('incomplete', None)
        return result

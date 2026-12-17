"""The body Pub/Sub sends to a push endpoint (serving-sync, budget-guard)."""

import base64

from pydantic import BaseModel, ConfigDict, Field


class PushMessage(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    data: str = ""
    message_id: str = Field("", alias="messageId")

    def decoded(self) -> bytes:
        """The message's payload. Raises ValueError if it isn't valid base64."""
        return base64.b64decode(self.data, validate=True)


class PushEnvelope(BaseModel):
    message: PushMessage
    subscription: str = ""

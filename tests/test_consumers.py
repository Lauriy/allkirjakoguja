import json
import uuid

from asgiref.sync import sync_to_async
from asgiref.testing import ApplicationCommunicator  # channels.testing would import daphne

from allkirjakoguja.asgi import application
from allkirjakoguja.core import broadcast_signature_added


async def test_signature_added_is_pushed() -> None:
    envelope_id = uuid.uuid4()
    scope = {
        "type": "websocket",
        "path": f"/ws/d/{envelope_id}/",
        "headers": [(b"origin", b"http://localhost"), (b"host", b"localhost")],
        "subprotocols": [],
    }
    socket = ApplicationCommunicator(application, scope)
    await socket.send_input({"type": "websocket.connect"})
    assert (await socket.receive_output(timeout=1))["type"] == "websocket.accept"

    await sync_to_async(broadcast_signature_added)(envelope_id)

    message = await socket.receive_output(timeout=1)
    assert json.loads(message["text"]) == {"event": "signature_added"}
    assert await socket.receive_nothing()
    await socket.send_input({"type": "websocket.disconnect", "code": 1000})

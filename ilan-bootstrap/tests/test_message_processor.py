from core.message_processor import MessageProcessor


class FakeInputHandler:
    instances = 0
    inputs = []

    def __init__(self):
        type(self).instances += 1

    def from_text(self, text):
        type(self).inputs.append(text)
        return f"encoded:{text}"

    def decode(self, encoded):
        return encoded.removeprefix("encoded:")


def setup_function():
    FakeInputHandler.instances = 0
    FakeInputHandler.inputs = []


def test_process_preserves_complete_message():
    processor = MessageProcessor(FakeInputHandler)
    message = "ALPHA\nBRAVO\n\nCHARLIE\n"

    result = processor.process(message)

    assert result == message
    assert FakeInputHandler.instances == 1
    assert FakeInputHandler.inputs == [message]


def test_process_accepts_empty_message():
    processor = MessageProcessor(FakeInputHandler)

    result = processor.process("")

    assert result == ""
    assert FakeInputHandler.instances == 1
    assert FakeInputHandler.inputs == [""]


def test_process_rejects_non_string_input():
    processor = MessageProcessor(FakeInputHandler)

    try:
        processor.process(None)
    except TypeError as exc:
        assert str(exc) == "raw_message must be a string"
    else:
        raise AssertionError("Expected TypeError")

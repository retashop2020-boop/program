from igor_input_handler import InputHandler


class MessageProcessor:
    """Normalize a complete incoming message."""

    def __init__(self, input_handler_factory=InputHandler):
        self.input_handler_factory = input_handler_factory

    def process(self, raw_message):
        if not isinstance(raw_message, str):
            raise TypeError("raw_message must be a string")

        handler = self.input_handler_factory()
        encoded_message = handler.from_text(raw_message)

        return handler.decode(encoded_message)

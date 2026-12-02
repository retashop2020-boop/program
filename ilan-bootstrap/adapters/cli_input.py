import os
import select
import sys
import termios
import tty


class CliInputAdapter:
    """Read one raw message from an interactive terminal."""

    def read_message(self):
        print("You: ", end="", flush=True)

        fd = sys.stdin.fileno()

        if not sys.stdin.isatty():
            raise RuntimeError(
                "User input requires an interactive terminal."
            )

        collected = bytearray()
        original_settings = termios.tcgetattr(fd)

        try:
            tty.setraw(fd)

            ready, _, _ = select.select([fd], [], [])

            if not ready:
                return None

            while True:
                chunk = os.read(fd, 4096)

                if not chunk:
                    break

                if b"\x03" in chunk:
                    raise KeyboardInterrupt

                collected.extend(chunk)

                ready, _, _ = select.select(
                    [fd], [], [], 0.8
                )

                if not ready:
                    break

        finally:
            termios.tcsetattr(
                fd,
                termios.TCSADRAIN,
                original_settings,
            )

        if not collected:
            return None

        raw_message = collected.decode(
            sys.stdin.encoding or "utf-8",
            errors="replace",
        )

        raw_message = (
            raw_message
            .replace("\r\n", "\n")
            .replace("\r", "\n")
        )

        print(raw_message, end="", flush=True)

        return raw_message

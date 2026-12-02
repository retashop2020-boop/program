import pytest

import adapters.cli_input as cli_input


class FakeStdin:
    encoding = "utf-8"

    def fileno(self):
        return 10

    def isatty(self):
        return True


def setup_terminal(monkeypatch, chunks):
    monkeypatch.setattr(cli_input.sys, "stdin", FakeStdin())
    monkeypatch.setattr(cli_input.termios, "tcgetattr", lambda fd: [])
    monkeypatch.setattr(cli_input.termios, "tcsetattr", lambda *args: None)
    monkeypatch.setattr(cli_input.tty, "setraw", lambda fd: None)

    reads = iter(chunks)
    monkeypatch.setattr(
        cli_input.os,
        "read",
        lambda fd, size: next(reads, b""),
    )

    readiness = iter([([10], [], []), ([], [], [])])
    monkeypatch.setattr(
        cli_input.select,
        "select",
        lambda *args: next(readiness),
    )


def test_reads_and_normalizes_message(monkeypatch):
    setup_terminal(monkeypatch, [b"ALPHA\r\nBRAVO\r\n"])

    adapter = cli_input.CliInputAdapter()

    assert adapter.read_message() == "ALPHA\nBRAVO\n"


def test_returns_none_when_no_input(monkeypatch):
    setup_terminal(monkeypatch, [b""])

    adapter = cli_input.CliInputAdapter()

    assert adapter.read_message() is None


def test_restores_terminal_after_keyboard_interrupt(monkeypatch):
    setup_terminal(monkeypatch, [b"\x03"])

    adapter = cli_input.CliInputAdapter()

    with pytest.raises(KeyboardInterrupt):
        adapter.read_message()

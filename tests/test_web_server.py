"""The port and the start of the server. Nothing here needs a database."""

import argparse
import errno
import socket
import threading
import time
from types import SimpleNamespace

import pytest
import requests
from fastapi import FastAPI

from datapipeline.cli import main, serve
from datapipeline.web import server

MONGO = {"MONGO_APP_PASSWORD": "made-up-password", "MONGO_PORT": "1"}


@pytest.mark.parametrize(("text", "port"), [("1", 1), ("8000", 8000), ("65535", 65535)])
def test_a_port_is_a_number(text, port):
    assert server.port_number(text) == port


@pytest.mark.parametrize("text", ["0", "65536", "-1", "80.5", "", "http", "٨٠"])
def test_anything_else_is_no_port(text):
    with pytest.raises(argparse.ArgumentTypeError):
        server.port_number(text)


def test_a_wrong_port_gets_its_line(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["serve", "--port", "70000"])
    assert exit_info.value.code == 2
    line = "argument --port: a port is a whole number from 1 to 65535"
    assert line in capsys.readouterr().err


def test_a_port_in_use_is_named():
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        with pytest.raises(server.PortProblem) as problem:
            server.listen(port)
    assert str(problem.value) == f"Port {port} is in use. Pick another one with --port."


def test_a_port_that_answers_is_never_taken(monkeypatch):
    """Windows would let this server share it with a program that listens on every address."""
    monkeypatch.setattr(server.socket, "create_connection", lambda *args, **kwargs: socket.socket())
    monkeypatch.setattr(server.socket.socket, "bind", lambda *args: pytest.fail("It was taken."))
    with pytest.raises(server.PortProblem) as problem:
        server.listen(8000)
    assert str(problem.value) == "Port 8000 is in use. Pick another one with --port."


@pytest.mark.parametrize(
    ("code", "line"),
    [
        (errno.EADDRINUSE, "Port 80 is in use. Pick another one with --port."),
        (errno.EACCES, "Port 80 can't be used. Pick another one with --port."),
    ],
)
def test_a_port_the_system_refuses(monkeypatch, code, line):
    class Refusing(socket.socket):
        def bind(self, address):
            raise OSError(code, "refused")

    def nobody(*args, **kwargs):
        raise ConnectionRefusedError

    monkeypatch.setattr(server.socket, "socket", Refusing)
    monkeypatch.setattr(server.socket, "create_connection", nobody)
    with pytest.raises(server.PortProblem) as problem:
        server.listen(80)
    assert str(problem.value) == line


def test_the_server_listens_on_this_computer_only_and_stays_quiet(capfd):
    app = FastAPI()

    @app.get("/")
    def home(words: str) -> str:
        return words

    taken = server.listen(free_port())
    address = taken.getsockname()
    assert address[0] == "127.0.0.1"
    threading.Thread(target=server.serve, args=(app, taken), daemon=True).start()
    answer = None
    for _ in range(50):
        try:
            answer = requests.get(f"http://127.0.0.1:{address[1]}/?words=secret", timeout=5)
            break
        except requests.ConnectionError:
            time.sleep(0.1)
    assert answer.json() == "secret"
    assert "server" not in answer.headers
    assert capfd.readouterr() == ("", "")


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def test_ctrl_c_ends_the_server_without_an_error(monkeypatch):
    def stopped(self, sockets):
        raise KeyboardInterrupt

    monkeypatch.setattr(server.uvicorn.Server, "run", stopped)
    assert server.serve(FastAPI(), SimpleNamespace()) is None


@pytest.mark.parametrize(
    ("values", "name"), [({}, "MONGO_APP_PASSWORD"), (MONGO, "MYSQL_APP_PASSWORD")]
)
def test_a_missing_setting_stops_the_start(capsys, values, name):
    assert serve(values, 8000) == 1
    assert capsys.readouterr().err == (
        f"{name} is empty. Copy .env.example to .env and fill it in.\n"
    )

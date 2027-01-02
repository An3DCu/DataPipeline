"""Runs the app on this computer until Ctrl+C."""

import argparse
import contextlib
import errno
import socket

import uvicorn
from fastapi import FastAPI

HOST = "127.0.0.1"
PORT = 8000


class PortProblem(Exception):
    """The port can't be used. The message says why."""


def port_number(text: str) -> int:
    """The value of --port."""
    if not text.isascii() or not text.isdigit() or not 1 <= int(text) <= 65535:
        raise argparse.ArgumentTypeError("a port is a whole number from 1 to 65535")
    return int(text)


def listen(port: int) -> socket.socket:
    """Takes the port before anything says that the server runs."""
    used = PortProblem(f"Port {port} is in use. Pick another one with --port.")
    # Windows lets two programs take one port when the other one listens on every address.
    with contextlib.suppress(OSError), socket.create_connection((HOST, port), timeout=1):
        raise used
    taken = socket.socket()
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        taken.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        # Linux keeps a port back for a minute after the last server on it.
        taken.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        taken.bind((HOST, port))
    except OSError as error:
        taken.close()
        if error.errno == errno.EADDRINUSE:
            raise used from None
        raise PortProblem(f"Port {port} can't be used. Pick another one with --port.") from None
    return taken


def serve(app: FastAPI, taken: socket.socket) -> None:
    """Returns after Ctrl+C. Only errors reach the terminal."""
    config = uvicorn.Config(app, log_level="error", access_log=False, server_header=False)
    with contextlib.suppress(KeyboardInterrupt):
        uvicorn.Server(config).run(sockets=[taken])

"""The small window that asks for the address and the pairing code."""

from __future__ import annotations

import asyncio
import tkinter
from collections.abc import Awaitable, Callable
from tkinter import ttk

from .link import PairingFailed


def ask_pairing(
    text: dict[str, str],
    url: str,
    pair: Callable[[str, str], Awaitable[None]],
    close_after: int | None = None,
) -> bool:
    """Show the window until paired or closed; True if paired.

    `close_after` closes it after that many milliseconds, for the self-test.
    """
    window = tkinter.Tk()
    window.title(text["dialog_title"])
    window.resizable(False, False)
    window.attributes("-topmost", True)
    frame = ttk.Frame(window, padding=16)
    frame.grid()
    address = tkinter.StringVar(window, url or "homeassistant.local")
    code = tkinter.StringVar(window)
    message = tkinter.StringVar(window)
    paired = []

    ttk.Label(frame, text=text["address"]).grid(sticky="w")
    ttk.Entry(frame, textvariable=address, width=44).grid(sticky="we", pady=(0, 8))
    ttk.Label(frame, text=text["code"]).grid(sticky="w")
    entry = ttk.Entry(frame, textvariable=code, width=44)
    entry.grid(sticky="we")
    ttk.Label(frame, textvariable=message, wraplength=300).grid(sticky="w", pady=8)
    buttons = ttk.Frame(frame)
    buttons.grid(sticky="e")

    def submit(event: object = None) -> None:
        message.set(text["working"])
        window.update()
        try:
            asyncio.run(pair(address.get(), code.get()))
        except PairingFailed as err:
            message.set(text[err.reason])
            return
        except OSError:
            message.set(text["unreachable"])
            return
        paired.append(True)
        window.destroy()

    ttk.Button(buttons, text=text["submit"], command=submit).grid(row=0, column=0)
    ttk.Button(buttons, text=text["cancel"], command=window.destroy).grid(
        row=0, column=1, padx=(8, 0)
    )
    window.bind("<Return>", submit)
    window.bind("<Escape>", lambda event: window.destroy())
    entry.focus_force()
    if close_after is not None:
        window.after(close_after, window.destroy)
    window.mainloop()
    return bool(paired)

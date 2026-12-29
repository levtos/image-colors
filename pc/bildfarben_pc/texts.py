"""What the program says, in German (Du-Form) and English."""

from __future__ import annotations

_EN = {
    "title": "Bildfarben",
    "status_unpaired": "Not paired",
    "status_connecting": "Connecting …",
    "status_waiting": "Connected, source is off",
    "status_active": "Sending colours",
    "status_unreachable": "Home Assistant cannot be reached",
    "status_refused": "Pairing no longer valid, please pair again",
    "status_replaced": "Another program uses this pairing",
    "screen": "Screen",
    "screen_missing": "The chosen screen is not connected",
    "pair": "Pair …",
    "unpair": "Remove pairing",
    "autostart": "Start with Windows",
    "quit": "Quit",
    "dialog_title": "Pair Bildfarben",
    "address": "Address of Home Assistant",
    "code": "Pairing code",
    "submit": "Pair",
    "cancel": "Cancel",
    "working": "Pairing …",
    "invalid_address": "This is not a valid address.",
    "invalid_code": "The code is wrong or expired.",
    "wait": "Too many attempts. Wait a minute.",
    "no_integration": "Bildfarben was not found there. Is it installed and set up?",
    "unreachable": "Home Assistant cannot be reached there.",
    "running": "Bildfarben is already running. Look for its icon near the clock.",
}

_DE = {
    "title": "Bildfarben",
    "status_unpaired": "Nicht gekoppelt",
    "status_connecting": "Verbinde …",
    "status_waiting": "Verbunden, Quelle ist aus",
    "status_active": "Sendet Farben",
    "status_unreachable": "Home Assistant ist nicht erreichbar",
    "status_refused": "Kopplung ungültig, bitte neu koppeln",
    "status_replaced": "Ein anderes Programm nutzt diese Kopplung",
    "screen": "Bildschirm",
    "screen_missing": "Der gewählte Bildschirm ist nicht angeschlossen",
    "pair": "Koppeln …",
    "unpair": "Kopplung entfernen",
    "autostart": "Mit Windows starten",
    "quit": "Beenden",
    "dialog_title": "Bildfarben koppeln",
    "address": "Adresse von Home Assistant",
    "code": "Kopplungscode",
    "submit": "Koppeln",
    "cancel": "Abbrechen",
    "working": "Koppele …",
    "invalid_address": "Das ist keine gültige Adresse.",
    "invalid_code": "Der Code ist falsch oder abgelaufen.",
    "wait": "Zu viele Versuche. Warte eine Minute.",
    "no_integration": "Dort ist Bildfarben nicht zu finden. Ist es eingerichtet?",
    "unreachable": "Home Assistant ist dort nicht erreichbar.",
    "running": "Bildfarben läuft schon. Du findest das Symbol neben der Uhr.",
}


def texts(german: bool) -> dict[str, str]:
    return _DE if german else _EN

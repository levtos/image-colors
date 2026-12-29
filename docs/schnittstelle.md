# Schnittstelle für andere Integrationen

Stand: Bildfarben 0.2.0. Alles hier gilt für den Sensor **Farbraster** einer Quelle.

Bildfarben kennt keine Lampen, Räume, Tagesphasen oder Titel und entscheidet nie, welche Quelle gilt.

## Farbraster

Das Format ist unverändert (`format_version` 1): `grid` ist Base64 von 1.728 Bytes,
32 × 18 Felder, zeilenweise von links oben, je Feld R, G, B (sRGB).
Der Zustand ist `ready`, `black`, `inactive` oder `error`. Bei `inactive` und `error` ist `grid` leer.

Neu bei Fernseher und PC-Bildschirm (`source_type` `tv` oder `pc`):

| Attribut | Inhalt |
| --- | --- |
| `interval` | Der Takt in Sekunden, der gerade gilt (eigener oder vorgegebener). |
| `revision` | Die Revision der Vorgabe, mit der **dieses** Raster aufgenommen wurde, sonst leer. |

`revision` wechselt erst, wenn ein Raster mit den neuen Werten da ist.
Ein Raster mit alten Werten trägt nie die neue Revision.
`interval` wechselt sofort, `revision` wird nicht im Recorder gespeichert.

Gründe (`reason`) beim PC-Bildschirm:

| `reason` | Bedeutung |
| --- | --- |
| `not_connected` | Das Programm ist nicht verbunden. |
| `locked` | Windows ist gesperrt. |
| `suspended` | Der PC geht in den Ruhezustand. |
| `display_off` | Windows hat den Bildschirm abgeschaltet. |
| `display_missing` | Der gewählte Bildschirm ist nicht angeschlossen. |
| `capture_failed` | Der Bildschirm lässt sich nicht aufnehmen. |
| `no_signal` | Verbunden, aber seit mehr als zwei Takten plus 5 s (mindestens 10 s) kam nichts. |

Direkt nach dem Einschalten ist der Zustand kurz `inactive` ohne Grund, bis das erste Raster da ist.

## Aktion `image_colors.set_capture`

Gibt Takt und Bildrand vorübergehend vor, zum Beispiel je Titel.

| Feld | Inhalt |
| --- | --- |
| `reset` | `true`: wieder die eigenen Einstellungen. Dann keine anderen Felder. |
| `interval` | Ganze Sekunden, 1 bis 3600. |
| `margin_top`, `margin_right`, `margin_bottom`, `margin_left` | Anteile 0 bis 0,9. Oben + unten und links + rechts je höchstens 0,9. |
| `revision` | Beliebiger Text, 1 bis 128 Zeichen. Er kommt am Raster zurück. |

Ohne `reset` müssen Takt, alle vier Ränder und die Revision angegeben sein.
Der Rand wird zuerst abgeschnitten, dann wird verkleinert. Beim PC rechnet das Programm so.

```yaml
action: image_colors.set_capture
target:
  entity_id: sensor.wohnzimmer_farbraster
data:
  interval: 2
  margin_top: 0.12
  margin_right: 0
  margin_bottom: 0.12
  margin_left: 0
  revision: "film-4"
```

```yaml
action: image_colors.set_capture
target:
  entity_id: sensor.wohnzimmer_farbraster
data:
  reset: true
```

- Die Vorgabe lebt nur im Arbeitsspeicher. Quelle ausschalten oder Neustart stellt die eigenen Werte wieder her.
- Sie lässt sich auch vor dem Einschalten setzen.
- Dieselben Werte noch einmal zu setzen ändert nichts.
- Die eigenen Einstellungen und die Zahl **Takt** ändern sich nicht.
- Ein abgelehnter Aufruf ändert nichts, der bisherige Stand gilt weiter.

| Fehler (`translation_key`) | Bedeutung |
| --- | --- |
| `not_live` | Die Quelle ist ein Bildordner. |
| `reset_with_values` | `reset` zusammen mit Werten. |
| `values_missing` | Nicht alle Werte angegeben. |
| `margins_too_large` | Es bliebe kein Bild übrig, oder ein Rand ist negativ. |

Falsche Typen oder Werte außerhalb der Grenzen lehnt Home Assistant schon beim Prüfen der Daten ab.

## Aktion `image_colors.get_picture`

Holt einmal ein kleines Bild, zum Beispiel um Ränder einzustellen. Nur mit Antwort aufrufbar.

```yaml
action: image_colors.get_picture
target:
  entity_id: sensor.wohnzimmer_farbraster
response_variable: antwort
```

Die Antwort ist je Ziel-Entität:

```json
{
  "sensor.wohnzimmer_farbraster": {
    "source_type": "tv",
    "content_type": "image/jpeg",
    "width": 480,
    "height": 270,
    "image": "<Base64>",
    "black": false,
    "reason": null,
    "captured_at": "2026-01-01T12:00:00+00:00"
  }
}
```

| Quelle | Bild | Wann |
| --- | --- | --- |
| Fernseher | JPEG, höchstens 480 × 270, ganzes Bild ohne Randabzug | Fernseher an, die Quelle darf aus sein. |
| PC-Bildschirm | PNG 480 × 270: das Raster des ganzen Bildschirms als Kacheln | Quelle aktiv und Programm verbunden. Vom PC kommen nur Farbwerte. |

- Ist das Bild schwarz, steht `black: true` und `reason: "black_or_protected"`. Geschützte Inhalte kommen oft schwarz an.
- Es läuft höchstens ein Abruf. Wer gleichzeitig fragt, bekommt dasselbe Bild.
- Der Abruf hat eine Frist und wird nicht wiederholt.
- Er ändert weder das Farbraster noch den Schalter.
- Das Bild steht nur in der Antwort: nicht im Zustand, im Protokoll, in der Diagnose oder auf der Platte.

**Wichtig:** Rufe die Aktion aus Code auf (`return_response=True`). In einer Automation oder einem Skript
landet die Antwort im Ablaufprotokoll (Trace), das Home Assistant speichert.

| Fehler (`translation_key`) | Quelle |
| --- | --- |
| `not_live` | Bildordner. |
| `picture_timeout`, `picture_not_loaded` | Fernseher und PC. |
| `picture_tv_off`, `picture_tv_unavailable`, `picture_tv_missing` | Fernseher ist nicht erreichbar. |
| `picture_command_failed`, `picture_invalid_response` | Der Fernseher liefert nichts, zum Beispiel bei geschütztem Inhalt. |
| `picture_bad_address`, `picture_redirect`, `picture_fetch_failed`, `picture_too_large`, `picture_not_jpeg`, `picture_decode_failed`, `picture_certificate_changed` | Das Bild des Fernsehers ließ sich nicht laden. |
| `picture_source_inactive`, `picture_not_connected` | PC: Quelle aus oder Programm nicht verbunden. |
| `picture_locked`, `picture_suspended`, `picture_display_off`, `picture_display_missing`, `picture_capture_failed` | PC: Grund vom Programm. |

## Verbindung des PC-Programms

Nur zur Einordnung, andere Integrationen brauchen das nicht. Die Nachrichten stehen in
[`protocol.py`](../custom_components/image_colors/protocol.py).

- `POST /api/image_colors/pair` tauscht den einmaligen Kopplungscode gegen einen Schlüssel.
- `GET /api/image_colors/pc` ist ein Websocket, angemeldet mit dem Kopfzeilenfeld `X-Image-Colors-Key`.
- Der Schlüssel gilt nur für diese eine Quelle. Er ist kein Home-Assistant-Zugangstoken.
  Home Assistant speichert nur seine Prüfsumme.

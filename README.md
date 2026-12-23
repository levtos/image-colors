# Bildfarben (image-colors)

Home-Assistant-Integration, die aus Bildern Farben macht: aus dem Bild deines Fernsehers oder aus eigenen Bildern.
Sie liefert die Farben als kleines Raster. Sie schaltet selbst kein Licht.

![Links ein gezeichnetes Bild, rechts die Vorschau mit Farbraster und fünf Messfeldern](docs/preview.png)

*Links ein gezeichnetes Beispielbild, rechts die Vorschau dazu.*

## Voraussetzungen

- Home Assistant 2026.12 oder neuer.
- Für den Fernseher: ein LG-webOS-Fernseher, der schon mit der offiziellen Integration „LG webOS TV“ eingerichtet ist.
- Alles bleibt lokal. Es gibt keine Cloud und keine KI.

## Installation

1. Öffne HACS, dann oben rechts **⋮ → Benutzerdefinierte Repositories**.
2. Trage `https://github.com/levtos/image-colors` ein, Typ **Integration**.
3. Lade **Bildfarben** herunter und starte Home Assistant neu.

## Einrichtung

Gehe zu **Einstellungen → Geräte & Dienste → Integration hinzufügen → Bildfarben**.
Jede Bildquelle richtest du einzeln ein. Du kannst beliebig viele anlegen.

### Fernseher

Schalte den Fernseher ein, wähle ihn aus und gib der Quelle einen Namen. Du musst ihn nicht neu koppeln.
Später stellst du unter **Konfigurieren** ein:

- wie oft ein neues Bild geholt wird (Vorgabe 30 Sekunden, mindestens 1),
- wie viel vom Bildrand abgeschnitten wird (in Prozent, Standard 0).

Den Takt änderst du auch ohne Dialog: Die Zahl **Takt** am Gerät geht von 1 bis 60 Sekunden.
Sie und **Konfigurieren** zeigen immer denselben Wert. Längere Abstände stellst du unter **Konfigurieren** ein.
Es läuft immer nur eine Aufnahme. Dauert sie länger als der Takt, wird der nächste ausgelassen und nicht nachgeholt.

Die Integration schaltet den Fernseher nie ein, ändert nichts an ihm und zeigt keine Meldung auf dem Bildschirm.
Nach einem Neustart von Home Assistant ist die Fernseher-Quelle aus.

Ändert sich das Zertifikat des Fernsehers (zum Beispiel nach einem Zurücksetzen), holt die Integration keine Bilder mehr.
Unter **Einstellungen → Reparaturen** kannst du das neue Zertifikat bestätigen.

### Bildordner

Gib einen Namen ein und wähle **eine** der beiden Möglichkeiten:

- eine ZIP-Datei hochladen (bis 100 MB),
- für größere Sammlungen: ein Verzeichnis unter `config/image_colors/import/` anlegen und auswählen.

Erlaubt sind JPEG, PNG und WebP. Die Reihenfolge richtet sich nach dem Dateinamen, `2` kommt vor `10`.
Der Import läuft im Hintergrund. Fortschritt und Ergebnis stehen unter **Benachrichtigungen**.
Grenzen: 2.000 Bilder, 2 GB entpackt, 50 Megapixel je Bild.

Gespeichert werden nur das Farbraster und eine kleine Vorschau je Bild, nicht die Originale.
Der Bildrand wird beim Import fest angewendet und lässt sich später nicht ändern.
Bilder in einem anderen Format als 16:9 werden mittig zugeschnitten.

Jedes Bild bleibt 15 Sekunden stehen (mindestens 5). Der Ordner läuft endlos oder einmal bis zum letzten Bild.
Ein Ordner mit nur einem Bild ergibt eine feste Stimmung.
Nach einem Neustart läuft ein aktiver Ordner an der passenden Stelle weiter.

Unter **Konfigurieren** kannst du den Ordner umbenennen, das Abspielen ändern, Bilder hinzufügen und einzelne Bilder abwählen.
Löschst du die Quelle, werden auch ihre gespeicherten Bilddaten gelöscht.

## Was du bekommst

Jede Quelle ist ein Gerät mit diesen Entitäten:

| Entität | Bedeutung |
| --- | --- |
| Schalter **Aktiv** | Nur solange er an ist, werden Farben geliefert. |
| Sensor **Farbraster** | Zustand: bereit, schwarz, inaktiv oder Fehler. |
| Bild **Vorschau** | Das Raster als Kacheln und daneben fünf Messfelder. Nie das Original. |
| Zahl **Takt** | Nur beim Fernseher: Sekunden zwischen zwei Aufnahmen. |

### Attribute des Farbrasters

| Attribut | Inhalt |
| --- | --- |
| `grid` | Base64 von 1.728 Bytes: 32 × 18 Felder, zeilenweise von links oben, je Feld R, G, B (sRGB). |
| `columns`, `rows` | 32 und 18. |
| `format_version` | 1. |
| `sequence` | Steigt mit jedem Ergebnis, auch nach einem Neustart. |
| `captured_at` | Zeitpunkt in UTC. |
| `source_type` | `tv` oder `folder`. |
| `reason` | Grund, wenn es keine Farben gibt. |
| `last_capture_seconds` | Nur Fernseher: Dauer der letzten Aufnahme. |
| `skipped_ticks` | Nur Fernseher: ausgelassene Takte seit dem Einschalten. |

Bei „inaktiv“ und „Fehler“ ist `grid` leer. Bei „schwarz“ ist es gefüllt.

## Recorder entlasten

Raster und Zeitstempel werden nicht in der Datenbank gespeichert. Trotzdem entsteht bei jedem Bildwechsel eine Zeile.
Bei einem Takt von 1 Sekunde sind das bis zu 3.600 Zeilen je Stunde und Entität.
Wenn du den Verlauf nicht brauchst, schließe Farbraster und Vorschau in der `configuration.yaml` aus.
Ersetze dabei die Namen durch deine (du findest sie auf der Geräteseite):

```yaml
recorder:
  exclude:
    entities:
      - sensor.wohnzimmer_farbraster
      - image.wohnzimmer_vorschau
```

Hast du schon einen `recorder`-Block, ergänze die Einträge dort.

## Datenschutz

Bildadressen, IP-Adressen, Titel und Bilder stehen weder im Protokoll noch in Zuständen oder im Diagnose-Download.
Der Diagnose-Download enthält Version, Art der Quelle, Intervall, Zähler, letzten Fehlergrund und die Dauer der letzten Aufnahme.

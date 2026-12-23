# Claude bootstrap: image-colors

Follow the binding [working rules for agents](https://github.com/Levtos/control/blob/main/docs/workflow/working-rules.md),
the [HACS release workflow](https://github.com/Levtos/control/blob/main/docs/workflow/hacs-release-workflow.md)
and ADR 0002. The assignment is the GitHub Issue named by Benni; it states size and scope.

- The product contract is [levtos/luma#29](https://github.com/Levtos/luma/issues/29), section "Aktueller verbindlicher Vertrag".
- The integration knows no lamps, rooms, day phases or titles. It never switches light and never decides which source applies.
- Never block Home Assistant: image work, unpacking and file access run in the executor; network access is async with a deadline.
- `custom_components/image_colors/raster.py` stays free of Home Assistant imports.
- Never commit or log secrets, IPs, image addresses, resource IDs, real titles or real images. Tests use artificial data only.
- Backend, code and identifiers in English; user interface in German (Du-Form) and English.
- Targeted tests locally; the full suite runs in CI.
- Technical completion is not Live; Benni owns the Live gate.

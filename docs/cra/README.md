# Technische Akte (Cyber Resilience Act)

Angelegt in M0 (OS-19, SE-40). Arbeitsannahme wie bei den Schwestermodulen: Fidonis ist Hersteller (ungeprüft, Heft 14.5).

| Teil | Stand |
|---|---|
| Produktbeschreibung und Zweckbestimmung | offen (DS-14, braucht anwaltliche Prüfung) |
| Risikobewertung | Bedrohungen B1 bis B21 aus Heft 11.4; Fortschreibung ab M4 |
| Stückliste je Image und Paketset (CycloneDX) | ab M4 (OS-08) |
| Schwachstellenbehandlung und Meldeweg | `SECURITY.md` |
| Meldepflichten: Frühwarnung 24 h, Meldung 72 h | Ablauf unten; Vertretung und Bereitschaft außerhalb der Arbeitszeit entscheidet die Produktverantwortung (Heft 16.5) |
| Unterstützungszeitraum je Linie und Paketset | `SUPPORT.md` ab dem ersten Release (OS-20) |
| Pflegerisiko seltener veröffentlichter Treiber | python-tds, openpyxl: werden bei Aufnahme hier geführt |

## Ablauf Meldepflicht (Entwurf, nicht erprobt)

1. Eingang einer Meldung oder eigener Befund: Zeitpunkt festhalten (T0).
2. Bewertung „aktiv ausgenutzt“ oder „schwerwiegender Vorfall“ durch die diensthabende Person; Vertretung benannt.
3. Frühwarnung an die zuständige Stelle bis T0 + 24 h.
4. Meldung bis T0 + 72 h; Abschlussbericht nach den Fristen der Verordnung.
5. Betroffene Paketsets und Modellversionen über das Register ermitteln (ein freigegebenes Modell hängt an einem Paketset).

Ein Probelauf ist offen (OS-19).

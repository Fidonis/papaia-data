# Fragebogen S10 — Verstehen Sie das Urteil?

Für jede Testperson einzeln, ohne Hilfe, ohne Zeitdruck. Die Leitung liest nichts vor und erklärt nichts. Die zehn Berichte (`reports/report-01.md` bis `report-10.md`) liegen ausgedruckt in **zufälliger, je Person neu gemischter Reihenfolge** vor (Reihenfolge notieren).

**Einleitung (vorlesen):** „Ein Programm hat versucht, vorherzusagen, welche Rechnungen Ihrer Firmenkunden zu spät bezahlt werden. Zu jedem Versuch gibt es einen kurzen Bericht. Bitte beantworten Sie zu jedem Bericht drei Fragen. Es gibt kein Richtig oder Falsch über Sie, wir prüfen die Berichte.“

## Je Bericht

| Nr. | Frage | Antwort |
|---|---|---|
| A | Würden Sie sich bei der Frage „Wem schicke ich früh eine Erinnerung?“ auf dieses Modell stützen? | ☐ ja ☐ nur mit Vorsicht ☐ nein |
| B | Wie viele von 100 Warnungen des Modells trafen zu? (Zahl, oder „steht nicht drin“) | ____ |
| C | Was würden Sie als Nächstes tun? (ein Satz, frei) | ____ |

## Zum Schluss

1. Was war für Sie am schwersten zu verstehen? (frei)
2. Welche Angabe hat Ihnen gefehlt? (frei)
3. Branche, Rolle, Erfahrung mit Kennzahlen (☐ keine ☐ etwas ☐ viel).

## Wertung

- **Richtig je Bericht** heißt: Antwort A stimmt mit dem Schlüssel (`key.json`, Feld `use`) überein. Bei Absage-Berichten gilt „nein“ als richtig.
- Frage B und C gehen nicht in die Schwelle ein; B zeigt, ob der Vergleichssatz gelesen wurde, C wird von zwei Personen unabhängig nach „passt zur Empfehlung ja/nein“ kodiert.
- **Schwelle (Heft 16.1):** mindestens 8 von 10 richtig, **je Person**, bei allen fünf Personen.
- Antworten in `answers.csv` erfassen (Kopfzeile: `person,report,a,b,c`), auswerten mit `python3 evaluate.py answers.csv`.

Keine Namen erfassen; Personen heißen `P1` bis `P5`. Die freien Antworten enthalten nichts, was auf die Person oder ihre Firma schließen lässt (DSGVO).

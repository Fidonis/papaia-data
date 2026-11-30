# Bericht 04: Vorhersage verspäteter Zahlungen

**Urteil: 🔴 ROT — nicht einsetzen**

Von 100 Warnungen des Modells trafen 93 zu, bei der einfachen Regel („wer schon öfter zu spät gezahlt hat, zuerst“) 50. Bei gleich vielen Warnungen erkennt die Regel 52 von 100 verspäteten Zahlungen, das Modell 98.

Warnzeichen:

- Das Ergebnis ist zu gut, um wahr zu sein. Vermutlich steckt die Antwort schon in den Daten.
- Das wichtigste Merkmal (Mahnstufe) ist zum Zeitpunkt der Vorhersage noch gar nicht bekannt.

Geprüft an 767 Rechnungen der letzten Monate, die das Modell vorher nicht gesehen hat.

Empfehlung: Nicht einsetzen. Weiter mit der einfachen Regel arbeiten.

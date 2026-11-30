---
adr: 0006
title: Zweitformat und Stapelvorhersage für nicht überführbare Pipelines
status: Deferred
date: 2026-11-18
deciders:
  - WilhelmSebastian
tags:
  - model-format
  - spike
supersedes: null
superseded_by: null
---

# 0006. Zweitformat und Stapelvorhersage für nicht überführbare Pipelines

> **Status:** Zurückgestellt durch ADR 0019 (Zuschnitt des ersten Release). Modelle, Vorhersage und Modellformate gehören zum zurückgestellten Teil „Vorhersage“. Die Entscheidung gilt erst wieder, wenn eine spätere Stufe ihren Gegenstand freigibt.

## Kontext

Spike S4 (MP-S4): 19 von 22 Referenz-Pipelines lassen sich mit höchstens 1e-5 Abweichung nach ONNX überführen (86,4 %, Ziel 90 %). Es scheitern Histogramm-Gradient-Boosting (Konverter) und SVR (Genauigkeit). Zeitreihenverfahren haben keinen Konverter. Heft E11 sieht für diesen Fall bereits vor: ONNX einziges Format im Vorhersagedienst, skops mit fester Typliste nur zum Wiederladen in der Sandbox, sonst Stapelvorhersage in der Sandbox.

## Entscheidung

- Die Rückfallstufe wird als Regelweg festgeschrieben: Pipelines, die die Prüfung „ONNX mit ≤ 1e-5“ nicht bestehen, werden mit skops und fester Typliste gespeichert und sagen nur als Stapel in der Sandbox vorher (F-G3). Einzelvorhersagen per API (F-G4) gibt es nur für ONNX.
- Die Prüfung ist Teil der Artefaktprüfung in `data-eval`: Überführen, auf den Testeingaben vergleichen, Ergebnis im Laufbericht. Besteht sie nicht, kennzeichnet die Modellkarte die Version als „nur Stapel“.
- Die Stufe 1 bevorzugt bei gleicher Güte überführbare Verfahren (Ein-Standardfehler-Regel, ML-14, mit ONNX-Fähigkeit als Gleichstandsregel).
- Die Kombination scikit-learn/skl2onnx/onnx/onnxruntime wird je Paketset mit dieser Referenzmenge geprüft (Abnahmetest des Paketsets, R10).

## Folgen

- **Positiv**: Kein Verfahren muss wegen des Formats verboten werden; Histogramm-Gradient-Boosting bleibt in Stufe 1 nutzbar.
- **Negativ**: Modelle im Zweitformat haben keine Einzelvorhersage und hängen an einem Paketset (OP-16).

## Verworfene Alternativen

- **Toleranz lockern** — verändert die Schwelle des Hefts; nur als Befund berichtet.
- **Verfahren ohne Konverter verbieten** — schwächt Stufe 1 ohne Sicherheitsgewinn.

## Bezüge

- MP-S4; E11; AR-16, SE-21, SE-22, OP-16, F-G3, F-G4, ML-14.

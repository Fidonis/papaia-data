# Anforderungsregister

Stand: Zuschnitt des ersten Release (ADR 0019), 22.11.2026. Jede Kennung des Lastenhefts (Entwurf 0.1) mit Stufe, Meilenstein, Status und Test. Das Heft selbst liegt nicht im Repository (ADR 0001); hier stehen nur Kennungen.

**Abgelöst:** Maßstab des ersten Release sind die Anforderungen DAT-01 bis DAT-40, nicht das Heft. Das Heft bleibt Zielbild und wird nicht fortgeschrieben. Die Spalte **Erstes Release** nennt je Kennung die Anforderung, die ihren Gegenstand im ersten Release abdeckt, im Wortlaut und Umfang dieser Anforderung, nicht des Hefts; meist ist das eine engere Fassung. `zurückgestellt` heißt: nicht Teil des ersten Release, auch wenn ein Baustein schon besteht. Von 211 Kennungen (184 Anforderungen, 27 Testsammlungen) sind 66 einer Anforderung des ersten Release zugeordnet und 145 zurückgestellt, darunter der gesamte Modellbau mit Sandbox und Vorhersage. Meilenstein und Status gelten weiter für das Zielbild.

**Zählung:** ML 40, AR 28, SE 41, DS 16, OP 25, OS 24, NF 10 (zusammen 184), dazu TM 14 und TS 13 — wie im Heft angegeben, keine Abweichung. Funktionskatalog: 86 Funktionen, davon 63 in Stufe 1.0.

**Meilenstein:** E0 Einrichtung, M1 bis M6 nach Heft 16.2; Stufe 1.1 oder 1.2 heißt „nicht in 1.0“. Die Zuordnung zu M1 bis M6 hat die Umsetzung vorgenommen (Heft 16.2 ordnet nur Themen zu); Grundsatz: Teile des Garantiesatzes gehören in den ersten Meilenstein, in dem der geschützte Gegenstand entsteht (etwa DS-02 Produktgrenze in M3, sobald Modelle entstehen).

**Status:** `offen` · `teilweise` (Test oder Baustein vorhanden, Nachweis unvollständig) · `gebaut, nicht verbunden` · `gegen Nachbau geprüft` · `erfüllt` (Test läuft, Teil eines Durchlaufs oder ohne ihn auskommend).

## ML — Fachlichkeit und Methodik

| Kennung | Art | Stufe | Meilenstein | Status | Test | Erstes Release |
|---|---|---|---|---|---|---|
| ML-01 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-02 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-03 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-04 | MUSS | 1.0 | M3 | offen |  | DAT-04 |
| ML-05 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-06 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-07 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-08 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-09 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| ML-10 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-11 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-12 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-13 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-14 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-15 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-16 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-17 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-18 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-19 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-20 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-21 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-22 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-23 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-24 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-25 | SOLL | 1.1 | — | offen |  | zurückgestellt |
| ML-26 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-27 | MUSS | 1.0 | M5 | offen |  | zurückgestellt |
| ML-28 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-29 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| ML-30 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-31 | SOLL | 1.1 | — | offen |  | zurückgestellt |
| ML-32 | MUSS | 1.0 | M1 | offen |  | DAT-05, DAT-24 |
| ML-33 | MUSS | 1.0 | M2 | offen |  | zurückgestellt |
| ML-34 | MUSS | 1.0 | M2 | offen |  | DAT-04, DAT-05 |
| ML-35 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-36 | MUSS | 1.0 | M5 | offen |  | zurückgestellt |
| ML-37 | MUSS / SOLL (1.1) | 1.0 | M5 | offen |  | zurückgestellt |
| ML-38 | MUSS | 1.0 | M5 | offen |  | zurückgestellt |
| ML-39 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| ML-40 | KANN | 1.2 | — | offen |  | zurückgestellt |

## AR — Architektur

| Kennung | Art | Stufe | Meilenstein | Status | Test | Erstes Release |
|---|---|---|---|---|---|---|
| AR-01 | MUSS | 1.0 | M1 | offen |  | DAT-29 |
| AR-02 | MUSS | 1.0 | M1 | offen |  | zurückgestellt |
| AR-03 | MUSS | 1.0 | M1 | offen |  | DAT-08 |
| AR-04 | MUSS | 1.0 | M1 | offen |  | DAT-02 |
| AR-05 | MUSS | 1.0 | M2 | offen |  | DAT-21 |
| AR-06 | MUSS | 1.0 | M2 | offen |  | zurückgestellt |
| AR-07 | MUSS | 1.0 | M1 | offen |  | DAT-24 |
| AR-08 | MUSS | 1.0 | M1 | offen |  | DAT-21, DAT-22 |
| AR-09 | MUSS | 1.0 | M1 | offen |  | DAT-09 |
| AR-10 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| AR-11 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| AR-12 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| AR-13 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| AR-14 | MUSS | 1.0 | M4 | offen |  | DAT-24 |
| AR-15 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| AR-16 | MUSS | 1.0 | M5 | offen |  | zurückgestellt |
| AR-17 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| AR-18 | MUSS | 1.0 | M2 | offen |  | zurückgestellt |
| AR-19 | MUSS | 1.0 | M5 | offen |  | zurückgestellt |
| AR-20 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| AR-21 | MUSS | 1.0 | M2 | offen |  | DAT-14 |
| AR-22 | MUSS | 1.0 | M5 | offen |  | DAT-14 |
| AR-23 | MUSS | 1.0 | M2 | offen |  | DAT-19 |
| AR-24 | MUSS | 1.0 | M5 | offen |  | DAT-22 |
| AR-25 | MUSS | 1.0 | M1 | offen |  | DAT-25 |
| AR-26 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| AR-27 | SOLL | 1.0 | M2 | offen |  | zurückgestellt |
| AR-28 | SOLL | 1.0 | M1 | offen |  | zurückgestellt |

## SE — Sicherheit

| Kennung | Art | Stufe | Meilenstein | Status | Test | Erstes Release |
|---|---|---|---|---|---|---|
| SE-01 | MUSS | 1.0 | M1 | offen |  | DAT-08, DAT-27 |
| SE-02 | MUSS | 1.0 | M1 | offen |  | DAT-03, DAT-08 |
| SE-03 | MUSS | 1.0 | M1 | offen |  | DAT-24 |
| SE-04 | MUSS | 1.0 | M1 | offen |  | DAT-06, DAT-07 |
| SE-05 | MUSS | 1.0 | M1 | offen |  | zurückgestellt |
| SE-06 | MUSS | 1.0 | M5 | offen |  | zurückgestellt |
| SE-07 | MUSS | 1.0 | M1 | offen |  | zurückgestellt |
| SE-08 | MUSS | 1.1 | — | offen |  | zurückgestellt |
| SE-09 | MUSS | 1.0 | M1 | offen |  | DAT-21, DAT-22 |
| SE-10 | MUSS | 1.0 | M2 | offen |  | zurückgestellt |
| SE-11 | MUSS | 1.0 | M4 | offen |  | DAT-26 |
| SE-12 | MUSS | 1.0 | M4 | offen |  | DAT-23 |
| SE-13 | MUSS | 1.0 | M4 | offen |  | DAT-23, DAT-24 |
| SE-14 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| SE-15 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| SE-16 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| SE-17 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| SE-18 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| SE-19 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| SE-20 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| SE-21 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| SE-22 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| SE-23 | MUSS | 1.0 | M2 | offen |  | DAT-17 |
| SE-24 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| SE-25 | MUSS | 1.0 | M5 | offen |  | zurückgestellt |
| SE-26 | MUSS | 1.0 | M2 | offen |  | DAT-35 |
| SE-27 | MUSS | 1.0 | M1 | offen |  | zurückgestellt |
| SE-28 | SOLL | 1.0 | M5 | offen |  | zurückgestellt |
| SE-29 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| SE-30 | MUSS | 1.0 | M6 | offen |  | zurückgestellt |
| SE-31 | MUSS | 1.0 | M1 | offen |  | DAT-09 |
| SE-32 | MUSS | 1.0 | M5 | offen |  | DAT-03 |
| SE-33 | MUSS | 1.0 | M5 | offen |  | DAT-25 |
| SE-34 | MUSS | 1.0 | M1 | offen |  | DAT-25 |
| SE-35 | MUSS | 1.0 | M5 | offen |  | DAT-22 |
| SE-36 | MUSS | 1.0 | M1 | offen |  | DAT-09 |
| SE-37 | MUSS | 1.0 | M1 | offen |  | DAT-09 |
| SE-38 | MUSS | 1.0 | M3 | offen |  | DAT-07 |
| SE-39 | MUSS | 1.0 | M6 | offen |  | zurückgestellt |
| SE-40 | MUSS | 1.0 | M6 | offen |  | zurückgestellt |
| SE-41 | KANN | 1.0 | M4 | offen |  | zurückgestellt |

## DS — Datenschutz

| Kennung | Art | Stufe | Meilenstein | Status | Test | Erstes Release |
|---|---|---|---|---|---|---|
| DS-01 | MUSS | 1.0 | M2 | offen |  | zurückgestellt |
| DS-02 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| DS-03 | MUSS | 1.0 | M5 | offen |  | zurückgestellt |
| DS-04 | MUSS | 1.0 | M5 | offen |  | zurückgestellt |
| DS-05 | MUSS | 1.0 | M2 | offen |  | zurückgestellt |
| DS-06 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| DS-07 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| DS-08 | MUSS | 1.0 | M5 | offen |  | zurückgestellt |
| DS-09 | MUSS | 1.0 | M5 | offen |  | DAT-37 |
| DS-10 | MUSS | 1.0 | M5 | offen |  | zurückgestellt |
| DS-11 | MUSS | 1.0 | M1 | offen |  | zurückgestellt |
| DS-12 | MUSS | 1.0 | M1 | offen |  | zurückgestellt |
| DS-13 | MUSS | 1.0 | M2 | offen |  | zurückgestellt |
| DS-14 | MUSS | 1.0 | M6 | offen |  | zurückgestellt |
| DS-15 | SOLL | 1.0 | M6 | offen |  | zurückgestellt |
| DS-16 | SOLL | 1.0 | M5 | offen |  | zurückgestellt |

## OP — Betrieb

| Kennung | Art | Stufe | Meilenstein | Status | Test | Erstes Release |
|---|---|---|---|---|---|---|
| OP-01 | MUSS | 1.0 | M1 | offen |  | DAT-29, DAT-32, DAT-33 |
| OP-02 | MUSS | 1.0 | M1 | offen |  | DAT-29 |
| OP-03 | MUSS | 1.0 | M1 | offen |  | DAT-29 |
| OP-04 | MUSS | 1.0 | M4 | offen |  | DAT-30 |
| OP-05 | MUSS | 1.0 | M1 | offen |  | DAT-27 |
| OP-06 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| OP-07 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| OP-08 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| OP-09 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| OP-10 | MUSS | 1.0 | M1 | offen |  | zurückgestellt |
| OP-11 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| OP-12 | MUSS | 1.0 | M4 | offen |  | DAT-26 |
| OP-13 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| OP-14 | MUSS | 1.0 | M1 | offen |  | zurückgestellt |
| OP-15 | MUSS | 1.0 | M1 | offen |  | DAT-07 |
| OP-16 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| OP-17 | MUSS | 1.0 | M1 | offen |  | zurückgestellt |
| OP-18 | MUSS | 1.0 | M1 | offen |  | DAT-33 |
| OP-19 | MUSS | 1.0 | M1 | offen |  | DAT-32 |
| OP-20 | MUSS | 1.0 | M6 | offen |  | zurückgestellt |
| OP-21 | MUSS | 1.0 | M1 | offen |  | zurückgestellt |
| OP-22 | MUSS | 1.0 | M1 | offen |  | zurückgestellt |
| OP-23 | MUSS | 1.0 | M5 | offen |  | DAT-22 |
| OP-24 | MUSS | 1.0 | M6 | offen |  | DAT-30 |
| OP-25 | MUSS | 1.0 | M6 | offen |  | zurückgestellt |

## OS — Open Source

| Kennung | Art | Stufe | Meilenstein | Status | Test | Erstes Release |
|---|---|---|---|---|---|---|
| OS-01 | MUSS | 1.0 | E0 | erfüllt | `make lint` (check-foreign-marks, check-licenses); `scripts/tests/test_check_foreign_marks.py` | DAT-34 |
| OS-02 | MUSS | 1.0 | E0 | erfüllt | `make check-commits RANGE=HEAD` im CI-Job `discipline` (`.github/workflows/ci.yml`, lokaler Lauf ohne Remote); `scripts/tests/test_check_commits.py` | DAT-34 |
| OS-03 | MUSS | 1.0 | E0 | erfüllt | `make check-licenses`; `scripts/tests/test_check_licenses.py::test_rejects` | DAT-30 |
| OS-04 | MUSS | 1.0 | E0 | teilweise | Ausnahmen nur mit ADR in `license-allowlist.toml`; Prüfung je Ausnahme offen | DAT-30 |
| OS-05 | MUSS | 1.0 | E0 | erfüllt | `scripts/tests/test_check_licenses.py` (verbotene SPDX, Paketsperre) | DAT-30 |
| OS-06 | MUSS | 1.0 | E0 | teilweise | `THIRD_PARTY_LICENSES.md` angelegt; CI-Abgleich mit Lockfiles offen | DAT-30 |
| OS-07 | MUSS | 1.0 | M6 | offen |  | DAT-30 |
| OS-08 | MUSS | 1.0 | M6 | offen |  | DAT-30 |
| OS-09 | MUSS | 1.0 | M4 | offen |  | DAT-30 |
| OS-10 | MUSS | 1.0 | E0 | teilweise | Regeln in `docs/engineering.md`; Test mit gesperrter Adresse offen | DAT-34 |
| OS-11 | MUSS | 1.0 | E0 | erfüllt | `make check-foreign-marks`; `scripts/tests/test_check_foreign_marks.py` | DAT-34 |
| OS-12 | MUSS | 1.0 | E0 | erfüllt | `make check-foreign-marks` über Inhalt und Pfade; Commit-Nachrichten: offen (CI) | DAT-34 |
| OS-13 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| OS-14 | MUSS | 1.0 | M4 | offen |  | zurückgestellt |
| OS-15 | MUSS | 1.0 | M3 | offen |  | zurückgestellt |
| OS-16 | MUSS | 1.0 | E0 | teilweise | Generator mit fester Saat ab M0 (`spikes/common/`); Herkunftsdatei je Datensatz offen | DAT-34 |
| OS-17 | MUSS | 1.0 | E0 | teilweise | Textstelle in `README.md`; Betriebshandbuch offen | zurückgestellt |
| OS-18 | SOLL | 1.0 | M6 | offen |  | zurückgestellt |
| OS-19 | MUSS | 1.0 | E0 | teilweise | `SECURITY.md`, `docs/cra/` angelegt; Probelauf offen | zurückgestellt |
| OS-20 | MUSS | 1.0 | M6 | offen |  | zurückgestellt |
| OS-21 | MUSS | 1.0 | M6 | offen |  | zurückgestellt |
| OS-22 | MUSS | 1.0 | E0 | erfüllt | `make check-foreign-marks` (fremde SPDX-Köpfe) | DAT-34 |
| OS-23 | MUSS | 1.0 | M6 | offen |  | zurückgestellt |
| OS-24 | SOLL | 1.0 | M6 | offen |  | zurückgestellt |

## NF — Nichtfunktional

| Kennung | Art | Stufe | Meilenstein | Status | Test | Erstes Release |
|---|---|---|---|---|---|---|
| NF-01 | — | 1.0 | M4 | offen |  | zurückgestellt |
| NF-02 | — | 1.0 | M4 | offen |  | zurückgestellt |
| NF-03 | — | 1.0 | M5 | offen |  | zurückgestellt |
| NF-04 | — | 1.0 | M4 | offen |  | zurückgestellt |
| NF-05 | — | 1.0 | M1 | offen |  | zurückgestellt |
| NF-06 | — | 1.0 | M1 | offen |  | zurückgestellt |
| NF-07 | — | 1.0 | M4 | offen |  | zurückgestellt |
| NF-08 | — | 1.0 | M6 | offen |  | zurückgestellt |
| NF-09 | — | 1.0 | M6 | offen |  | zurückgestellt |
| NF-10 | — | 1.0 | M1 | offen |  | zurückgestellt |

## TM — Fallensammlung

| Kennung | Art | Stufe | Meilenstein | Status | Test | Erstes Release |
|---|---|---|---|---|---|---|
| TM-01 | Test | 1.0 | M4 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | zurückgestellt |
| TM-02 | Test | 1.0 | M3 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | zurückgestellt |
| TM-03 | Test | 1.0 | M3 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | zurückgestellt |
| TM-04 | Test | 1.0 | M3 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | zurückgestellt |
| TM-05 | Test | 1.0 | M3 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | zurückgestellt |
| TM-06 | Test | 1.0 | M3 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | zurückgestellt |
| TM-07 | Test | 1.0 | M3 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | zurückgestellt |
| TM-08 | Test | 1.0 | M3 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | zurückgestellt |
| TM-09 | Test | 1.0 | M3 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | zurückgestellt |
| TM-10 | Test | 1.0 | M3 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | zurückgestellt |
| TM-11 | Test | 1.0 | M3 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | zurückgestellt |
| TM-12 | Test | 1.0 | M3 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | zurückgestellt |
| TM-13 | Test | 1.0 | M2 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | DAT-38 |
| TM-14 | Test | 1.0 | M5 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | zurückgestellt |

## TS — Angriffssammlung

| Kennung | Art | Stufe | Meilenstein | Status | Test | Erstes Release |
|---|---|---|---|---|---|---|
| TS-01 | Test | 1.0 | M4 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | zurückgestellt |
| TS-02 | Test | 1.0 | M4 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | zurückgestellt |
| TS-03 | Test | 1.0 | M4 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | zurückgestellt |
| TS-04 | Test | 1.0 | M4 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | zurückgestellt |
| TS-05 | Test | 1.0 | M4 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | DAT-23 |
| TS-06 | Test | 1.1 | — | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | DAT-21 |
| TS-07 | Test | 1.0 | M4 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | zurückgestellt |
| TS-08 | Test | 1.0 | M2 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | DAT-35 |
| TS-09 | Test | 1.0 | M1 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | DAT-06, DAT-24 |
| TS-10 | Test | 1.0 | M2 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | zurückgestellt |
| TS-11 | Test | 1.0 | M1 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | zurückgestellt |
| TS-12 | Test | 1.0 | M5 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | zurückgestellt |
| TS-13 | Test | 1.0 | M5 | offen | Sammlung unter `tests/` (ab M3 bzw. M4) | DAT-03, DAT-25 |

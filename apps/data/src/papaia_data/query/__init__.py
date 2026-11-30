"""Queries of Data against a source (d&a 1.6, F-D06).

`guard` checks every finished statement and every structured source call
against the shape of one dataset version before it is sent. It imports nothing
from the code that builds statements, so an error there is still caught
(DAT-21-A2, ADR 0025).
"""

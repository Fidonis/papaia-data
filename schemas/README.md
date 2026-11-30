# Schemas owned by papaia Data

| File | Contract | Pin |
|---|---|---|
| `data-handover-1.json` | `papaia.data-handover/1` | `data-handover-1.sha256` |
| `data-suggestion-1.json` | suggestion document of a model answer | none (internal to Data) |

## `papaia.data-handover/1`

The handover object that Data sends to Studio for "build a dashboard in
Studio". It is a versioned reference without data: identifiers and versions of
the analysis, the dataset and the metrics, the charts with their dimensions and
filters, the highest data class, the review status (`geprueft` or
`ungeprueft`) and the address of the analysis in Data in exactly this version
(`return_url`). Every object in the schema is closed
(`additionalProperties: false`), so result rows, query text, tokens,
credentials and addresses to fetch values from cannot be part of a valid
object. A filter value is one scalar or a list of at most 100 scalars.

This file is the only authoritative copy of the schema. Studio keeps a copy
and pins its digest; the bill of materials of the conformance suite lists the
same digest. The digest is `sha256:` over the RFC 8785 canonical form of the
file, so formatting does not change it.

Check the file against its pin with the `handover` suite of the platform kit:

```sh
make check-handover
```

The tests in `tests/contract/test_handover_schema.py` validate the vectors in
`tests/contract/vectors/data-handover-1.json` (valid and invalid objects) and
run the same suite.

The image of the service carries this file
(`/opt/papaia-data/schemas/data-handover-1.json`). The service refuses to
start with a file of another contract version and checks every object it
builds against it before it is sent; an object of another contract version is
never sent.

### Changing the schema

A change of the file changes the digest. A compatible change (for example a
tighter limit that every object of the current senders still meets) updates
`data-handover-1.sha256` in the same change and needs the same update of the
pin in Studio and in the bill of materials before either side is released;
until then the `handover` check fails in Studio. An incompatible change is a
new contract `papaia.data-handover/2` in a new file; version 1 stays
unchanged as long as a receiver accepts it.

## Suggestion document

`data-suggestion-1.json` is the only form Data takes from a language model
for a question (`POST /api/v1/suggest`): the id of one metric, the id of one
of its dimensions, or an abstention, in a closed object. The service holds the
same schema in `papaia_data.suggest.document.SCHEMA`; a test keeps both equal.
It is no contract with another module, so it has no pin.

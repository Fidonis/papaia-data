"""The proof report of an analysis in the archive, Data's only write to a source (d&a 1.13).

`ReferenceExecution` counts the analysis afresh with the person's exchanged
token, `Report` states the result with its call, source, time of reading,
review status, versions and person, `pdf.render` writes it in memory, and the
routes in `api` upload it once with `upload_document` after the person
confirmed target and title.
"""

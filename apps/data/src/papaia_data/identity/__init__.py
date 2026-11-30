"""Sign-in of Data's own interface and the one-hop exchange of its session token.

Data has two clients in the stack realm (security 1.2, 1.5 no. 3; RE-59, RE-96):

- `papaia-data-ui` signs persons in for Data's own interface (code flow with
  PKCE S256, `private_key_jwt`). Its session token is exchanged in one hop for
  `aud-mcp-*` or `aud-papaia-studio` (realm policies `data-self`,
  `data-handover`). It is never an audience.
- `papaia-data` is the audience of Data's API and the chain holder. It signs
  nobody in and exchanges only tokens it received from an upstream origin
  (`data-chain`), with a key of its own (`private_key_jwt`).

At the tool server the `azp` of a token therefore names its origin:
`papaia-data` for a chain from Studio, `papaia-data-ui` for Data's own
interface.
"""

from __future__ import annotations

from typing import Final

# Sign-in client of Data's own interface; never an audience.
UI_CLIENT: Final = "papaia-data-ui"
# Audience of Data's API and chain holder; signs nobody in.
CHAIN_HOLDER: Final = "papaia-data"
# Cookie of the interface's session; it holds a random key, never a token.
SESSION_COOKIE: Final = "__Host-data-session"

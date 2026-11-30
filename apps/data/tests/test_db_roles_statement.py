"""The service role statement is fixed text that follows the role constants."""


def test_alter_role_statement_matches_the_constants() -> None:
    from papaia_data.db import roles

    expected = (
        f"SELECT format('ALTER ROLE {roles.SERVICE_ROLE} WITH {roles._ATTRIBUTES}"
        f" CONNECTION LIMIT {roles.CONNECTION_LIMIT} PASSWORD %L', $1::text)"
    )
    assert expected == roles._ALTER_ROLE

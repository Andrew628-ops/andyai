"""Small DB-API adapter for the app's fixed, parameterized SQL statements."""

import psycopg
from psycopg.rows import dict_row


class PostgresConnection:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, sql, parameters=()):
        # Only developer-written SQL reaches this method. Values stay bound parameters;
        # converting DB-API placeholders never interpolates user input into the query.
        return self.connection.execute(sql.replace("?", "%s"), parameters)

    def executescript(self, schema):
        # The fixed schema contains plain DDL, without functions or string literals.
        for statement in schema.split(";"):
            if statement.strip():
                self.connection.execute(statement)


def connect_postgres(url):
    return psycopg.connect(url, connect_timeout=10, row_factory=dict_row)

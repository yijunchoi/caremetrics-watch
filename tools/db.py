"""The one connection to data/hospital.duckdb that the app's tools share."""

import textwrap
from pathlib import Path

import duckdb

DB_PATH = Path(__file__).parent.parent / "data" / "hospital.duckdb"

try:
    # The security boundary is the connection, not the prompt: read-only, no file or network
    # access, and the agent can't SET its way out of either.
    # DuckDB would otherwise take up to 80% of the machine's memory. Cloud Run gives the whole
    # app 1 GiB, and the libraries already use about 400 MB, so a heavy query gets an
    # out-of-memory error the model can read, instead of crashing the container.
    db = duckdb.connect(
        str(DB_PATH),
        read_only=True,
        config={"enable_external_access": False, "lock_configuration": True, "memory_limit": "256MB"},
    )
except duckdb.Error as e:
    # Say DuckDB's reason: a missing file is one, but so is the file already open with other settings
    raise SystemExit(f"Can't open {DB_PATH}: {e}\nIf the file is missing, run `uv run build_data.py` first.")


# The SQL each tool call ran, by the call's tool_call_id, for the page's "How this was found".
# A tool writes its queries here; app.RecordToolCalls takes them when the call ends. The model
# never sees them: the tool's result stays as it was.
SQL_RUN: dict[str, list[str]] = {}


class RecordingCursor:
    """A DuckDB cursor that keeps a copy of every query it runs. Pass it where a cursor goes."""

    def __init__(self, cursor):
        self.cursor = cursor
        self.queries: list[str] = []

    def execute(self, query: str, params: dict | None = None):
        # Keep the query as written, with its parameters as a comment on top, e.g. -- $group = 'emergency'
        text = textwrap.dedent(query).strip()
        if params:
            text = "-- " + ", ".join(f"${name} = '{value}'" for name, value in params.items()) + "\n" + text
        self.queries.append(text)
        return self.cursor.execute(query, params)

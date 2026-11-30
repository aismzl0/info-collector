# logging records what the index did, same pattern as the other modules
import logging
# sqlite3 is built into Python; FTS5 is a full-text search engine inside it
import sqlite3

# A logger named after this module
logger = logging.getLogger(__name__)


# Create the search index (if missing) and copy in any story it does not know yet.
# Returns the number of newly indexed rows.
def init_search_index(conn: sqlite3.Connection) -> int:
    """Create the FTS5 index and back-fill rows that are missing from it."""
    # A virtual table: SQLite routes queries through the FTS5 engine instead of a b-tree.
    # "id UNINDEXED" keeps the id searchable-by-join but out of the token index.
    # CREATE ... IF NOT EXISTS makes this safe to call on every run.
    conn.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS stories_fts
        USING fts5(id UNINDEXED, title)
        """
    )
    # INSERT ... SELECT copies rows from the real table into the index.
    # The NOT EXISTS subquery makes it incremental: already indexed ids are skipped,
    # so re-running this after every crawl only pays for the new stories.
    cursor = conn.execute(
        """
        INSERT INTO stories_fts (id, title)
        SELECT s.id, s.title
        FROM stories AS s
        WHERE NOT EXISTS (
            SELECT 1
            FROM stories_fts AS f
            WHERE f.id = s.id
        )
        """
    )
    # Make the index changes permanent
    conn.commit()
    # rowcount = how many rows were really inserted (0 on a no-op run)
    added = cursor.rowcount
    logger.info("Search index updated: %s new rows", added)
    return added


# Turn whatever the user typed into a valid FTS5 MATCH expression.
# Returns None when the input has no usable words.
def to_match_query(keyword: str) -> str | None:
    """Convert free text into a safe FTS5 query, or None if it is empty."""
    # Split on whitespace and drop empty pieces ("  a  b " -> ["a", "b"])
    words = [word for word in keyword.split() if word]
    # Nothing to search for
    if not words:
        return None
    # Every word is wrapped in double quotes, which tells FTS5 "this is literal text".
    # Without the quotes a word like "c++" or "node.js" is read as query syntax and
    # raises "fts5: syntax error". A literal double quote inside a word is written "".
    quoted = ['"' + word.replace('"', '""') + '"' for word in words]
    # OR means "any of these words"; use " AND " instead to require all of them.
    return " OR ".join(quoted)


# Search the index and return the matching stories, best match first.
def search_stories(
    conn: sqlite3.Connection,
    keyword: str,
    limit: int = 10,
) -> list[dict]:
    """Return up to `limit` stories matching `keyword`, ranked by relevance."""
    # Build the safe query string first; bail out early if there is nothing to match
    match_query = to_match_query(keyword)
    if match_query is None:
        return []
    # MATCH runs the full-text search; the JOIN turns ids back into full story rows.
    # bm25() is FTS5's ranking function: lower score = better match, so we sort ASC.
    cursor = conn.execute(
        """
        SELECT s.id, s.title, s.url, s.fetched_at
        FROM stories_fts AS f
        JOIN stories AS s ON s.id = f.id
        WHERE stories_fts MATCH ?
        ORDER BY bm25(stories_fts)
        LIMIT ?
        """,
        (match_query, limit),
    )

    # Turn each row tuple into a named dictionary for the rest of the program
    return [
        {
            "id": row[0],
            "title": row[1],
            "url": row[2],
            "fetched_at": row[3],
        }
        for row in cursor.fetchall()
    ]
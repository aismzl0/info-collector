import sqlite3


def init_search_index(conn: sqlite3.Connection) -> None:

    conn.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS stories_fts
        USING fts5(id UNINDEXED, title)
    """)

    conn.execute("""
        INSERT INTO stories_fts (id, title)
        SELECT s.id, s.title
        FROM stories AS s
        WHERE NOT EXISTS (
            SELECT 1
            FROM stories_fts AS f
            WHERE f.id = s.id
        )
    """)

    conn.commit()


def search_stories(
        conn: sqlite3.Connection,
        keyword: str,
        limit: int = 10,
) -> list[dict]:
    cursor = conn.execute("""
        SELECT s.id, s.title, s.url, s.fetched_at
        FROM stories_fts AS f
        JOIN stories AS s ON s.id = f.id
        WHERE stories_fts MATCH ?
        ORDER BY bm25(stories_fts)
        LIMIT ?
    """, (keyword, limit))

    return [
        {
            "id": row[0],
            "title": row[1],
            "url": row[2],
            "fetched_at": row[3],
        }
        for row in cursor.fetchall()
    ]
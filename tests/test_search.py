# The functions under test
from collector.search import init_search_index, search_stories, to_match_query
# Helpers to build a throw-away database inside tmp_path
from collector.storage import get_connection, init_db, save_stories

# Three fake stories: two mention Python, one mentions Rust
STORIES = [
    {"id": "1", "title": "Show HN: A tiny Python ORM", "url": "https://example.com/a"},
    {"id": "2", "title": "Rust rewrite of a database engine", "url": "https://example.com/b"},
    {"id": "3", "title": "Python 3.12 released", "url": "https://example.com/c"},
]


# Build a temporary database that already holds the fake stories
def make_db(tmp_path):
    conn = get_connection(tmp_path / "test.db")
    init_db(conn)
    save_stories(conn, STORIES)
    return conn


# Rows that were stored before the index existed must be indexed on the first call
def test_index_backfills_existing_rows(tmp_path):
    conn = make_db(tmp_path)
    # 3 stories exist, 0 are indexed yet
    assert init_search_index(conn) == 3
    conn.close()


# The index is incremental: a second call must not duplicate rows
def test_index_is_incremental(tmp_path):
    conn = make_db(tmp_path)
    init_search_index(conn)
    # Nothing new to add
    assert init_search_index(conn) == 0
    # Still exactly 3 rows in the index
    assert conn.execute("SELECT COUNT(*) FROM stories_fts").fetchone()[0] == 3
    conn.close()


# A story added after indexing must be picked up by the next index run
def test_new_story_is_indexed_later(tmp_path):
    conn = make_db(tmp_path)
    init_search_index(conn)
    save_stories(conn, [{"id": "4", "title": "SQLite FTS5 tips", "url": "https://example.com/d"}])
    # Only the new row is added
    assert init_search_index(conn) == 1
    # And it is found by search
    titles = [row["title"] for row in search_stories(conn, "fts5")]
    assert titles == ["SQLite FTS5 tips"]
    conn.close()


# Searching for a word in the title must return only matching stories
def test_search_returns_only_matching_stories(tmp_path):
    conn = make_db(tmp_path)
    init_search_index(conn)
    ids = {row["id"] for row in search_stories(conn, "python")}
    # Case does not matter: FTS5 lowercases both sides
    assert ids == {"1", "3"}
    conn.close()


# A word that appears nowhere returns an empty list, not an exception
def test_search_without_match_returns_empty_list(tmp_path):
    conn = make_db(tmp_path)
    init_search_index(conn)
    assert search_stories(conn, "kubernetes") == []
    conn.close()


# Free text with characters that mean something to FTS5 must not raise
def test_special_characters_are_escaped(tmp_path):
    conn = make_db(tmp_path)
    init_search_index(conn)
    # Each of these strings is invalid raw FTS5 syntax
    for keyword in ['c++', 'node.js', '"quoted"', 'a AND b', 'foo:bar', '*']:
        # The important part is that the call returns instead of raising
        assert isinstance(search_stories(conn, keyword), list)
    conn.close()


# An empty or whitespace-only keyword cannot match anything
def test_empty_keyword_returns_empty_list(tmp_path):
    conn = make_db(tmp_path)
    init_search_index(conn)
    assert search_stories(conn, "") == []
    assert search_stories(conn, "   ") == []
    conn.close()


# to_match_query is a pure function: check the exact string it builds
def test_to_match_query_wraps_words_and_joins_with_or():
    assert to_match_query("python orm") == '"python" OR "orm"'
    # Nothing usable
    assert to_match_query("  ") is None
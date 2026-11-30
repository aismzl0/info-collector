# argparse is Python's built-in tool for reading command-line arguments
import argparse

# Path turns a text argument into a path object
from pathlib import Path

# Our shared logging setup and the two pipeline entry points
from collector.llm import LLMError, load_settings
from collector.log_config import setup_logging
from collector.pipeline import run_from_file, run_online
from collector.rag import answer_question
from collector.search import init_search_index, search_stories
from collector.storage import DB_PATH, get_connection, init_db


# Describe which arguments our program accepts, and read them
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Define the command-line options and parse them."""
    # The parser also generates the --help text automatically
    parser = argparse.ArgumentParser(
        description="Collect Hacker News stories politely, store them in SQLite, and answer questions about them."
    )
    # --pages takes an integer; default is 1 so a plain run is the smallest possible crawl
    parser.add_argument(
        "--pages", type=int, default=1, choices=[1,2,3],
        help="how many front pages to fetch (default: 1)",
    )
    # --db takes a path; type=Path converts the text into a Path object
    parser.add_argument(
        "--db", type=Path, default=DB_PATH,
        help="SQLite file to write to (default: data/stories.db)",
    )
    # --from-file switches to offline mode: parse a saved HTML file, no network
    parser.add_argument(
        "--from-file", type=Path, default=None,
        help="parse a saved HTML file instead of downloading (offline)",
    )
    # --search only queries the local database; it never touches the network
    parser.add_argument(
        "--search", type=str, default=None, metavar="KEYWORD",
        help="search the stored stories and print the matches (offline)",
    )
    # --ask retrieves matching stories and lets the language model answer from them
    parser.add_argument(
        "--ask", type=str, default=None, metavar="QUESTION",
        help="answer a question using the stored stories as context (needs an API key)",
    )
    # Read the real command line (or the list we pass in during tests)
    return parser.parse_args(argv)


# Open the database and make sure both the table and the search index exist
def open_ready_db(db_path: Path):
    """Return a connection whose table and FTS index are ready to query."""
    # Open (or create) the database file
    conn = get_connection(db_path)
    # Create the stories table if this is a fresh file
    init_db(conn)
    # Create the FTS index and copy in any story it has not seen yet.
    # The function is incremental, so calling it on every run is cheap.
    init_search_index(conn)
    return conn


# Offline keyword search: no model, no network
def run_search(keyword: str, db_path: Path = DB_PATH) -> int:
    """Print the stories matching `keyword`. Return 0 when something matched."""
    conn = open_ready_db(db_path)
    # Ask the index for the best 10 matches
    rows = search_stories(conn, keyword, limit=10)
    conn.close()
    # An empty result is not an error, but it is worth a non-zero exit code
    if not rows:
        print(f"No stored story matches {keyword!r}. Try: python -m collector.cli --from-file tests/fixtures/hn_sample.html")
        return 1
    # Number the results so they read like a search page
    for number, row in enumerate(rows, start=1):
        print(f"{number}. {row['title']}")
        print(f"   {row['url']}")
    print(f"\n{len(rows)} match(es) for {keyword!r}")
    return 0


# The RAG command: retrieve, then let the model answer from what was retrieved
def run_ask(question: str, db_path: Path = DB_PATH) -> int:
    """Answer `question` from stored stories. Return 0 on success."""
    # Load the API configuration first: without a key there is no point in connecting
    settings = load_settings()
    if settings is None:
        print("LLM_API_KEY is missing. Create a file named .env in the project root with:")
        print("  LLM_API_KEY=your-key-here")
        print("  LLM_BASE_URL=https://api.deepseek.com/v1")
        print("  LLM_MODEL=deepseek-chat")
        return 1
    # The retrieval side needs the database; the generation side needs the network
    conn = open_ready_db(db_path)
    try:
        result = answer_question(conn, question, limit=5, settings=settings)
    # Every failure mode of the model call arrives as one exception type
    except LLMError as exc:
        print(f"The model call failed: {exc}")
        return 1
    # Always close the connection, even when the model call failed
    finally:
        conn.close()
    # Print the answer, then the exact rows the model was allowed to use.
    # Showing sources is what makes a RAG answer checkable instead of a guess.
    print("\n" + result["answer"] + "\n")
    if result["sources"]:
        print("Sources:")
        for number, story in enumerate(result["sources"], start=1):
            print(f"  [{number}] {story['title']}")
            print(f"      {story['url']}")
    return 0


# The program's entry point
def main(argv: list[str] | None = None) -> int:
    """Run the collector. Return 0 on success (a convention for exit codes)."""
    # Read the options the user typed
    args = parse_args(argv)
    # Start logging before any work happens
    setup_logging()
    # The two read-only commands are handled first and never crawl anything
    if args.ask is not None:
        return run_ask(args.ask, args.db)
    if args.search is not None:
        return run_search(args.search, args.db)
    # Offline mode if a file was given, otherwise the polite online crawl
    if args.from_file is not None:
        run_from_file(args.from_file, args.db)
        return 0
    else:
        run_online(args.pages, args.db)
        return 0


# Runs only when this module is executed with "python -m collector.cli"
if __name__ == "__main__":
    # raise SystemExit(0) ends the program and passes 0 to the operating system
    raise SystemExit(main())
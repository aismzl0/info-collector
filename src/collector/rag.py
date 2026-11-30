# logging records what was retrieved and how big the prompt was
import logging
# sqlite3 for the type hint on the connection object
import sqlite3

# The model client and its single error type
from collector.llm import LLMError, Settings, complete
# The retrieval half of RAG: keyword search over the stored stories
from collector.search import search_stories

# A logger named after this module
logger = logging.getLogger(__name__)

# The rules the model must follow. This is the difference between RAG and
# "just ask ChatGPT": the answer must be grounded in the rows we retrieved.
SYSTEM_PROMPT = (
    "You answer questions using ONLY the numbered story list in the user message. "
    "Cite the number of every story you use, for example [2]. "
    "If the list does not contain the answer, say so in one short sentence and stop. "
    "Never invent titles, URLs, or facts. Answer in the language of the question."
)

# Hard cap on the context we send, so one huge result set cannot blow up the prompt
MAX_CONTEXT_CHARS = 4000

# Returned when retrieval finds nothing; no API call is made in that case
EMPTY_ANSWER = (
    "No stored story matches that question. "
    "Run the collector first, then ask again."
)


# Words that carry no searchable meaning. Asking "what is the news about python"
# would otherwise match every story containing "the" or "is", drowning the real hit.
STOPWORDS = frozenset(
    "a an and any are as at be been about by did do does for from had has have how "
    "i if in into is it its me my no not of on or our so than that the their them "
    "then there these they this those to us was we were what when where which who "
    "why will with you your".split()
)


# Reduce a natural-language question to the words worth searching for.
def extract_keywords(question: str) -> str:
    """Drop stopwords and punctuation so the search sees only content words."""
    # Strip surrounding punctuation, lowercase, and skip empty pieces
    words = [word.strip(".,?!:;\"'()[]").lower() for word in question.split()]
    kept = [word for word in words if word and word not in STOPWORDS]
    # If everything was a stopword, keep the original text so we still search something
    return " ".join(kept) if kept else question


# Render the retrieved stories as a numbered list the model can cite.
def build_context(stories: list[dict], max_chars: int = MAX_CONTEXT_CHARS) -> str:
    """Format stories as a numbered list, stopping at the character budget."""
    # One line per story, collected here
    lines: list[str] = []
    # Running total of characters already used
    used = 0
    # start=1 so the numbers match the citations the model produces
    for index, story in enumerate(stories, start=1):
        # Number, title and URL: enough for the model to answer and for us to link back
        line = f"[{index}] {story['title']} <{story['url']}>"
        # Stop before exceeding the budget; the +1 accounts for the newline
        if used + len(line) + 1 > max_chars:
            logger.warning("Context budget of %s characters reached, dropping the rest", max_chars)
            break
        lines.append(line)
        used += len(line) + 1
    # Newline-joined text is what the model reads
    return "\n".join(lines)


# Put the context and the question into one user message.
def build_user_prompt(question: str, context: str) -> str:
    """Wrap the retrieved context and the question into a single prompt."""
    # The question goes last: instructions closest to the end are followed most reliably
    return f"Stories:\n{context}\n\nQuestion: {question}"


# The whole RAG loop: retrieve -> build prompt -> ask the model -> return answer + sources.
def answer_question(
    conn: sqlite3.Connection,
    question: str,
    limit: int = 5,
    settings: Settings | None = None,
) -> dict:
    """Answer `question` from stored stories. Returns {"answer": str, "sources": list}."""
    # Step 1: retrieval. Clean the question first, then only matching rows become context.
    stories = search_stories(conn, extract_keywords(question), limit)
    # Nothing retrieved: answer honestly instead of asking the model to make something up
    if not stories:
        logger.info("No stories matched %r", question)
        return {"answer": EMPTY_ANSWER, "sources": []}
    # Step 2: turn rows into prompt text
    context = build_context(stories)
    logger.info("Retrieved %s stories, %s prompt characters", len(stories), len(context))
    # Step 3: generation. Errors propagate as LLMError for the CLI to report.
    answer = complete(SYSTEM_PROMPT, build_user_prompt(question, context), settings=settings)
    # Step 4: return the answer together with the exact rows it was allowed to use
    return {"answer": answer, "sources": stories}
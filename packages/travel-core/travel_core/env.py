"""The one .env for the whole workspace.

Every entry point calls load_env() before reading settings: the `travel-core` CLI (cli.run), the voice-gateway
(config.py) and the console (server.py). It finds the nearest .env walking up from the current directory, which is
the repository root's .env whether a command runs from the root or from an app folder. Variables already set in the
environment win over the file, so deployments and tests can override any value.
"""

from dotenv import find_dotenv, load_dotenv


def load_env() -> str | None:
    """Load the workspace .env into os.environ. Returns the file used, or None if there is none."""
    path = find_dotenv(usecwd=True)
    if path:
        load_dotenv(path, override=False)
    return path or None

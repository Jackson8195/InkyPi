"""Let tests import app modules the way the app does (`import startup_manager`, `from utils import ...`)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

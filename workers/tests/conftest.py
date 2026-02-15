"""Shared fixtures for workers tests."""

import os
import sys

# Ensure backend is in path for model imports
backend_dir = os.path.join(os.path.dirname(__file__), "..", "..", "backend")
if backend_dir not in sys.path:
    sys.path.insert(0, os.path.abspath(backend_dir))

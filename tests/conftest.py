import os
import tempfile

# Point the apps at a throw-away database before they are imported.
os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="erasmus-test-"), "chat.db")
os.environ.setdefault("ADMIN_USER", "admin")
os.environ.setdefault("ADMIN_PASSWORD", "test-password")

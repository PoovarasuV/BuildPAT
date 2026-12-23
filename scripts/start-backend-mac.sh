#!/bin/bash
set -e
cd "$(dirname "$0")/../backend"
# Prevent an unrelated shell-level DATABASE_URL from silently overriding BuildPAT's SQLite default.
unset DATABASE_URL || true
if [ ! -d .venv ]; then python3 -m venv .venv; fi
source .venv/bin/activate
if [ ! -f .env ]; then cp .env.example .env; fi
python - <<'PY'
from pathlib import Path
p=Path('.env')
s=p.read_text()
if 'JWT_SECRET=replace_with_a_long_random_secret' in s:
    import secrets
    s=s.replace('JWT_SECRET=replace_with_a_long_random_secret', 'JWT_SECRET='+secrets.token_hex(32))
p.write_text(s)
PY
pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

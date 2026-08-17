#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
  echo "Creating virtualenv (.venv)..."
  python3 -m venv .venv
fi

source .venv/bin/activate

if [ ! -f ".venv/.installed" ]; then
  echo "Installing dependencies..."
  pip install --quiet --upgrade pip
  pip install --quiet -r requirements.txt
  touch .venv/.installed
fi

export DATABASE_URL="${DATABASE_URL:-sqlite:///./data/app.db}"
mkdir -p data uploads

echo ""
echo "  Cloudray AWS Cost Optimizer"
echo "  http://localhost:${PORT:-8800}"
echo ""

exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8800}" --reload

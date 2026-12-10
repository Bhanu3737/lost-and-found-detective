#!/usr/bin/env bash
set -e
uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000

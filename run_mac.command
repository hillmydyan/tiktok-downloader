#!/bin/bash
cd "$(dirname "$0")" || exit 1

if [ ! -d "venv_mac" ]; then
    echo "Membuat virtual environment Mac (venv_mac)..."
    python3 -m venv venv_mac
    ./venv_mac/bin/pip install --upgrade pip
    ./venv_mac/bin/pip install -r requirements.txt
fi

exec ./venv_mac/bin/python run.py

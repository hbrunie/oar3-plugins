#!/bin/bash
set -eux

python3 -m venv /venv
source /venv/bin/activate

pip install -U pip
pip install wheel
pip --no-cache-dir install poetry

pip --no-cache-dir install psycopg2 "oar @ git+https://github.com/oar-team/oar3@${OAR_REF}"

ls -l /app
# So poetry would build
# rsync -r . /app

# Project initialization:
cd app && POETRY_VIRTUALENVS_CREATE=false poetry install

find /venv -name "*.pyc" -delete

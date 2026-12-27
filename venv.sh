#!/bin/bash
# Активация виртуального окружения проекта (лежит рядом с этим файлом).
source "$(dirname "$(readlink -f "$0")")/.venv/bin/activate"

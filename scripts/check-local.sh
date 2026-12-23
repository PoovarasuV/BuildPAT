#!/bin/bash
set -e
printf '\nBuildPAT backend health:\n'
curl --fail --silent http://127.0.0.1:8000/health
printf '\n\nOllama models:\n'
curl --fail --silent http://127.0.0.1:11434/api/tags
printf '\n\n'

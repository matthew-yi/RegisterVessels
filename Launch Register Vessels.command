#!/bin/zsh
cd -- "${0:A:h}" || exit 1
if [[ -x .venv/bin/python ]]; then
  .venv/bin/python register_vessels_app.py
  result=$?
else
  print 'Run First Time Setup.command before launching Register Vessels.'
  result=1
fi
if (( result != 0 )); then
  printf '\nPress Return to close.'
  read -r reply
fi
exit "$result"

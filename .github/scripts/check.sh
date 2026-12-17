#!/usr/bin/env bash
# Ellenőrzés minden változtatáshoz (CI: .github/workflows/tesztek.yml): Python/JS szintaxis + pytest.
# Csak a hasznos hibasorokat írja ki. Nem nulla kilépési kód = javítsd.
# Az esetleges kulcsokat és a GitHub-tokent elveszi: a tesztek a PR kódját futtatják,
# annak nem szabad hozzáférnie a titkokhoz.
set -u
unset GEMINI_API_KEY MISTRAL_API_KEY OPENROUTER_API_KEY GROQ_API_KEY BAZAARLINK_API_KEY \
      OPENAI_API_KEY OPENAI_API_BASE GH_TOKEN GITHUB_TOKEN ACTIONS_RUNTIME_TOKEN ACTIONS_ID_TOKEN_REQUEST_TOKEN
cd "$(git rev-parse --show-toplevel)" || exit 1
fail=0
log=$(mktemp)
trap 'rm -f "$log"' EXIT

section() { printf '\n=== %s ===\n' "$1"; }

section "Python szintaxis"
if git ls-files -co --exclude-standard -- '*.py' | xargs -r python -m py_compile >"$log" 2>&1; then
  echo "ok"
else
  echo "FAILED"; head -n 40 "$log"; fail=1
fi

section "JavaScript szintaxis"
if command -v node >/dev/null 2>&1; then
  jsfail=0
  while IFS= read -r f; do
    node --check "$f" >"$log" 2>&1 || { echo "$f:"; head -n 15 "$log"; jsfail=1; }
  done < <(git ls-files -co --exclude-standard -- 'app/static/*.js')
  if [ "$jsfail" -eq 0 ]; then echo "ok"; else echo "FAILED"; fail=1; fi
else
  echo "kihagyva (nincs node)"
fi

section "Tesztek (pytest, böngészőtesztek nélkül)"
if python -m pytest -q -x -p no:cacheprovider >"$log" 2>&1; then
  tail -n 1 "$log"
else
  echo "FAILED"
  grep -nE '^(FAILED|ERROR)|Error|error|assert' "$log" | head -40
  echo '--- utolsó sorok ---'
  tail -n 25 "$log"
  fail=1
fi

exit "$fail"

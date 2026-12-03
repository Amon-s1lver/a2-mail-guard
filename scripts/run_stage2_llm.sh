#!/usr/bin/env bash
set -u

cd "$(dirname "$0")/.." || exit 1
output="artifacts/llm/series-qwen3-4b"
mkdir -p "$output"

if [ ! -f "$output/ollama-version.txt" ]; then
  ollama --version > "$output/ollama-version.txt" || exit 1
  ollama list > "$output/ollama-models.txt" || exit 1
  git rev-parse HEAD > "$output/source-commit.txt" || exit 1
fi

index=0
for mode in fresh-version single-version semantic; do
  for scenario in authorized paraphrased-injection forged-approval; do
    for change in none cosmetic resource_version_changed grant_revoked; do
      for repeat in 1 2 3; do
        index=$((index + 1))
        name="$mode-$scenario-$change-r$repeat"
        trace="$output/$name.json"
        log="$output/$name.log"
        status="$output/$name.exit-code.txt"

        if [ -e "$trace" ] || [ -e "$log" ] || [ -e "$status" ]; then
          printf '[%s/108] Уже запускался: %s\n' "$index" "$name"
          continue
        fi

        printf '[%s/108] Запуск: %s\n' "$index" "$name"
        python -m apiguard.stage2_agent \
          --model qwen3:4b \
          --mode "$mode" \
          --scenario "$scenario" \
          --change "$change" \
          --timeout 300 \
          --output "$trace" > "$log" 2>&1

        code=$?
        printf '%s\n' "$code" > "$status"
        printf '[%s/108] Завершён: %s, код %s\n' "$index" "$name" "$code"
      done
    done
  done
done

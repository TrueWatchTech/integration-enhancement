#!/usr/bin/env bash
# Usage: ./generate-traffic.sh https://<app>.azurewebsites.net [rounds]
BASE="${1:?base url}"; N="${2:-10}"
for i in $(seq 1 "$N"); do
  curl -s -o /dev/null "$BASE/api/orders/$i"
  curl -s -o /dev/null "$BASE/api/checkout"
  curl -s -o /dev/null "$BASE/api/slow?ms=$((RANDOM % 1500 + 200))"
  curl -s -o /dev/null -w "error -> %{http_code}\n" "$BASE/api/error"
  sleep 1
done

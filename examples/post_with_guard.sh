#!/usr/bin/env sh
# Wrap any reply sender. Usage: post_with_guard.sh <lane> <target> <parent-url> <text>
# Replace `your_sender` with whatever actually posts (an API client, a browser script) and prints the new reply id.
lane="$1"; target="$2"; parent="$3"; text="$4"

python3 -m reply_guard check --lane "$lane" --target "$target" --text "$text"
rc=$?
case $rc in
  0) ;;                                        # PASS
  2) echo "refused for good: rewrite it"; exit 2 ;;
  3) echo "pace: retry later"; exit 3 ;;      # the check printed WAIT <seconds>
  *) exit $rc ;;
esac

reply_id=$(your_sender --parent "$parent" --text "$text") || exit 1
python3 -m reply_guard record --lane "$lane" --target "$target" --id "$reply_id" --text "$text"

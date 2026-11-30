#!/bin/sh
set -eu

repository_root=$(git rev-parse --show-toplevel)
git_dir=$(git -C "$repository_root" rev-parse --git-path hooks)
for hook_name in pre-commit pre-merge-commit; do
  install -m 0755 "$repository_root/hooks/$hook_name" "$git_dir/$hook_name"
  printf '%s\n' "Installed $git_dir/$hook_name"
done

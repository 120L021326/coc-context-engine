#!/usr/bin/env bash
set -euo pipefail

dry_run=0
hermes_home="${HERMES_HOME:-$HOME/.hermes}"
profile_home=""

usage() {
  printf 'Usage: %s [--hermes-home PATH] [--profile-home PATH] [--dry-run]\n' "$0"
}

while (($#)); do
  case "$1" in
    --hermes-home)
      [[ $# -ge 2 ]] || { usage; exit 2; }
      hermes_home="$2"
      shift 2
      ;;
    --dry-run)
      dry_run=1
      shift
      ;;
    --profile-home)
      [[ $# -ge 2 ]] || { usage; exit 2; }
      profile_home="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      usage
      exit 2
      ;;
  esac
done

repository_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
hermes_home="$(cd "$(dirname "$hermes_home")" 2>/dev/null && pwd)/$(basename "$hermes_home")"
hermes_source="$hermes_home/hermes-agent"
if [[ -d "$hermes_home/plugins/context_engine" ]]; then
  hermes_source="$hermes_home"
fi
if [[ ! -d "$hermes_source/plugins/context_engine" ]]; then
  printf 'Hermes source checkout not found under %s\n' "$hermes_home" >&2
  exit 1
fi

plugin_root="$(cd "$hermes_source/plugins" && pwd)"
timestamp="$(date +%Y%m%d-%H%M%S)"

install_plugin() {
  local source="$1" target="$2" target_parent
  [[ -d "$source" ]] || { printf 'Plugin source does not exist: %s\n' "$source" >&2; exit 1; }
  target_parent="$(dirname "$target")"
  case "$target_parent/" in
    "$plugin_root"/*) ;;
    *) printf 'Refusing to install outside Hermes plugins directory: %s\n' "$target" >&2; exit 1 ;;
  esac
  printf 'Install %s -> %s\n' "$source" "$target"
  ((dry_run)) && return
  mkdir -p "$target_parent"
  if [[ -e "$target" ]]; then
    mv "$target" "$target.backup-$timestamp"
    printf 'Backed up existing plugin to %s\n' "$target.backup-$timestamp"
  fi
  cp -R "$source" "$target"
  find "$target" -type d -name '__pycache__' -prune -exec rm -rf -- {} +
}

install_plugin "$repository_root/plugins/context_engine/coc_frame" "$hermes_source/plugins/context_engine/coc_frame"
install_plugin "$repository_root/plugins/coc_delivery_guard" "$hermes_source/plugins/coc_delivery_guard"

if [[ -n "$profile_home" ]]; then
  profile_home="$(cd "$(dirname "$profile_home")" 2>/dev/null && pwd)/$(basename "$profile_home")"
  printf 'Install dedicated CoC SOUL %s/SOUL.md -> %s/SOUL.md\n' "$repository_root" "$profile_home"
  if ((!dry_run)); then
    mkdir -p "$profile_home"
    if [[ -f "$profile_home/SOUL.md" ]]; then
      cp "$profile_home/SOUL.md" "$profile_home/SOUL.md.backup-$timestamp"
    fi
    cp "$repository_root/SOUL.md" "$profile_home/SOUL.md"
  fi
fi

runtime_directories=(
  coc/mod
  coc/rules
  coc/build/guides
  coc/saves/characters
  coc/saves/sessions
  coc/references
)
for relative in "${runtime_directories[@]}"; do
  printf 'Ensure runtime directory %s/%s\n' "$repository_root" "$relative"
  ((dry_run)) || mkdir -p "$repository_root/$relative"
done

printf '\nPlugin files are ready. Merge examples/hermes-config-coc-frame.yaml into the active Hermes config, then run:\n'
printf '  hermes plugins enable coc-delivery-guard\n'
printf 'Set Hermes cwd to: %s\n' "$repository_root"
printf 'Or set COC_ROOT to: %s/coc\n' "$repository_root"
printf 'Restart Hermes after changing the configuration. The installer never edits config.yaml.\n'
[[ -n "$profile_home" ]] || printf 'Tip: pass --profile-home PATH to install the current CoC-only SOUL.md into that profile.\n'
printf 'Run: python3 coc/scripts/doctor.py --root %s/coc\n' "$repository_root"
((dry_run)) && printf 'Dry run complete; no files were changed.\n'

# gsume shell integration (zsh and bash).
# Loaded with:  eval "$(gsume-core shell-init zsh)"
#
# gsume-core cannot change the environment of the shell that runs it, so it
# prints shell code and this function evals it in the current shell.

gsume() {
  # Commands that only talk to the user (`gsume -l [word]`, login, ...): run
  # them directly so their output can be piped and gcloud keeps the terminal.
  case "${1-}" in
    login|refresh|list|-l|--list|help|-h|--help|-V|--version|shell-init|complete)
      command gsume-core "$@"
      return $?
      ;;
  esac

  local __gsume_out __gsume_rc
  __gsume_out="$(command gsume-core "$@")"
  __gsume_rc=$?
  if [ "$__gsume_rc" -ne 0 ]; then
    return "$__gsume_rc"
  fi
  # Only output that carries the marker is code; anything else is just shown.
  case "$__gsume_out" in
    '# gsume:eval'*) eval "$__gsume_out" ;;
    '') ;;
    *) printf '%s\n' "$__gsume_out" ;;
  esac
}

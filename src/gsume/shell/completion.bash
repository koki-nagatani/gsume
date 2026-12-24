# bash completion for gsume: accounts, profiles and cached project IDs.
# Candidates come from local files only (no gcloud call, no network).

_gsume() {
  local cur words
  cur="${COMP_WORDS[COMP_CWORD]}"
  words=""
  if [ "$COMP_CWORD" -gt 1 ] && [ "${COMP_WORDS[COMP_CWORD-1]}" = "--as" ]; then
    :  # free text: a service account address
  elif [ "$COMP_CWORD" -eq 1 ]; then
    words="$(command gsume-core complete targets 2>/dev/null) login refresh -l -u"
  else
    case "${COMP_WORDS[1]}" in
      login)
        if [ "$COMP_CWORD" -eq 2 ]; then
          words="$(command gsume-core complete accounts 2>/dev/null)"
        fi
        ;;
      refresh)
        words="$(command gsume-core complete accounts 2>/dev/null)"
        ;;
      -l|--list|list) ;;  # free text: a word to filter projects by
      -*) ;;
      *)
        if [ "$COMP_CWORD" -eq 2 ]; then
          words="$(command gsume-core complete projects "${COMP_WORDS[1]}" 2>/dev/null)"
        fi
        words="$words --as"
        ;;
    esac
  fi
  COMPREPLY=($(compgen -W "$words" -- "$cur"))
}

complete -F _gsume gsume

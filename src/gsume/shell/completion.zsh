# zsh completion for gsume: accounts, profiles and cached project IDs.
# Candidates come from local files only (no gcloud call, no network).

_gsume() {
  local -a targets commands accounts project_ids options
  options=('--as:also act as a service account (impersonation)')
  if [[ "${words[CURRENT-1]}" == --as ]]; then
    _message 'service account address (NAME@PROJECT.iam.gserviceaccount.com)'
    return
  fi
  if (( CURRENT == 2 )); then
    targets=(${(f)"$(command gsume-core complete targets --describe 2>/dev/null)"})
    commands=(
      'login:log in to an account (once per account, opens a browser)'
      'refresh:re-fetch the cached project lists'
      '-l:show accounts and cached projects (-l <word> filters projects)'
      '-u:unset everything gsume exported'
    )
    _describe -t targets 'account or profile' targets
    _describe -t commands 'command' commands
    return
  fi
  case "${words[2]}" in
    login)
      if (( CURRENT == 3 )); then
        accounts=(${(f)"$(command gsume-core complete accounts --describe 2>/dev/null)"})
        _describe -t accounts 'account' accounts
      fi
      ;;
    refresh)
      accounts=(${(f)"$(command gsume-core complete accounts --describe 2>/dev/null)"})
      _describe -t accounts 'account' accounts
      ;;
    -l|--list|list)
      if (( CURRENT == 3 )); then
        _message 'word to filter projects by (ID or name)'
      fi
      ;;
    -*) ;;
    *)
      if (( CURRENT == 3 )); then
        project_ids=(${(f)"$(command gsume-core complete projects "${words[2]}" --describe 2>/dev/null)"})
        _describe -t projects 'project' project_ids
      fi
      _describe -t options 'option' options
      ;;
  esac
}

# compdef exists only after compinit; load gsume after it to get completion.
if (( ${+functions[compdef]} )); then
  compdef _gsume gsume
fi

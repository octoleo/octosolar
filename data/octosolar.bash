# Bash completion for the OctoSolar user command.
_octosolar()
{
    local cur=${COMP_WORDS[COMP_CWORD]} prev=${COMP_WORDS[COMP_CWORD-1]}
    local command=${COMP_WORDS[1]} options='-h --help' directory file name
    COMPREPLY=()
    if (( COMP_CWORD == 1 )); then
        options+=' --version init inspect rule validate run record replay share connect release-override'
        options+=' status start stop restart enable disable logs'
    elif [[ $prev == --rule || ( $command == rule && ( $prev == enable || $prev == disable ) ) ]]; then
        directory=${XDG_CONFIG_HOME:-}
        [[ $directory == /* ]] || directory=$HOME/.config
        for file in "$directory"/octosolar/rules/"$cur"*.py; do
            [[ -f $file && ! -L $file ]] || continue
            name=${file##*/}
            [[ $name =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}\.py$ ]] || continue
            COMPREPLY+=("${name%.py}")
        done
        return 0
    elif [[ $prev == --output || ( $COMP_CWORD == 2 && ( $command == replay || $command == share ) && $cur != -* ) ]]; then
        compopt -o filenames 2>/dev/null || :
        mapfile -t COMPREPLY < <(compgen -f -- "$cur")
        return 0
    else
        case "$prev" in
            --host)
                mapfile -t COMPREPLY < <(compgen -A hostname -- "$cur")
                return 0 ;;
            --portal-id|--duration) return 0 ;;
        esac
        case "$command" in
            init) options+=' --host --portal-id' ;;
            inspect)
                options+=' --json'
                if (( COMP_CWORD == 2 )); then options+=' solar weather cerbo'; fi ;;
            rule)
                if (( COMP_CWORD == 2 )); then options+=' list enable disable'; fi ;;
            validate) options+=' --rule' ;;
            run)
                options+=' --json'
                case " ${COMP_WORDS[*]} " in
                    *' --live '*) ;;
                    *' --once '*|*' --dry-run '*|*' --rule '*) options+=' --dry-run --once --rule' ;;
                    *) options+=' --dry-run --once --rule --live' ;;
                esac ;;
            record) options+=' --duration --output' ;;
            replay) options+=' --rule --json --summary' ;;
            share) options+=' --output' ;;
            connect) options+=' --reset-auth --trust-new-certificate' ;;
            enable|disable) options+=' --now' ;;
            logs) options+=' --follow' ;;
        esac
    fi
    mapfile -t COMPREPLY < <(compgen -W "$options" -- "$cur")
}
complete -F _octosolar octosolar

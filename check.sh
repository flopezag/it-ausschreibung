#!/usr/bin/env bash

# Run this script from the project directory that contains analyse.py.

run_step() {
    local label="$1"
    shift

    printf '\n\n\n\n=== %s ===\n\n' "$label"
    "$@"
    local status=$?

    if (( status != 0 )); then
        printf 'Command exited with status %s.\n\n\n' "$status"
    fi

    return "$status"
}

pause_before_next() {
    local next_label="$1"
    printf '\n\n\nPress Enter to continue to %s, or type q and press Enter to quit: ' "$next_label"
    read -r answer
    [[ "$answer" != "q" && "$answer" != "Q" ]]
}

# Clear the screen
clear
printf "\033[H\033[2J"

printf 'Choose an execution mode:\n'
printf '  1) Run all portals (python analyse.py monitor-all)\n'
printf '  2) Run analyses one by one\n\n'
printf 'Selection [1/2]: '
read -r choice

case "$choice" in
    1)
        run_step 'All portals analysis' python analyse.py monitor-all
        ;;

    2)
        # Define the commands and their corresponding labels in arrays.
        # The commands are fixed and known, so we can safely split them into arguments.
        commands=(
            'python analyse.py monitor'
            'python -m analyse.dtvp_analysis'
            'python -m analyse.brandenburg_analysis'
            'python -m analyse.bw_analysis'
            'python -m analyse.giz_analysis'
            'python -m analyse.berlin_analysis'
            'python -m analyse.niedersachsen_analysis'
            'python -m analyse.esa_star_analysis'
            'python -m analyse.nrw_analysis'
            'python -m analyse.hessen_analysis'
            'python -m analyse.sachsen_analysis'
            'python -m analyse.rib_analysis'
        )

        labels=(
            'IT-Ausschreibung Monitor'
            'DTVP analysis'
            'Brandenburg analysis'
            'Baden-Württemberg analysis'
            'GIZ analysis'
            'Berlin analysis'
            'Niedersachsen analysis'
            'ESA STAR analysis'
            'NRW analysis'
            'Hessen analysis'
            'Sachsen analysis'
            'RIB Tender analysis'
        )

        for i in "${!commands[@]}"; do
            # Split each known command into arguments; all entries are fixed above.
            read -r -a args <<< "${commands[$i]}"
            run_step "${labels[$i]}" "${args[@]}"

            next=$((i + 1))
            if (( next < ${#commands[@]} )); then
                pause_before_next "${labels[$next]}" || break
            fi
        done
        ;;

    *)
        printf 'Invalid selection. Choose 1 or 2.\n' >&2
        exit 1
        ;;

esac

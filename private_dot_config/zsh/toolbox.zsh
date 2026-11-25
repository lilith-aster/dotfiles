pull_env() {
	export $1="$(flatpak-spawn --host sh -c "echo \"\$$1\"")"
}

toolbox-init

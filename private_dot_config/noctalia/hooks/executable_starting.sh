#!/bin/sh
# PAM starts the agent before the graphical session has its display environment.
exec /usr/bin/gpg-connect-agent updatestartuptty /bye

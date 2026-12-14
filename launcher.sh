#!/bin/sh
umask 077
exec /usr/bin/python3 /opt/aria2-115-workflow/workflow.py "$@"
